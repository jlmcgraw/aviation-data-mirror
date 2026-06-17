"""Command-line interface for aviation-data-mirror."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from .config import load_config
from .db import MirrorDB
from .manifest import build_manifest, manifest_json, write_manifest
from .sync import DeleteStats, ExtractStats, MirrorService, PruneStats, SyncStats, run

app = typer.Typer(help="Mirror aviation data products with versioned validity windows.")
console = Console()

RootArg = Annotated[Path, typer.Option("--root", help="Mirror root directory.")]
ConfigArg = Annotated[Path | None, typer.Option("--config", help="products.yaml path.")]


def service(root: Path, config_path: Path | None) -> MirrorService:
    """Build a MirrorService for *root* using config at *config_path*."""
    return MirrorService(root=root, config=load_config(config_path), console=console)


@app.command()
def init(root: RootArg = Path("aviation_data"), config: ConfigArg = None) -> None:
    """Initialize directories and SQLite schema."""
    svc = service(root, config)
    for sub in ["data/blobs", "data/products", "db", "tmp"]:
        (root / sub).mkdir(parents=True, exist_ok=True)
    console.print(f"Initialized mirror at {root.resolve()}")
    console.print(f"Database: {svc.db.path}")


@app.command()
def discover(
    product: Annotated[str, typer.Argument(help="Product key, e.g. vfr, ifr, daily_dof, or all.")],
    root: RootArg = Path("aviation_data"),
    config: ConfigArg = None,
) -> None:
    """Discover and record artifact links without downloading files."""
    svc = service(root, config)
    cfg = load_config(config)
    if product == "all":
        stats = run(svc.sync_all(download=False))
    else:
        if product not in cfg.products:
            raise typer.BadParameter(f"Unknown product {product!r}. Known: {', '.join(cfg.products)}")
        stats = [run(svc.sync_product(product, download=False))]
    _print_stats(stats)


@app.command()
def sync(
    product: Annotated[str, typer.Argument(help="Product key, e.g. vfr, ifr, daily_dof, or all.")],
    root: RootArg = Path("aviation_data"),
    config: ConfigArg = None,
    limit: Annotated[
        int | None,
        typer.Option("--limit", help="Max downloads per product; useful for testing."),
    ] = None,
) -> None:
    """Discover and download artifacts, preserving immutable content-addressed versions."""
    svc = service(root, config)
    cfg = load_config(config)
    if product == "all":
        stats = run(svc.sync_all(download=True, limit_per_product=limit))
    else:
        if product not in cfg.products:
            raise typer.BadParameter(f"Unknown product {product!r}. Known: {', '.join(cfg.products)}")
        stats = [run(svc.sync_product(product, download=True, limit=limit))]
    _print_stats(stats)


@app.command("prune-expired")
def prune_expired(
    product: Annotated[str, typer.Argument(help="Product key or all.")] = "all",
    root: RootArg = Path("aviation_data"),
    config: ConfigArg = None,
    as_of: Annotated[
        str | None,
        typer.Option("--as-of", help="Date in YYYY-MM-DD form; defaults to today."),
    ] = None,
    delete: Annotated[
        bool,
        typer.Option("--delete", help="Actually delete files. Default is dry-run."),
    ] = False,
) -> None:
    """Delete downloaded artifacts whose validity window has expired."""
    svc = service(root, config)
    cfg = load_config(config)
    if product != "all" and product not in cfg.products:
        raise typer.BadParameter(f"Unknown product {product!r}. Known: {', '.join(cfg.products)}")
    as_of_date = date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date()
    stats = svc.prune_expired(
        product=None if product == "all" else product,
        as_of=as_of_date,
        dry_run=not delete,
    )
    _print_prune_stats(stats, as_of_date)
    if not delete:
        console.print("[yellow]Dry run only. Re-run with --delete to remove files.[/yellow]")


@app.command("delete")
def delete_downloads(
    product: Annotated[str, typer.Argument(help="Product key or all.")],
    root: RootArg = Path("aviation_data"),
    config: ConfigArg = None,
    delete: Annotated[
        bool,
        typer.Option("--delete", help="Actually delete files. Default is dry-run."),
    ] = False,
) -> None:
    """Delete downloaded product paths and unreferenced blobs for a product."""
    svc = service(root, config)
    cfg = load_config(config)
    if product != "all" and product not in cfg.products:
        raise typer.BadParameter(f"Unknown product {product!r}. Known: {', '.join(cfg.products)}")
    stats = svc.delete_downloads(
        product=None if product == "all" else product,
        dry_run=not delete,
    )
    _print_delete_stats(stats)
    if not delete:
        console.print("[yellow]Dry run only. Re-run with --delete to remove files.[/yellow]")


@app.command("extract")
def extract_downloads(
    product: Annotated[str, typer.Argument(help="Product key or all.")],
    root: RootArg = Path("aviation_data"),
    config: ConfigArg = None,
    refresh: Annotated[
        bool,
        typer.Option("--refresh", help="Remove existing extracted directories before extracting."),
    ] = False,
) -> None:
    """Recursively extract already-downloaded archive artifacts."""
    svc = service(root, config)
    cfg = load_config(config)
    if product != "all" and product not in cfg.products:
        raise typer.BadParameter(f"Unknown product {product!r}. Known: {', '.join(cfg.products)}")
    stats = svc.extract_downloads(product=None if product == "all" else product, refresh=refresh)
    _print_extract_stats(stats)


@app.command("list")
def list_artifacts(
    product: Annotated[str | None, typer.Option("--product", help="Optional product filter.")] = None,
    root: RootArg = Path("aviation_data"),
    limit: Annotated[int, typer.Option("--limit", help="Maximum rows.")] = 50,
) -> None:
    """List recently discovered/downloaded artifacts."""
    db = MirrorDB(root / "db" / "mirror.sqlite")
    rows = db.latest_discoveries(product=product, limit=limit)
    table = Table(title="Aviation data mirror artifacts")
    for col in [
        "id",
        "product",
        "name",
        "format",
        "cycle",
        "valid from",
        "status",
        "sha256",
    ]:
        table.add_column(col)
    for row in rows:
        table.add_row(
            str(row["id"]),
            row["product"],
            row["name"] or "",
            row["format"] or "",
            row["cycle"] or "",
            row["effective_start"] or "",
            row["publication_status"] or "",
            (row["sha256"] or "")[:12],
        )
    console.print(table)


@app.command("valid-at")
def valid_at(
    product: Annotated[str, typer.Argument(help="Product key.")],
    when: Annotated[str, typer.Argument(help="Date in YYYY-MM-DD form.")],
    name: Annotated[
        str | None,
        typer.Option("--name", help="Optional chart/product name substring."),
    ] = None,
    root: RootArg = Path("aviation_data"),
) -> None:
    """Show artifacts valid at a given date."""
    db = MirrorDB(root / "db" / "mirror.sqlite")
    when_date = date.fromisoformat(when)
    rows = db.valid_at(product, when_date, name=name)
    table = Table(title=f"{product} valid at {when_date.isoformat()}")
    for col in [
        "product",
        "name",
        "format",
        "valid from",
        "valid to",
        "local path",
        "url",
    ]:
        table.add_column(col)
    for row in rows:
        table.add_row(
            row["product"],
            row["name"] or "",
            row["format"] or "",
            row["effective_start"] or "",
            row["effective_end"] or "",
            row["local_blob_path"] or "",
            row["source_url"],
        )
    console.print(table)


@app.command("manifest")
def manifest(
    root: RootArg = Path("aviation_data"),
    config: ConfigArg = None,
    product: Annotated[str | None, typer.Option("--product", help="Optional product filter.")] = None,
    include_pending: Annotated[
        bool,
        typer.Option(
            "--include-pending",
            help="Include discovered artifacts that have not been downloaded yet.",
        ),
    ] = False,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write JSON manifest to this path instead of stdout."),
    ] = None,
) -> None:
    """Export a JSON handoff manifest for downstream tools."""
    cfg = load_config(config)
    if product and product not in cfg.products:
        raise typer.BadParameter(f"Unknown product {product!r}. Known: {', '.join(cfg.products)}")
    data = build_manifest(root=root, config=cfg, product=product, include_pending=include_pending)
    if out:
        write_manifest(data, out)
        console.print(f"Wrote manifest to {out.resolve()}")
    else:
        console.print(manifest_json(data), end="")


@app.command("products")
def products(config: ConfigArg = None) -> None:
    """List configured products."""
    cfg = load_config(config)
    table = Table(title="Configured aviation data products")
    for col in ["key", "adapter", "cycle days", "mutable", "url"]:
        table.add_column(col)
    for key, product in cfg.products.items():
        table.add_row(
            key,
            product.adapter,
            str(product.cycle_days or ""),
            str(product.mutable_urls),
            str(product.url),
        )
    console.print(table)


def _print_stats(stats: list[SyncStats]) -> None:
    """Print a sync-results table to the console."""
    table = Table(title="Sync results")
    for col in ["product", "discovered", "downloaded", "unchanged", "failed"]:
        table.add_column(col)
    for item in stats:
        table.add_row(
            item.product,
            str(item.discovered),
            str(item.downloaded),
            str(item.unchanged),
            str(item.failed),
        )
    console.print(table)


def _print_prune_stats(stats: list[PruneStats], as_of: date) -> None:
    """Print a prune-results table to the console."""
    table = Table(title=f"Expired downloads as of {as_of.isoformat()}")
    for col in ["product", "expired", "product paths", "blobs", "bytes", "mode"]:
        table.add_column(col)
    for item in stats:
        table.add_row(
            item.product,
            str(item.expired),
            str(item.product_paths_removed),
            str(item.blobs_removed),
            str(item.bytes_removed),
            "dry-run" if item.dry_run else "deleted",
        )
    console.print(table)


def _print_delete_stats(stats: list[DeleteStats]) -> None:
    """Print a delete-results table to the console."""
    table = Table(title="Downloaded product files to delete")
    for col in [
        "product",
        "artifacts",
        "product paths",
        "blobs",
        "retained blobs",
        "bytes",
        "mode",
    ]:
        table.add_column(col)
    for item in stats:
        table.add_row(
            item.product,
            str(item.artifacts),
            str(item.product_paths_removed),
            str(item.blobs_removed),
            str(item.blobs_retained),
            str(item.bytes_removed),
            "dry-run" if item.dry_run else "deleted",
        )
    console.print(table)


def _print_extract_stats(stats: list[ExtractStats]) -> None:
    """Print an extraction-results table to the console."""
    table = Table(title="Downloaded archive extraction")
    for col in ["product", "artifacts", "extracted", "skipped", "failed"]:
        table.add_column(col)
    for item in stats:
        table.add_row(
            item.product,
            str(item.artifacts),
            str(item.extracted),
            str(item.skipped),
            str(item.failed),
        )
    console.print(table)


if __name__ == "__main__":
    app()
