"""HTML and API discovery adapters for aviation data products."""

from __future__ import annotations

import fnmatch
import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

from bs4 import BeautifulSoup, Tag
from dateutil.parser import parse as parse_date

from .models import DiscoveredArtifact, ProductConfig, PublicationStatus

AERONAV_HOSTS = {"aeronav.faa.gov", "www.faa.gov", "faa.gov"}
DATE_RE = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b",
    re.I,
)
URL_DATE_RE = re.compile(r"(?<!\d)(\d{2})-(\d{2})-(\d{4})(?!\d)")
ISO_URL_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
YYMMDD_RE = re.compile(r"(?:^|[_/-])(\d{2})(\d{2})(\d{2})(?:\D|$)")
PAGE_LAST_MODIFIED_RE = re.compile(r"Page last modified:\s*(.+)", re.I)
APRA_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")


def content_sha256(text: str) -> str:
    """Return the SHA-256 hex digest of *text* encoded as UTF-8."""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def page_last_modified_text(html: str) -> str | None:
    """Extract the ``Page last modified:`` footer text from *html*, or return None."""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    match = PAGE_LAST_MODIFIED_RE.search(text)
    return match.group(1) if match else None


def parse_maybe_date(text: str | None) -> date | None:
    """Parse the first date-like string from *text*, returning None on failure."""
    if not text:
        return None
    match = DATE_RE.search(text.replace("\xa0", " "))
    if not match:
        return None
    try:
        return parse_date(match.group(0), fuzzy=True).date()
    except (ValueError, OverflowError):
        return None


def parse_apra_date(text: str | None) -> date | None:
    """Parse an APRA ``MM/DD/YYYY`` date string, returning None on failure."""
    if not text or not APRA_DATE_RE.match(text):
        return None
    try:
        return parse_date(text).date()
    except (ValueError, OverflowError):
        return None


def classify_format(url: str, label: str = "") -> str:
    """Classify a download URL into a normalised format string."""
    lower = f"{url} {label}".lower()
    path = urlparse(url).path.lower()
    suffix = PurePosixPath(path).suffix.lstrip(".")
    if "geo-tiff" in lower or "geotiff" in lower or "geo_tiff" in lower or "tiff" in lower:
        return "geotiff_zip" if path.endswith(".zip") else "geotiff"
    if "csv" in lower:
        return "csv_zip" if path.endswith(".zip") else "csv"
    if "dat" in lower:
        return "dat_zip" if path.endswith(".zip") else "dat"
    if "kmz" in lower:
        return "kmz"
    if "aixm" in lower or path.endswith(".xml"):
        return "aixm_xml"
    if suffix:
        return suffix
    return "unknown"


def is_download_link(url: str) -> bool:
    """Return True if *url* points to a known downloadable file extension on an FAA host."""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host and host not in AERONAV_HOSTS and not host.endswith(".faa.gov"):
        return False
    path = parsed.path.lower()
    return any(path.endswith(ext) for ext in [".zip", ".pdf", ".csv", ".dat", ".xml", ".kmz", ".kml", ".txt"])


def format_allowed(config: ProductConfig, file_format: str) -> bool:
    """Return True if *file_format* passes the product's include/exclude filter."""
    if config.include_formats is not None and file_format not in config.include_formats:
        return False
    return file_format not in config.exclude_formats


def name_allowed(config: ProductConfig, name: str, filename: str) -> bool:
    """Return True if *name* / *filename* pass the product's name pattern filter."""
    candidates = [name.casefold(), filename.casefold()]
    if config.include_name_patterns is not None:
        include_patterns = [pattern.casefold() for pattern in config.include_name_patterns]
        if not any(fnmatch.fnmatchcase(candidate, pattern) for candidate in candidates for pattern in include_patterns):
            return False
    exclude_patterns = [pattern.casefold() for pattern in config.exclude_name_patterns]
    return not any(fnmatch.fnmatchcase(candidate, pattern) for candidate in candidates for pattern in exclude_patterns)


def safe_filename(value: str, suffix: str = ".zip") -> str:
    """Return a filesystem-safe filename derived from *value*, appending *suffix* if needed."""
    stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in value).strip("_") or "unknown"
    return stem if stem.lower().endswith(suffix.lower()) else f"{stem}{suffix}"


def nearest_heading(tag: Tag) -> str | None:
    """Return the nearest preceding heading text for *tag*, or None."""
    for prev in tag.find_all_previous(["h1", "h2", "h3", "h4", "strong"], limit=6):
        text = prev.get_text(" ", strip=True)
        if text:
            return text
    return None


def row_context(tag: Tag) -> str:
    """Return surrounding row or ancestor text context for *tag*."""
    tr = tag.find_parent("tr")
    if tr:
        return tr.get_text(" ", strip=True)
    parent = tag.parent
    chunks: list[str] = []
    while isinstance(parent, Tag) and parent.name not in {"body", "html"} and len(" ".join(chunks)) < 500:
        txt = parent.get_text(" ", strip=True)
        if txt:
            chunks.append(txt)
        parent = parent.parent
    return " ".join(chunks)


def infer_name(anchor: Tag, url: str, context: str) -> str:
    """Infer the human-readable chart/product name from the anchor and surrounding context."""
    label = anchor.get_text(" ", strip=True)
    path_name = PurePosixPath(urlparse(url).path).name
    if label and label.lower() not in {
        "pdf",
        "geo-tiff",
        "geotiff",
        "zip",
        "csv",
        "dat",
        "file",
    }:
        return label
    tokens = context.split()
    if len(tokens) >= 1:
        # Table row usually begins with the chart/product name, followed by a month.
        month_idx = next(
            (
                i
                for i, t in enumerate(tokens)
                if re.fullmatch(
                    r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec[a-z]*",
                    t,
                    re.I,
                )
            ),
            None,
        )
        if month_idx and month_idx > 0:
            return " ".join(tokens[:month_idx]).strip()
    return PurePosixPath(path_name).stem or url


def url_date(url: str) -> date | None:
    """Extract a date encoded in *url* as MM-DD-YYYY, YYYY-MM-DD, or YYMMDD."""
    match = URL_DATE_RE.search(url)
    if match:
        month, day, year = map(int, match.groups())
        try:
            return date(year, month, day)
        except ValueError:
            return None
    match = ISO_URL_DATE_RE.search(url)
    if match:
        year, month, day = map(int, match.groups())
        try:
            return date(year, month, day)
        except ValueError:
            return None
    filename = PurePosixPath(urlparse(url).path).name
    match = YYMMDD_RE.search(filename)
    if not match:
        return None
    year_short, month, day = map(int, match.groups())
    try:
        return date(2000 + year_short, month, day)
    except ValueError:
        return None


def preceding_date_context(tag: Tag, max_parts: int = 8) -> str:
    """Return a string of preceding text nodes that may contain date information."""
    parts: list[str] = []
    for item in tag.find_all_previous(string=True):
        text = str(item).replace("\xa0", " ").strip()
        if not text:
            continue
        parts.append(text)
        if len(parts) >= max_parts or DATE_RE.search(" ".join(reversed(parts))):
            break
    return " ".join(reversed(parts))


def make_validity_dates(
    product_config: ProductConfig, context: str, url: str | None = None
) -> tuple[date | None, date | None, date | None, str | None, PublicationStatus]:
    """Derive effective-start, effective-end, next-start, cycle label, and publication status."""
    dates = []
    seen_dates: set[date] = set()
    for m in DATE_RE.finditer(context.replace("\xa0", " ")):
        try:
            parsed = parse_date(m.group(0), fuzzy=True).date()
        except (ValueError, OverflowError):
            pass
        else:
            if parsed not in seen_dates:
                dates.append(parsed)
                seen_dates.add(parsed)
    current = dates[0] if dates else None
    nxt = dates[1] if len(dates) > 1 else None
    link_date = url_date(url or "")
    effective = link_date or current
    if effective and product_config.cycle_days:
        use_nxt = effective == current and nxt is not None and nxt > effective
        end = nxt if use_nxt else effective + timedelta(days=product_config.cycle_days)
    else:
        end = nxt if (nxt is not None and (effective is None or nxt > effective)) else None
    if product_config.mutable_urls:
        status = PublicationStatus.LATEST
    elif nxt and effective == nxt:
        status = PublicationStatus.NEXT
    elif effective:
        status = PublicationStatus.CURRENT
    else:
        status = PublicationStatus.UNKNOWN
    cycle = effective.isoformat() if effective else None
    return effective, end, nxt, cycle, status


def discover_generic(product: str, config: ProductConfig, html: str, page_url: str) -> list[DiscoveredArtifact]:
    """Extract download links from an HTML page using the generic FAA table scraper."""
    soup = BeautifulSoup(html, "html.parser")
    artifacts: list[DiscoveredArtifact] = []
    seen: set[tuple[str, str]] = set()
    for a in soup.find_all("a", href=True):
        href = a.get("href")
        url = urljoin(page_url, href)
        if not is_download_link(url):
            continue
        context = f"{preceding_date_context(a)} {row_context(a)}".strip()
        name = infer_name(a, url, context)
        fmt = classify_format(url, a.get_text(" ", strip=True))
        filename = PurePosixPath(urlparse(url).path).name
        if not format_allowed(config, fmt):
            continue
        if not name_allowed(config, name, filename):
            continue
        effective_start, effective_end, next_effective_start, cycle, status = make_validity_dates(config, context, url)
        if config.mutable_urls:
            status = PublicationStatus.LATEST
        key = (url, name)
        if key in seen:
            continue
        seen.add(key)
        artifacts.append(
            DiscoveredArtifact(
                product=product,
                name=name,
                url=url,
                source_page_url=page_url,
                file_format=fmt,
                faa_filename=filename,
                cycle=cycle,
                edition_label=effective_start.isoformat() if effective_start else None,
                effective_start=effective_start,
                effective_end=effective_end,
                next_effective_start=next_effective_start,
                publication_status=status,
                mutable_url=config.mutable_urls,
                metadata={"context": context[:1000], "section": nearest_heading(a)},
            )
        )
    return artifacts


def discover(product: str, config: ProductConfig, html: str, page_url: str) -> list[DiscoveredArtifact]:
    """Discover artifacts from an HTML page; dispatches to the generic extractor."""
    return discover_generic(product, config, html, page_url)


def discover_nasr_edition_pages(
    html: str,
    page_url: str,
    editions: set[str],
) -> list[tuple[str, PublicationStatus]]:
    """Return (url, status) pairs for requested NASR edition pages found in *html*."""
    soup = BeautifulSoup(html, "html.parser")
    pages: list[tuple[str, PublicationStatus]] = []
    candidates: list[tuple[str, date]] = []
    for anchor in soup.find_all("a", href=True):
        url = urljoin(page_url, anchor.get("href"))
        path = urlparse(url).path.lower()
        if "/nasr_subscription/" not in path:
            continue
        effective = url_date(url)
        if effective is None:
            continue
        candidates.append((url, effective))
    today = datetime.now(timezone.utc).date()
    future = sorted(
        ((url, effective) for url, effective in candidates if effective > today),
        key=lambda item: item[1],
    )
    current = sorted(
        ((url, effective) for url, effective in candidates if effective <= today),
        key=lambda item: item[1],
        reverse=True,
    )
    if "preview" in editions and future:
        pages.append((future[0][0], PublicationStatus.NEXT))
    if "current" in editions and current:
        pages.append((current[0][0], PublicationStatus.CURRENT))
    return pages


def discover_nasr_subscription(
    product: str,
    config: ProductConfig,
    html: str,
    page_url: str,
    status: PublicationStatus,
) -> list[DiscoveredArtifact]:
    """Extract the full-subscription ZIP from a NASR edition page."""
    soup = BeautifulSoup(html, "html.parser")
    artifacts: list[DiscoveredArtifact] = []
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href")
        url = urljoin(page_url, href)
        if not is_download_link(url) or not urlparse(url).path.lower().endswith(".zip"):
            continue
        context = f"{preceding_date_context(anchor)} {row_context(anchor)}".strip()
        searchable = f"{anchor.get_text(' ', strip=True)} {context}".casefold()
        effective_start, effective_end, next_effective_start, cycle, _ = make_validity_dates(config, context, url)
        filename = PurePosixPath(urlparse(url).path).name
        if "full subscription file" not in searchable and not filename.lower().startswith(
            "28daysubscription_effective_"
        ):
            continue
        artifacts.append(
            DiscoveredArtifact(
                product=product,
                name="28 Day NASR Subscription",
                url=url,
                source_page_url=page_url,
                file_format="zip",
                faa_filename=filename,
                cycle=cycle,
                edition_label=effective_start.isoformat() if effective_start else None,
                effective_start=effective_start,
                effective_end=effective_end,
                next_effective_start=next_effective_start,
                publication_status=status,
                mutable_url=config.mutable_urls,
                metadata={
                    "context": context[:1000],
                    "section": nearest_heading(anchor),
                },
            )
        )
        break
    return artifacts


def discover_apra(
    product: str, config: ProductConfig, payload: dict[str, Any], source_url: str
) -> list[DiscoveredArtifact]:
    """Extract artifacts from an APRA JSON payload."""
    artifacts: list[DiscoveredArtifact] = []
    seen: set[str] = set()
    for edition in payload.get("edition", []):
        product_data = edition.get("product") or {}
        url = product_data.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        filename = PurePosixPath(urlparse(url).path).name
        name = PurePosixPath(filename).stem or product_data.get("productName") or product
        fmt = classify_format(url, edition.get("format", ""))
        if not format_allowed(config, fmt):
            continue
        if not name_allowed(config, name, filename):
            continue
        effective_start = parse_apra_date(edition.get("editionDate")) or url_date(url)
        effective_end = (
            effective_start + timedelta(days=config.cycle_days) if effective_start and config.cycle_days else None
        )
        edition_name = str(edition.get("editionName", "")).lower()
        if edition_name == "current":
            status = PublicationStatus.CURRENT
        elif edition_name == "next":
            status = PublicationStatus.NEXT
        elif edition_name == "daily":
            status = PublicationStatus.LATEST
        elif edition_name == "modified":
            status = PublicationStatus.UNSCHEDULED
        else:
            status = PublicationStatus.UNKNOWN
        artifacts.append(
            DiscoveredArtifact(
                product=product,
                name=name,
                url=url,
                source_page_url=source_url,
                file_format=fmt,
                faa_filename=filename,
                cycle=effective_start.isoformat() if effective_start else None,
                edition_label=effective_start.isoformat() if effective_start else None,
                effective_start=effective_start,
                effective_end=effective_end,
                publication_status=status,
                mutable_url=config.mutable_urls,
                metadata={"apra": edition},
            )
        )
    return artifacts


def discover_edai(
    product: str, config: ProductConfig, payload: dict[str, Any], source_url: str
) -> list[DiscoveredArtifact]:
    """Extract shapefile artifacts from an EDAI DCAT-US catalog payload."""
    artifacts: list[DiscoveredArtifact] = []
    seen: set[str] = set()
    for dataset in payload.get("dataset", []):
        title = str(dataset.get("title") or "").strip()
        identifier = str(dataset.get("identifier") or "")
        if not title or "id=" not in identifier:
            continue
        formats = {str(distribution.get("format") or "").upper() for distribution in dataset.get("distribution", [])}
        if "ZIP" not in formats:
            continue
        is_pending = "pending" in title.casefold()
        if is_pending and not config.edai_include_pending:
            continue

        parsed = urlparse(identifier)
        query = parse_qs(parsed.query)
        guid = (query.get("id") or [""])[0]
        sublayer_text = (query.get("sublayer") or ["0"])[0]
        if not guid:
            rest = identifier.split("id=", 1)[1]
            parts = rest.split("&")
            guid = parts[0]
            sublayer_text = next(
                (part.split("=", 1)[1] for part in parts[1:] if part.startswith("sublayer=")),
                "0",
            )
        try:
            sublayer = int(sublayer_text)
        except ValueError:
            sublayer = 0
        hub_id = f"{guid}_{sublayer}"
        if hub_id in seen:
            continue
        seen.add(hub_id)

        url = urljoin(str(config.edai_base_url), f"{hub_id}/downloads/data")
        url = f"{url}?{urlencode({'format': 'shp', 'spatialRefId': config.edai_spatial_ref_id})}"
        filename = safe_filename(title)
        fmt = "shapefile_zip"
        if not format_allowed(config, fmt):
            continue
        if not name_allowed(config, title, filename):
            continue
        artifacts.append(
            DiscoveredArtifact(
                product=product,
                name=title,
                url=url,
                source_page_url=source_url,
                file_format=fmt,
                faa_filename=filename,
                cycle="latest",
                edition_label="latest",
                publication_status=PublicationStatus.LATEST,
                mutable_url=config.mutable_urls,
                metadata={
                    "edai": {
                        "guid": guid,
                        "sublayer": sublayer,
                        "hub_id": hub_id,
                        "title": title,
                        "identifier": identifier,
                        "is_pending": is_pending,
                    }
                },
            )
        )
    return artifacts
