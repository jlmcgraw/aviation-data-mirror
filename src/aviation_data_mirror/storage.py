"""Filesystem storage helpers for the content-addressed blob store."""

from __future__ import annotations

import os
import shutil
import zipfile
from collections.abc import Callable
from pathlib import Path


def safe_path_part(value: str | None) -> str:
    """Return a filesystem-safe version of *value*, replacing special chars with underscores."""
    if not value:
        return "unknown"
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in value).strip("_") or "unknown"


def blob_path(root: Path, sha256: str) -> Path:
    """Return the content-addressed blob path for the given SHA-256 digest."""
    return root / "data" / "blobs" / "sha256" / sha256[:2] / sha256[2:4] / sha256


def product_link_path(root: Path, storage_key: str, filename: str) -> Path:
    """Return the human-readable product symlink path for a storage key and filename."""
    safe_parts = [safe_path_part(part) for part in storage_key.split("/")]
    return root / "data" / "products" / Path(*safe_parts) / filename


def artifact_product_path(
    root: Path,
    *,
    product: str,
    cycle: str | None,
    name: str | None,
    file_format: str | None,
    filename: str | None,
) -> Path:
    """Return the canonical product directory path for an artifact."""
    return (
        root
        / "data"
        / "products"
        / safe_path_part(product)
        / safe_path_part(cycle or "uncycled")
        / safe_path_part(name)
        / safe_path_part(file_format)
        / (filename or "unknown")
    )


def remove_empty_parents(path: Path, stop_at: Path) -> None:
    """Remove empty parent directories up to (but not including) *stop_at*."""
    stop_at = stop_at.resolve()
    for parent in path.parents:
        if parent.resolve() == stop_at:
            break
        try:
            parent.rmdir()
        except OSError:
            break


def commit_download(tmp_path: Path, final_blob: Path) -> Path:
    """Atomically move *tmp_path* to *final_blob*, skipping if the blob already exists."""
    final_blob.parent.mkdir(parents=True, exist_ok=True)
    if final_blob.exists():
        tmp_path.unlink(missing_ok=True)
        return final_blob
    os.replace(tmp_path, final_blob)
    return final_blob


def link_human_path(blob: Path, human_path: Path) -> None:
    """Create a relative symlink at *human_path* pointing to *blob*."""
    human_path.parent.mkdir(parents=True, exist_ok=True)
    if human_path.exists() or human_path.is_symlink():
        human_path.unlink()
    try:
        rel = os.path.relpath(blob, human_path.parent)
        human_path.symlink_to(rel)
    except OSError:
        shutil.copy2(blob, human_path)


def link_cycle_alias(root: Path, product: str, alias: str, cycle: str | None) -> None:
    """Create or remove the *alias* symlink (e.g. ``current``) for *product*."""
    product_dir = root / "data" / "products" / product
    alias_path = product_dir / alias
    if alias_path.exists() or alias_path.is_symlink():
        alias_path.unlink()
    if not cycle:
        return
    cycle_path = product_dir / cycle
    if not cycle_path.is_dir():
        return
    product_dir.mkdir(parents=True, exist_ok=True)
    try:
        alias_path.symlink_to(cycle_path.name, target_is_directory=True)
    except OSError:
        shutil.copytree(cycle_path, alias_path)


def extract_zip_recursive(zip_path: Path, dest_dir: Path) -> None:
    """Extract *zip_path* into *dest_dir*, then recursively extract any nested .zip files."""
    if dest_dir.exists() and any(dest_dir.iterdir()):
        return
    extract_zip_to_dir(zip_path, dest_dir)
    for nested in sorted(dest_dir.rglob("*.zip")):
        extract_zip_recursive(nested, nested.parent / nested.stem)


def extract_zip_to_dir(zip_path: Path, dest_dir: Path) -> None:
    """Extract all members of *zip_path* into *dest_dir*, refusing path-traversal members."""
    dest_root = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                _extract_member(zf, member, dest_dir, dest_root)
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise


def extract_zip_members_to_dir(
    zip_path: Path,
    dest_dir: Path,
    include: Callable[[str], bool],
) -> None:
    """Extract only members accepted by *include* from *zip_path* into *dest_dir*."""
    dest_root = dest_dir.resolve()
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                if include(member.filename):
                    _extract_member(zf, member, dest_dir, dest_root)
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise


def extract_nasr_subscription(zip_path: Path, dest_dir: Path) -> None:
    """Extract a NASR subscription ZIP, then extract the bundled CSV ZIP."""
    extract_zip_recursive(zip_path, dest_dir)
    csv_zip = next((dest_dir / "CSV_Data").glob("*_CSV.zip"), None)
    if csv_zip is not None:
        extract_zip_to_dir(csv_zip, csv_zip.parent / "extracted")


def _extract_member(
    zf: zipfile.ZipFile,
    member: zipfile.ZipInfo,
    dest_dir: Path,
    dest_root: Path,
) -> None:
    """Extract a single ZIP member, raising ValueError if it would escape *dest_root*."""
    target = (dest_dir / member.filename).resolve()
    if dest_root != target and dest_root not in target.parents:
        raise ValueError(f"Refusing to extract ZIP member outside destination: {member.filename}")
    zf.extract(member, dest_dir)


def remove_extracted_dir_for(human_path: Path) -> None:
    """Remove the ``extracted/`` subdirectory alongside *human_path* if it exists."""
    extracted_dir = human_path.parent / "extracted"
    if extracted_dir.is_dir():
        shutil.rmtree(extracted_dir)
