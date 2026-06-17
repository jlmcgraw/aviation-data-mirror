"""High-level mirror service: discover, download, prune, extract."""

from __future__ import annotations

import asyncio
import itertools
import sqlite3
import time
import zipfile
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import date, datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx
from rich.console import Console
from tqdm import tqdm

from .config import MirrorConfig
from .db import MirrorDB
from .discovery import (
    content_sha256,
    discover,
    discover_apra,
    discover_edai,
    discover_nasr_edition_pages,
    discover_nasr_subscription,
    page_last_modified_text,
)
from .http import HttpClient
from .models import DiscoveredArtifact, ProductConfig
from .storage import (
    artifact_product_path,
    blob_path,
    commit_download,
    extract_nasr_subscription,
    extract_zip_recursive,
    link_cycle_alias,
    link_human_path,
    product_link_path,
    remove_empty_parents,
    remove_extracted_dir_for,
)

_T = Any


@dataclass(frozen=True)
class SyncStats:
    """Counters for a single product sync run."""

    product: str
    discovered: int = 0
    downloaded: int = 0
    unchanged: int = 0
    failed: int = 0


@dataclass(frozen=True)
class PruneStats:
    """Counters for an expired-download prune pass."""

    product: str
    expired: int = 0
    product_paths_removed: int = 0
    blobs_removed: int = 0
    bytes_removed: int = 0
    dry_run: bool = True


@dataclass(frozen=True)
class DeleteStats:
    """Counters for a full product-download deletion pass."""

    product: str
    artifacts: int = 0
    product_paths_removed: int = 0
    blobs_removed: int = 0
    blobs_retained: int = 0
    bytes_removed: int = 0
    dry_run: bool = True


@dataclass(frozen=True)
class ExtractStats:
    """Counters for an archive extraction pass."""

    product: str
    artifacts: int = 0
    extracted: int = 0
    skipped: int = 0
    failed: int = 0


class MirrorService:
    """Orchestrates discovery, downloading, pruning, and extraction for all products."""

    def __init__(self, root: Path, config: MirrorConfig, console: Console | None = None) -> None:
        """Initialise with the mirror *root* directory, product *config*, and optional *console*."""
        self.root = root.resolve()
        self.config = config
        self.db = MirrorDB(self.root / "db" / "mirror.sqlite")
        self.http = HttpClient()
        self.console = console or Console()

    def _print(self, msg: str) -> None:
        """Print *msg* via tqdm.write so it doesn't collide with active progress bars."""
        sio = StringIO()
        Console(file=sio, force_terminal=self.console.is_terminal, highlight=False).print(msg)
        tqdm.write(sio.getvalue().rstrip("\n"))

    async def discover_product(self, product: str) -> list[DiscoveredArtifact]:
        """Dispatch discovery for *product* to the appropriate adapter."""
        product_config = self.config.products[product]
        if product_config.adapter == "apra":
            return await self.discover_product_apra(product)
        if product_config.adapter == "edai":
            return await self.discover_product_edai(product)
        if product_config.adapter == "nasr":
            return await self.discover_product_nasr(product)
        return await self.discover_product_html(product, str(product_config.url))

    async def discover_product_html(self, product: str, url: str) -> list[DiscoveredArtifact]:
        """Fetch *url* as HTML and extract artifact links for *product*."""
        product_config = self.config.products[product]
        self._print(f"[cyan]Fetching manifest[/cyan] {product}: {url}")
        result = await self.http.fetch_text(url)
        self.db.upsert_source_page(
            product=product,
            url=url,
            http_status=result.status_code,
            etag=result.headers.get("ETag"),
            last_modified=result.headers.get("Last-Modified"),
            content_sha256=content_sha256(result.text),
            page_last_modified_text=page_last_modified_text(result.text),
        )
        artifacts = discover(product, product_config, result.text, str(result.url))
        for artifact in tqdm(
            artifacts,
            desc=f"{product}: recording discoveries",
            unit="artifact",
            leave=False,
        ):
            self.db.record_discovery(artifact)
        return artifacts

    async def discover_product_apra(self, product: str) -> list[DiscoveredArtifact]:
        """Discover artifacts for *product* via the FAA APRA JSON API."""
        product_config = self.config.products[product]
        artifacts: list[DiscoveredArtifact] = []
        base_url = str(product_config.apra_base_url)
        jobs: list[tuple[str, dict[str, str]]] = []
        requests = product_config.apra_requests or [
            {
                "path": product_config.apra_path,
                "editions": product_config.apra_editions,
                "params": product_config.apra_params,
            }
        ]
        for request in requests:
            path = request.get("path")
            if not path:
                raise ValueError(f"APRA adapter for {product!r} requires a request path")
            endpoint = urljoin(base_url, str(path).lstrip("/"))
            editions = request.get("editions", product_config.apra_editions)
            params_base = request.get("params", {})
            matrix = request.get("matrix", {})
            for params in self._apra_param_sets(params_base, matrix, editions):
                jobs.append((endpoint, params))
        for endpoint, params in tqdm(jobs, desc=f"{product}: fetching APRA", unit="request"):
            artifacts.extend(await self._fetch_apra_artifacts(product, product_config, endpoint, params))
        for artifact in tqdm(
            artifacts,
            desc=f"{product}: recording discoveries",
            unit="artifact",
            leave=False,
        ):
            self.db.record_discovery(artifact)
        if (
            product_config.apra_min_artifacts is not None
            and len(artifacts) < product_config.apra_min_artifacts
            and product_config.apra_fallback_url
        ):
            self._print(
                f"[yellow]APRA returned {len(artifacts)} {product} artifacts; falling back to HTML discovery[/yellow]"
            )
            return await self.discover_product_html(product, str(product_config.apra_fallback_url))
        return artifacts

    async def discover_product_edai(self, product: str) -> list[DiscoveredArtifact]:
        """Discover artifacts for *product* via the EDAI DCAT-US catalog."""
        product_config = self.config.products[product]
        url = str(product_config.url)
        self._print(f"[cyan]Fetching EDAI catalog[/cyan] {product}: {url}")
        result = await self.http.fetch_json(url)
        self.db.upsert_source_page(
            product=product,
            url=str(result.url),
            http_status=result.status_code,
            etag=result.headers.get("ETag"),
            last_modified=result.headers.get("Last-Modified"),
            content_sha256=content_sha256(str(result.data)),
        )
        artifacts = discover_edai(product, product_config, result.data, str(result.url))
        for artifact in tqdm(
            artifacts,
            desc=f"{product}: recording discoveries",
            unit="artifact",
            leave=False,
        ):
            self.db.record_discovery(artifact)
        return artifacts

    async def discover_product_nasr(self, product: str) -> list[DiscoveredArtifact]:
        """Discover artifacts for *product* via the NASR subscription landing page."""
        product_config = self.config.products[product]
        url = str(product_config.url)
        self._print(f"[cyan]Fetching NASR landing page[/cyan] {product}: {url}")
        landing = await self.http.fetch_text(url)
        self.db.upsert_source_page(
            product=product,
            url=url,
            http_status=landing.status_code,
            etag=landing.headers.get("ETag"),
            last_modified=landing.headers.get("Last-Modified"),
            content_sha256=content_sha256(landing.text),
            page_last_modified_text=page_last_modified_text(landing.text),
        )
        editions = set(getattr(product_config, "nasr_editions", ["current"]))
        pages = discover_nasr_edition_pages(landing.text, str(landing.url), editions)
        artifacts: list[DiscoveredArtifact] = []
        for page_url, status in tqdm(pages, desc=f"{product}: fetching NASR editions", unit="edition"):
            result = await self.http.fetch_text(page_url)
            self.db.upsert_source_page(
                product=product,
                url=str(result.url),
                http_status=result.status_code,
                etag=result.headers.get("ETag"),
                last_modified=result.headers.get("Last-Modified"),
                content_sha256=content_sha256(result.text),
                page_last_modified_text=page_last_modified_text(result.text),
            )
            artifacts.extend(discover_nasr_subscription(product, product_config, result.text, str(result.url), status))
        for artifact in tqdm(
            artifacts,
            desc=f"{product}: recording discoveries",
            unit="artifact",
            leave=False,
        ):
            self.db.record_discovery(artifact)
        return artifacts

    def _apra_param_sets(
        self,
        params_base: dict[str, Any],
        matrix: dict[str, Any],
        editions: list[str] | None,
    ) -> list[dict[str, str]]:
        """Expand params_base x matrix x editions into individual request param dicts."""
        keys = list(matrix)
        values = [matrix[key] for key in keys]
        combos = [dict(zip(keys, item, strict=True)) for item in itertools.product(*values)] if keys else [{}]
        edition_values = editions if editions is not None else ["current"]
        if not edition_values:
            return [{**params_base, **combo} for combo in combos]
        return [{**params_base, **combo, "edition": edition} for combo in combos for edition in edition_values]

    async def _fetch_apra_artifacts(
        self,
        product: str,
        product_config: ProductConfig,
        endpoint: str,
        params: dict[str, str],
    ) -> list[DiscoveredArtifact]:
        """Fetch a single APRA endpoint and return discovered artifacts."""
        try:
            result = await self.http.fetch_json(endpoint, params=params)
        except (httpx.HTTPError, ValueError) as exc:
            self._print(f"[yellow]Skipping APRA request[/yellow] {endpoint}: {exc}")
            return []
        self.db.upsert_source_page(
            product=product,
            url=str(result.url),
            http_status=result.status_code,
            etag=result.headers.get("ETag"),
            last_modified=result.headers.get("Last-Modified"),
            content_sha256=content_sha256(str(result.data)),
        )
        return discover_apra(product, product_config, result.data, str(result.url))

    async def download_artifact(self, artifact: DiscoveredArtifact) -> str:
        """Download *artifact* to the blob store; return ``'downloaded'``, ``'unchanged'``, or ``'failed'``."""
        # Do not pre-skip mutable URLs; their content can change under a stable name.
        existing_download = self.db.known_download(str(artifact.url))
        blob_available = (
            existing_download is not None
            and existing_download["local_blob_path"] is not None
            and Path(existing_download["local_blob_path"]).exists()
        )
        etag = existing_download["etag"] if (blob_available and existing_download is not None) else None
        last_modified = (
            existing_download["last_modified"] if (blob_available and existing_download is not None) else None
        )

        artifact_id = self.db.record_discovery(artifact)
        start = time.monotonic()
        tmp_path = self.root / "tmp" / f"download-{artifact_id}.part"
        try:
            result = await self.http.download(
                str(artifact.url),
                tmp_path,
                etag=etag,
                last_modified=last_modified,
                progress_desc=artifact.faa_filename or artifact.name,
            )
            duration_ms = int((time.monotonic() - start) * 1000)
            if result.not_modified:
                if blob_available and existing_download is not None:
                    final_blob = Path(existing_download["local_blob_path"])
                    filename = artifact.faa_filename or final_blob.name
                    human = product_link_path(self.root, artifact.storage_key(), filename)
                    link_human_path(final_blob, human)
                    self.postprocess_artifact(artifact, final_blob, human)
                    self.db.mark_downloaded(
                        artifact_id,
                        blob_path=final_blob,
                        sha256=existing_download["sha256"],
                        size_bytes=existing_download["size_bytes"],
                        etag=existing_download["etag"],
                        last_modified=existing_download["last_modified"],
                        status_code=result.status_code,
                    )
                self.db.record_event(
                    artifact_id,
                    "unchanged",
                    result.status_code,
                    bytes_downloaded=0,
                    duration_ms=duration_ms,
                )
                return "unchanged"
            if not result.sha256 or not result.path:
                raise RuntimeError(f"Download succeeded but missing sha256/path for {artifact.url}")
            known = (
                None if artifact.mutable_url else self.db.known_sha(artifact.product, str(artifact.url), result.sha256)
            )
            final_blob = blob_path(self.root, result.sha256)
            commit_download(result.path, final_blob)
            filename = artifact.faa_filename or final_blob.name
            human = product_link_path(self.root, artifact.storage_key(), filename)
            link_human_path(final_blob, human)
            self.postprocess_artifact(artifact, final_blob, human)
            self.db.mark_downloaded(
                artifact_id,
                blob_path=final_blob,
                sha256=result.sha256,
                size_bytes=result.size_bytes,
                etag=result.headers.get("ETag"),
                last_modified=result.headers.get("Last-Modified"),
                status_code=result.status_code,
            )
            self.db.record_event(
                artifact_id,
                "downloaded" if not known else "duplicate",
                result.status_code,
                bytes_downloaded=result.size_bytes,
                duration_ms=duration_ms,
            )
            return "downloaded" if not known else "duplicate"
        except Exception as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            try:
                self.db.record_event(artifact_id, "failed", error=str(exc), duration_ms=duration_ms)
            except Exception as db_exc:
                self._print(
                    f"[yellow]Could not record failed download event[/yellow] for artifact {artifact_id}: {db_exc}"
                )
            tmp_path.unlink(missing_ok=True)
            return "failed"

    def postprocess_artifact(self, artifact: DiscoveredArtifact, blob: Path, human_path: Path) -> None:
        """Run post-download processing (extraction) for *artifact*."""
        if artifact.product == "nasr" and artifact.file_format == "zip":
            extract_nasr_subscription(blob, human_path.parent / "extracted")
        elif self.should_extract_artifact(artifact, blob):
            extract_zip_recursive(blob, human_path.parent / "extracted")

    def should_extract_artifact(self, artifact: DiscoveredArtifact, blob: Path) -> bool:
        """Return True if *artifact* should be extracted after download."""
        filename = (artifact.faa_filename or "").lower()
        file_format = artifact.file_format.lower()
        return filename.endswith((".zip", ".kmz")) or "zip" in file_format or zipfile.is_zipfile(blob)

    async def sync_product(self, product: str, download: bool = True, limit: int | None = None) -> SyncStats:
        """Discover (and optionally download) all artifacts for *product*."""
        try:
            artifacts = await self.discover_product(product)
        except (httpx.HTTPError, OSError, sqlite3.OperationalError) as exc:
            self._print(f"[red]Discovery failed[/red] {product}: {exc}")
            return SyncStats(product=product)
        selected = artifacts[:limit] if limit else artifacts
        downloaded = unchanged = failed = 0
        if download:
            for artifact in tqdm(selected, desc=f"{product}: downloading", unit="file"):
                result = await self.download_artifact(artifact)
                downloaded += result in {"downloaded", "duplicate"}
                unchanged += result == "unchanged"
                failed += result == "failed"
            self.update_cycle_aliases(product)
        return SyncStats(
            product=product,
            discovered=len(artifacts),
            downloaded=downloaded,
            unchanged=unchanged,
            failed=failed,
        )

    async def sync_all(self, download: bool = True, limit_per_product: int | None = None) -> list[SyncStats]:
        """Run sync for every configured product and return stats."""
        stats: list[SyncStats] = []
        for product in tqdm(self.config.products, desc="products", unit="product"):
            stats.append(await self.sync_product(product, download=download, limit=limit_per_product))
        return stats

    def update_cycle_aliases(self, product: str, as_of: date | None = None) -> None:
        """Update the ``current`` and ``next`` cycle symlinks for *product*."""
        as_of = as_of or datetime.now(timezone.utc).date()
        current = self.db.current_cycle(product, as_of)
        next_cycle = self.db.next_cycle(product, as_of)
        link_cycle_alias(self.root, product, "current", current["cycle"] if current else None)
        link_cycle_alias(self.root, product, "next", next_cycle["cycle"] if next_cycle else None)

    def prune_expired(
        self,
        product: str | None = None,
        as_of: date | None = None,
        dry_run: bool = True,
    ) -> list[PruneStats]:
        """Delete (or dry-run report) artifacts whose validity window has expired."""
        as_of = as_of or datetime.now(timezone.utc).date()
        products = [product] if product else list(self.config.products)
        stats: list[PruneStats] = []
        for product_key in products:
            rows = self.db.expired_downloads(product_key, as_of)
            product_paths_removed = blobs_removed = bytes_removed = 0
            seen_blobs: set[Path] = set()
            for row in rows:
                human_path = artifact_product_path(
                    self.root,
                    product=row["product"],
                    cycle=row["cycle"],
                    name=row["name"],
                    file_format=row["format"],
                    filename=row["faa_filename"],
                )
                blob = Path(row["local_blob_path"])
                remove_blob = self.db.active_blob_ref_count(str(blob), as_of) == 0
                if human_path.exists() or human_path.is_symlink():
                    product_paths_removed += 1
                    if not dry_run:
                        human_path.unlink()
                        remove_extracted_dir_for(human_path)
                        remove_empty_parents(human_path, self.root / "data" / "products" / row["product"])
                if remove_blob and blob not in seen_blobs and blob.exists():
                    seen_blobs.add(blob)
                    blobs_removed += 1
                    bytes_removed += blob.stat().st_size
                    if not dry_run:
                        blob.unlink()
                        remove_empty_parents(blob, self.root / "data" / "blobs")
                if not dry_run:
                    self.db.clear_downloaded_path(int(row["id"]))
                    self.db.record_event(
                        int(row["id"]),
                        "pruned",
                        bytes_downloaded=-(int(row["size_bytes"] or 0)),
                    )
            if not dry_run:
                self.update_cycle_aliases(product_key, as_of)
            stats.append(
                PruneStats(
                    product=product_key,
                    expired=len(rows),
                    product_paths_removed=product_paths_removed,
                    blobs_removed=blobs_removed,
                    bytes_removed=bytes_removed,
                    dry_run=dry_run,
                )
            )
        return stats

    def delete_downloads(self, product: str | None = None, dry_run: bool = True) -> list[DeleteStats]:
        """Delete (or dry-run report) all downloaded files for *product*."""
        rows = self.db.downloaded_artifacts(product)
        selected_ids = {int(row["id"]) for row in rows}
        products = sorted({row["product"] for row in rows})
        if product and product not in products:
            return [DeleteStats(product=product, dry_run=dry_run)]

        stats: list[DeleteStats] = []
        for product_key in products:
            product_rows = [row for row in rows if row["product"] == product_key]
            product_paths_removed = blobs_removed = blobs_retained = bytes_removed = 0
            seen_product_paths: set[Path] = set()
            seen_blobs: set[Path] = set()

            for row in product_rows:
                blob = Path(row["local_blob_path"])
                human_path = artifact_product_path(
                    self.root,
                    product=row["product"],
                    cycle=row["cycle"],
                    name=row["name"],
                    file_format=row["format"],
                    filename=row["faa_filename"] or blob.name,
                )
                if human_path not in seen_product_paths:
                    seen_product_paths.add(human_path)
                    if human_path.exists() or human_path.is_symlink():
                        product_paths_removed += 1
                        if not dry_run:
                            human_path.unlink()
                            remove_extracted_dir_for(human_path)
                            remove_empty_parents(
                                human_path,
                                self.root / "data" / "products" / row["product"],
                            )
                if blob not in seen_blobs:
                    seen_blobs.add(blob)
                    if self.db.blob_ref_count_excluding(str(blob), selected_ids) == 0:
                        if blob.exists():
                            blobs_removed += 1
                            bytes_removed += blob.stat().st_size
                            if not dry_run:
                                blob.unlink()
                                remove_empty_parents(blob, self.root / "data" / "blobs")
                    else:
                        blobs_retained += 1
                if not dry_run:
                    self.db.clear_downloaded_path(int(row["id"]))
                    self.db.record_event(
                        int(row["id"]),
                        "deleted",
                        bytes_downloaded=-(int(row["size_bytes"] or 0)),
                    )

            if not dry_run:
                link_cycle_alias(self.root, product_key, "current", None)
                link_cycle_alias(self.root, product_key, "next", None)

            stats.append(
                DeleteStats(
                    product=product_key,
                    artifacts=len(product_rows),
                    product_paths_removed=product_paths_removed,
                    blobs_removed=blobs_removed,
                    blobs_retained=blobs_retained,
                    bytes_removed=bytes_removed,
                    dry_run=dry_run,
                )
            )

        return stats

    def extract_downloads(self, product: str | None = None, refresh: bool = False) -> list[ExtractStats]:
        """Extract downloaded archives for *product* (or all products if None)."""
        rows = self.db.downloaded_artifacts(product)
        products = sorted({row["product"] for row in rows})
        if product and product not in products:
            return [ExtractStats(product=product)]

        stats: list[ExtractStats] = []
        for product_key in tqdm(products, desc="products", unit="product"):
            product_rows = [row for row in rows if row["product"] == product_key]
            extracted = skipped = failed = 0
            for row in tqdm(
                product_rows,
                desc=f"{product_key}: extracting",
                unit="file",
                leave=False,
            ):
                blob = blob_path(self.root, row["sha256"])
                if not blob.exists():
                    skipped += 1
                    continue
                human_path = artifact_product_path(
                    self.root,
                    product=row["product"],
                    cycle=row["cycle"],
                    name=row["name"],
                    file_format=row["format"],
                    filename=row["faa_filename"] or blob.name,
                )
                artifact = DiscoveredArtifact(
                    product=row["product"],
                    name=row["name"] or row["product"],
                    url=row["source_url"],
                    source_page_url=row["source_page_url"] or row["source_url"],
                    file_format=row["format"] or "unknown",
                    faa_filename=row["faa_filename"],
                    cycle=row["cycle"],
                    effective_start=date.fromisoformat(row["effective_start"]) if row["effective_start"] else None,
                    effective_end=date.fromisoformat(row["effective_end"]) if row["effective_end"] else None,
                )
                if not self.should_extract_artifact(artifact, blob):
                    skipped += 1
                    continue
                try:
                    if refresh:
                        remove_extracted_dir_for(human_path)
                    self.postprocess_artifact(artifact, blob, human_path)
                except Exception as exc:
                    failed += 1
                    self.db.record_event(int(row["id"]), "extract_failed", error=str(exc))
                else:
                    extracted += 1
                    self.db.record_event(int(row["id"]), "extracted")
            stats.append(
                ExtractStats(
                    product=product_key,
                    artifacts=len(product_rows),
                    extracted=extracted,
                    skipped=skipped,
                    failed=failed,
                )
            )
        return stats


def run(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run *coro* synchronously via asyncio.run and return the result."""
    return asyncio.run(coro)
