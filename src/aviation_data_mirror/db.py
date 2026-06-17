"""SQLite database layer for the aviation-data-mirror."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from .models import DiscoveredArtifact

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS source_page (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    product TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    http_status INTEGER,
    etag TEXT,
    last_modified TEXT,
    content_sha256 TEXT,
    page_last_modified_text TEXT
);

CREATE TABLE IF NOT EXISTS artifact (
    id INTEGER PRIMARY KEY,
    product TEXT NOT NULL,
    product_family TEXT,
    name TEXT,
    format TEXT,
    source_url TEXT NOT NULL,
    source_page_url TEXT,
    faa_filename TEXT,
    local_blob_path TEXT,
    sha256 TEXT,
    size_bytes INTEGER,
    etag TEXT,
    last_modified TEXT,
    discovered_at TEXT NOT NULL,
    downloaded_at TEXT,
    http_status INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_artifact_version
ON artifact(product, source_url, COALESCE(sha256, 'pending'), discovered_at);

CREATE TABLE IF NOT EXISTS artifact_validity (
    artifact_id INTEGER PRIMARY KEY,
    edition_label TEXT,
    cycle TEXT,
    effective_start DATE,
    effective_end DATE,
    next_effective_start DATE,
    release_date DATE,
    reflects_changes_from DATE,
    reflects_changes_to DATE,
    publication_status TEXT,
    observed_at TEXT NOT NULL,
    superseded_at TEXT,
    FOREIGN KEY (artifact_id) REFERENCES artifact(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS download_event (
    id INTEGER PRIMARY KEY,
    artifact_id INTEGER,
    attempted_at TEXT NOT NULL,
    result TEXT NOT NULL,
    status_code INTEGER,
    error TEXT,
    bytes_downloaded INTEGER,
    duration_ms INTEGER,
    FOREIGN KEY (artifact_id) REFERENCES artifact(id) ON DELETE SET NULL
);
"""


def _iso(value: datetime | date | None) -> str | None:
    """Return the ISO-8601 string for *value*, or None."""
    return value.isoformat() if value else None


class MirrorDB:
    """SQLite-backed store for discovered and downloaded artifact records."""

    def __init__(self, path: Path) -> None:
        """Open (and initialise) the database at *path*."""
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        """Yield a committed connection, closing it on exit."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        """Create tables and indexes if they do not already exist."""
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    def upsert_source_page(
        self,
        *,
        product: str,
        url: str,
        http_status: int,
        etag: str | None,
        last_modified: str | None,
        content_sha256: str | None,
        page_last_modified_text: str | None = None,
    ) -> int:
        """Insert or update a source-page record and return its row id."""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO source_page(
                    url, product, fetched_at, http_status, etag,
                    last_modified, content_sha256, page_last_modified_text
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    product=excluded.product,
                    fetched_at=excluded.fetched_at,
                    http_status=excluded.http_status,
                    etag=excluded.etag,
                    last_modified=excluded.last_modified,
                    content_sha256=excluded.content_sha256,
                    page_last_modified_text=excluded.page_last_modified_text
                """,
                (
                    url,
                    product,
                    datetime.now(timezone.utc).isoformat(),
                    http_status,
                    etag,
                    last_modified,
                    content_sha256,
                    page_last_modified_text,
                ),
            )
            return int(conn.execute("SELECT id FROM source_page WHERE url = ?", (url,)).fetchone()[0])

    def record_discovery(self, artifact: DiscoveredArtifact) -> int:
        """Persist a discovered artifact and its validity window; return the artifact row id."""
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO artifact(product, name, format, source_url, source_page_url, faa_filename,
                    discovered_at, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact.product,
                    artifact.name,
                    artifact.file_format,
                    str(artifact.url),
                    str(artifact.source_page_url),
                    artifact.faa_filename,
                    artifact.discovered_at.isoformat(),
                    json.dumps(artifact.metadata, sort_keys=True),
                ),
            )
            if cur.rowcount:
                lastrowid = cur.lastrowid
                if lastrowid is None:
                    raise RuntimeError("INSERT returned no lastrowid")
                artifact_id = int(lastrowid)
            else:
                row = conn.execute(
                    """
                    SELECT id FROM artifact
                    WHERE product = ?
                      AND source_url = ?
                      AND sha256 IS NULL
                      AND discovered_at = ?
                    """,
                    (
                        artifact.product,
                        str(artifact.url),
                        artifact.discovered_at.isoformat(),
                    ),
                ).fetchone()
                if row is None:
                    raise RuntimeError("Failed to record or find discovered artifact")
                artifact_id = int(row["id"])
            conn.execute(
                """
                INSERT OR IGNORE INTO artifact_validity(
                    artifact_id, edition_label, cycle, effective_start, effective_end,
                    next_effective_start, release_date, reflects_changes_from, reflects_changes_to,
                    publication_status, observed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    artifact.edition_label,
                    artifact.cycle,
                    _iso(artifact.effective_start),
                    _iso(artifact.effective_end),
                    _iso(artifact.next_effective_start),
                    _iso(artifact.release_date),
                    _iso(artifact.reflects_changes_from),
                    _iso(artifact.reflects_changes_to),
                    artifact.publication_status.value,
                    artifact.discovered_at.isoformat(),
                ),
            )
            return artifact_id

    def known_download(self, source_url: str) -> sqlite3.Row | None:
        """Return the most recent downloaded row for *source_url*, or None."""
        with self.connect() as conn:
            return conn.execute(
                """
                SELECT * FROM artifact
                WHERE source_url = ? AND sha256 IS NOT NULL
                ORDER BY downloaded_at DESC LIMIT 1
                """,
                (source_url,),
            ).fetchone()

    def known_sha(self, product: str, source_url: str, sha256: str) -> sqlite3.Row | None:
        """Return an existing artifact row matching the given SHA-256, or None."""
        with self.connect() as conn:
            return conn.execute(
                "SELECT * FROM artifact WHERE product = ? AND source_url = ? AND sha256 = ? LIMIT 1",
                (product, source_url, sha256),
            ).fetchone()

    def mark_downloaded(
        self,
        artifact_id: int,
        *,
        blob_path: Path,
        sha256: str,
        size_bytes: int,
        etag: str | None,
        last_modified: str | None,
        status_code: int,
    ) -> None:
        """Update the artifact row with download metadata."""
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE artifact
                SET local_blob_path=?, sha256=?, size_bytes=?,
                    etag=?, last_modified=?, downloaded_at=?, http_status=?
                WHERE id=?
                """,
                (
                    str(blob_path),
                    sha256,
                    size_bytes,
                    etag,
                    last_modified,
                    datetime.now(timezone.utc).isoformat(),
                    status_code,
                    artifact_id,
                ),
            )

    def record_event(
        self,
        artifact_id: int | None,
        result: str,
        status_code: int | None = None,
        error: str | None = None,
        bytes_downloaded: int | None = None,
        duration_ms: int | None = None,
    ) -> None:
        """Insert a download-event record for auditing."""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO download_event(
                    artifact_id, attempted_at, result, status_code,
                    error, bytes_downloaded, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    datetime.now(timezone.utc).isoformat(),
                    result,
                    status_code,
                    error,
                    bytes_downloaded,
                    duration_ms,
                ),
            )

    def latest_discoveries(self, product: str | None = None, limit: int = 50) -> Sequence[sqlite3.Row]:
        """Return the most recent artifact rows, optionally filtered by *product*."""
        where = "WHERE a.product = ?" if product else ""
        params: tuple[object, ...] = (product, limit) if product else (limit,)
        query = f"""
        SELECT a.*, v.effective_start, v.effective_end, v.publication_status, v.cycle
        FROM artifact a JOIN artifact_validity v ON v.artifact_id = a.id
        {where}
        ORDER BY a.discovered_at DESC
        LIMIT ?
        """
        with self.connect() as conn:
            return conn.execute(query, params).fetchall()

    def manifest_artifacts(self, product: str | None = None, downloaded_only: bool = True) -> Sequence[sqlite3.Row]:
        """Return de-duplicated artifact rows suitable for manifest export."""
        product_clause = "AND a.product = ?" if product else ""
        downloaded_clause = "AND a.sha256 IS NOT NULL AND a.local_blob_path IS NOT NULL" if downloaded_only else ""
        params: tuple[object, ...] = (product,) if product else ()
        with self.connect() as conn:
            return conn.execute(
                f"""
                WITH joined AS (
                    SELECT
                        a.*,
                        v.edition_label,
                        v.cycle,
                        v.effective_start,
                        v.effective_end,
                        v.next_effective_start,
                        v.release_date,
                        v.reflects_changes_from,
                        v.reflects_changes_to,
                        v.publication_status,
                        v.observed_at,
                        v.superseded_at
                    FROM artifact a
                    LEFT JOIN artifact_validity v ON v.artifact_id = a.id
                    WHERE 1 = 1
                      {product_clause}
                      {downloaded_clause}
                ),
                ranked AS (
                    SELECT
                        joined.*,
                        ROW_NUMBER() OVER (
                            PARTITION BY product, source_url, COALESCE(sha256, 'pending')
                            ORDER BY (downloaded_at IS NULL), downloaded_at DESC, discovered_at DESC
                        ) AS manifest_rank
                    FROM joined
                )
                SELECT *
                FROM ranked
                WHERE manifest_rank = 1
                ORDER BY product, effective_start, cycle, name, faa_filename, discovered_at
                """,
                params,
            ).fetchall()

    def manifest_source_pages(self, product: str | None = None) -> Sequence[sqlite3.Row]:
        """Return source-page rows for the manifest, optionally filtered by *product*."""
        where = "WHERE product = ?" if product else ""
        params: tuple[object, ...] = (product,) if product else ()
        with self.connect() as conn:
            return conn.execute(
                f"""
                SELECT *
                FROM source_page
                {where}
                ORDER BY product, fetched_at DESC, url
                """,
                params,
            ).fetchall()

    def valid_at(self, product: str, when: date, name: str | None = None) -> Sequence[sqlite3.Row]:
        """Return artifacts for *product* whose validity window covers *when*."""
        params: list[object] = [product]
        name_clause = ""
        if name:
            name_clause = "AND a.name LIKE ?"
            params.append(f"%{name}%")
        params.extend([when.isoformat(), when.isoformat()])
        with self.connect() as conn:
            return conn.execute(
                f"""
                SELECT a.*, v.effective_start, v.effective_end, v.publication_status, v.cycle
                FROM artifact a JOIN artifact_validity v ON v.artifact_id = a.id
                WHERE a.product = ?
                  {name_clause}
                  AND (v.effective_start IS NULL OR v.effective_start <= ?)
                  AND (v.effective_end IS NULL OR ? < v.effective_end)
                ORDER BY v.effective_start DESC, a.downloaded_at DESC, a.discovered_at DESC
                """,
                params,
            ).fetchall()

    def current_cycle(self, product: str, as_of: date) -> sqlite3.Row | None:
        """Return the most recent downloaded cycle that is valid on *as_of*."""
        with self.connect() as conn:
            return conn.execute(
                """
                SELECT v.cycle, v.effective_start, v.effective_end
                FROM artifact a JOIN artifact_validity v ON v.artifact_id = a.id
                WHERE a.product = ?
                  AND a.sha256 IS NOT NULL
                  AND v.cycle IS NOT NULL
                  AND (v.effective_start IS NULL OR v.effective_start <= ?)
                  AND (v.effective_end IS NULL OR ? < v.effective_end)
                GROUP BY v.cycle, v.effective_start, v.effective_end
                ORDER BY v.effective_start DESC
                LIMIT 1
                """,
                (product, as_of.isoformat(), as_of.isoformat()),
            ).fetchone()

    def next_cycle(self, product: str, as_of: date) -> sqlite3.Row | None:
        """Return the earliest downloaded future cycle after *as_of*."""
        with self.connect() as conn:
            return conn.execute(
                """
                SELECT v.cycle, v.effective_start, v.effective_end
                FROM artifact a JOIN artifact_validity v ON v.artifact_id = a.id
                WHERE a.product = ?
                  AND a.sha256 IS NOT NULL
                  AND v.cycle IS NOT NULL
                  AND v.effective_start > ?
                GROUP BY v.cycle, v.effective_start, v.effective_end
                ORDER BY v.effective_start ASC
                LIMIT 1
                """,
                (product, as_of.isoformat()),
            ).fetchone()

    def expired_downloads(self, product: str | None, as_of: date) -> Sequence[sqlite3.Row]:
        """Return downloaded artifacts whose validity window ended before *as_of*."""
        product_clause = "AND a.product = ?" if product else ""
        params: tuple[object, ...] = (as_of.isoformat(), product) if product else (as_of.isoformat(),)
        with self.connect() as conn:
            return conn.execute(
                f"""
                SELECT a.*, v.cycle, v.effective_start, v.effective_end
                FROM artifact a JOIN artifact_validity v ON v.artifact_id = a.id
                WHERE a.sha256 IS NOT NULL
                  AND a.local_blob_path IS NOT NULL
                  AND v.effective_end IS NOT NULL
                  AND v.effective_end <= ?
                  {product_clause}
                ORDER BY a.product, v.effective_end, a.name
                """,
                params,
            ).fetchall()

    def downloaded_artifacts(self, product: str | None = None) -> Sequence[sqlite3.Row]:
        """Return the latest downloaded artifact row per source URL, optionally filtered."""
        product_clause = "AND a.product = ?" if product else ""
        params: tuple[object, ...] = (product,) if product else ()
        with self.connect() as conn:
            return conn.execute(
                f"""
                SELECT a.*, v.cycle, v.effective_start, v.effective_end
                FROM artifact a LEFT JOIN artifact_validity v ON v.artifact_id = a.id
                WHERE a.sha256 IS NOT NULL
                  AND a.local_blob_path IS NOT NULL
                  AND a.id = (
                      SELECT a2.id FROM artifact a2
                      WHERE a2.source_url = a.source_url
                        AND a2.sha256 IS NOT NULL
                        AND a2.local_blob_path IS NOT NULL
                      ORDER BY a2.downloaded_at DESC LIMIT 1
                  )
                  {product_clause}
                ORDER BY a.product, v.effective_start, a.name, a.faa_filename
                """,
                params,
            ).fetchall()

    def active_blob_ref_count(self, local_blob_path: str, as_of: date) -> int:
        """Return the number of non-expired artifact rows that reference *local_blob_path*."""
        with self.connect() as conn:
            return int(
                conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM artifact a JOIN artifact_validity v ON v.artifact_id = a.id
                    WHERE a.local_blob_path = ?
                      AND a.sha256 IS NOT NULL
                      AND (v.effective_end IS NULL OR v.effective_end > ?)
                    """,
                    (local_blob_path, as_of.isoformat()),
                ).fetchone()[0]
            )

    def blob_ref_count_excluding(self, local_blob_path: str, excluded_artifact_ids: set[int]) -> int:
        """Return artifact count for *local_blob_path* excluding the given artifact ids."""
        excluded = sorted(excluded_artifact_ids)
        excluded_clause = ""
        params: list[object] = [local_blob_path]
        if excluded:
            placeholders = ", ".join("?" for _ in excluded)
            excluded_clause = f"AND id NOT IN ({placeholders})"
            params.extend(excluded)
        with self.connect() as conn:
            return int(
                conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM artifact
                    WHERE local_blob_path = ?
                      AND sha256 IS NOT NULL
                      {excluded_clause}
                    """,
                    params,
                ).fetchone()[0]
            )

    def clear_downloaded_path(self, artifact_id: int) -> None:
        """Nullify the blob path and caching headers for *artifact_id*."""
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE artifact
                SET local_blob_path = NULL,
                    etag = NULL,
                    last_modified = NULL
                WHERE id = ?
                """,
                (artifact_id,),
            )
