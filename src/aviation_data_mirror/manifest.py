"""JSON manifest builder for downstream consumers of the mirror."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import MirrorConfig
from .db import MirrorDB
from .storage import artifact_product_path

SCHEMA_VERSION = 1


def build_manifest(
    root: Path,
    config: MirrorConfig | None = None,
    *,
    product: str | None = None,
    include_pending: bool = False,
) -> dict[str, Any]:
    """Build a complete mirror manifest dictionary for the given *root* and optional *product*."""
    db = MirrorDB(root / "db" / "mirror.sqlite")
    artifacts = [
        _artifact_entry(root, dict(row))
        for row in db.manifest_artifacts(product=product, downloaded_only=not include_pending)
    ]
    source_pages = [dict(row) for row in db.manifest_source_pages(product=product)]
    products = _product_config_entries(config, product)
    product_keys = sorted(
        {item["product"] for item in artifacts} | {item["product"] for item in source_pages} | set(products)
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mirror_root": str(root.resolve()),
        "layout": {
            "blob_template": "data/blobs/sha256/<sha256[0:2]>/<sha256[2:4]>/<sha256>",
            "product_template": "data/products/<product>/<cycle>/<name>/<format>/<filename>",
            "cycle_aliases": ["current", "next"],
        },
        "products": {
            key: {
                "config": products.get(key),
                "aliases": _aliases(root, key),
            }
            for key in product_keys
        },
        "source_pages": source_pages,
        "artifacts": artifacts,
    }


def write_manifest(manifest: dict[str, Any], out: Path) -> None:
    """Serialise *manifest* as JSON and write it to *out*."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(manifest_json(manifest), encoding="utf-8")


def manifest_json(manifest: dict[str, Any]) -> str:
    """Return *manifest* as a pretty-printed JSON string."""
    return json.dumps(manifest, indent=2, sort_keys=True) + "\n"


def _product_config_entries(config: MirrorConfig | None, product: str | None) -> dict[str, dict[str, Any]]:
    """Return a mapping of product key → serialised config, optionally filtered to *product*."""
    if config is None:
        return {}
    return {
        key: value.model_dump(mode="json", warnings=False)
        for key, value in config.products.items()
        if product is None or key == product
    }


def _artifact_entry(root: Path, row: dict[str, Any]) -> dict[str, Any]:
    """Convert a database artifact row into a manifest artifact dict."""
    metadata = json.loads(row["metadata_json"] or "{}")
    product_path = artifact_product_path(
        root,
        product=row["product"],
        cycle=row["cycle"],
        name=row["name"],
        file_format=row["format"],
        filename=row["faa_filename"],
    )
    extracted_path = product_path.parent / "extracted"
    local_blob_path = Path(row["local_blob_path"]) if row["local_blob_path"] else None

    return {
        "id": row["id"],
        "product": row["product"],
        "name": row["name"],
        "format": row["format"],
        "faa_filename": row["faa_filename"],
        "cycle": row["cycle"],
        "edition_label": row["edition_label"],
        "publication_status": row["publication_status"],
        "validity": {
            "effective_start": row["effective_start"],
            "effective_end": row["effective_end"],
            "next_effective_start": row["next_effective_start"],
            "release_date": row["release_date"],
            "reflects_changes_from": row["reflects_changes_from"],
            "reflects_changes_to": row["reflects_changes_to"],
        },
        "source": {
            "url": row["source_url"],
            "page_url": row["source_page_url"],
            "etag": row["etag"],
            "last_modified": row["last_modified"],
            "http_status": row["http_status"],
        },
        "download": {
            "downloaded": bool(row["sha256"] and row["local_blob_path"]),
            "sha256": row["sha256"],
            "size_bytes": row["size_bytes"],
            "discovered_at": row["discovered_at"],
            "downloaded_at": row["downloaded_at"],
        },
        "paths": {
            "blob": _path_ref(root, local_blob_path),
            "product": _path_ref(root, product_path),
            "extracted": _path_ref(root, extracted_path) if extracted_path.exists() else None,
        },
        "metadata": metadata,
    }


def _aliases(root: Path, product: str) -> dict[str, dict[str, Any] | None]:
    """Return a mapping of alias name → path-ref dict for existing cycle aliases."""
    return {
        alias: _path_ref(root, root / "data" / "products" / product / alias)
        for alias in ["current", "next"]
        if (root / "data" / "products" / product / alias).exists()
        or (root / "data" / "products" / product / alias).is_symlink()
    }


def _path_ref(root: Path, path: Path | None) -> dict[str, Any] | None:
    """Return a path-reference dict with absolute, relative, and existence info."""
    if path is None:
        return None
    root_resolved = root.resolve()
    path_absolute = path.absolute()
    try:
        relative = path_absolute.relative_to(root_resolved)
    except ValueError:
        relative = path
    entry: dict[str, Any] = {
        "path": str(path_absolute),
        "relative_path": str(relative),
        "exists": path.exists() or path.is_symlink(),
    }
    if path.is_symlink():
        entry["resolved_path"] = str(path.resolve())
    return entry
