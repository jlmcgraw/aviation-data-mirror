"""Async HTTP client utilities for aviation-data-mirror."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from tqdm import tqdm


@dataclass(frozen=True)
class FetchResult:
    """Result of a plain-text HTTP GET."""

    url: str
    status_code: int
    headers: Mapping[str, str]
    text: str


@dataclass(frozen=True)
class JsonResult:
    """Result of a JSON HTTP GET."""

    url: str
    status_code: int
    headers: Mapping[str, str]
    data: Any


@dataclass(frozen=True)
class DownloadResult:
    """Result of a streaming file download."""

    url: str
    status_code: int
    headers: Mapping[str, str]
    sha256: str | None
    size_bytes: int
    path: Path | None
    not_modified: bool = False


class HttpClient:
    """Thin async HTTP wrapper used by the mirror service."""

    def __init__(
        self,
        timeout: float = 60.0,
        connect_timeout: float = 10.0,
        user_agent: str = "aviation-data-mirror/0.1",
    ) -> None:
        """Initialise with timeout and user-agent settings."""
        self.timeout = timeout
        self.connect_timeout = connect_timeout
        self.headers = {"User-Agent": user_agent}

    async def fetch_text(self, url: str) -> FetchResult:
        """Fetch *url* and return the response body as text."""
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True, headers=self.headers) as client:
            response = await client.get(url)
            response.raise_for_status()
            return FetchResult(str(response.url), response.status_code, response.headers, response.text)

    async def fetch_json(self, url: str, params: Mapping[str, str] | None = None) -> JsonResult:
        """Fetch *url* as JSON, tolerating 4xx responses but raising on 5xx."""
        headers = {**self.headers, "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True, headers=headers) as client:
            response = await client.get(url, params=params)
            if response.status_code >= 500:
                response.raise_for_status()
            return JsonResult(
                str(response.url),
                response.status_code,
                response.headers,
                response.json(),
            )

    async def download(
        self,
        url: str,
        tmp_path: Path,
        etag: str | None = None,
        last_modified: str | None = None,
        progress_desc: str | None = None,
    ) -> DownloadResult:
        """Stream *url* to *tmp_path*, returning the SHA-256 and byte count."""
        headers: dict[str, str] = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        size = 0
        async with (
            httpx.AsyncClient(
                timeout=httpx.Timeout(connect=self.connect_timeout, read=None, write=None, pool=None),
                follow_redirects=True,
                headers=self.headers,
            ) as client,
            client.stream("GET", url, headers=headers) as response,
        ):
            if response.status_code == 304:
                return DownloadResult(url, 304, response.headers, None, 0, None, not_modified=True)
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0) or None
            with (
                tmp_path.open("wb") as fh,
                tqdm(
                    total=total,
                    unit="B",
                    unit_scale=True,
                    unit_divisor=1024,
                    desc=progress_desc or Path(str(response.url).split("?")[0]).name or "download",
                    leave=False,
                ) as progress,
            ):
                async for chunk in response.aiter_bytes():
                    fh.write(chunk)
                    hasher.update(chunk)
                    size += len(chunk)
                    progress.update(len(chunk))
            return DownloadResult(
                str(response.url),
                response.status_code,
                response.headers,
                hasher.hexdigest(),
                size,
                tmp_path,
            )
