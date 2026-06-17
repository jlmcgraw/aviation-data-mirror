"""Data models for aviation-data-mirror."""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class ArtifactStatus(StrEnum):
    """Lifecycle status of a discovered artifact."""

    DISCOVERED = "discovered"
    DOWNLOADED = "downloaded"
    UNCHANGED = "unchanged"
    FAILED = "failed"


class PublicationStatus(StrEnum):
    """Publication edition status of an artifact."""

    CURRENT = "current"
    NEXT = "next"
    LATEST = "latest"
    UNSCHEDULED = "unscheduled"
    UNKNOWN = "unknown"


class ProductConfig(BaseModel):
    """Configuration for a single mirrored product."""

    model_config = ConfigDict(extra="allow")

    url: HttpUrl
    adapter: str = "generic"
    cycle_days: int | None = None
    next_available_days_before_effective: int | None = None
    mutable_urls: bool = False
    include_formats: set[str] | None = None
    exclude_formats: set[str] = Field(default_factory=set)
    include_name_patterns: list[str] | None = None
    exclude_name_patterns: list[str] = Field(default_factory=list)
    apra_base_url: str = "https://external-api.faa.gov/apra/"
    apra_path: str | None = None
    apra_editions: list[str] = Field(default_factory=lambda: ["current"])
    apra_params: dict[str, str] = Field(default_factory=dict)
    apra_requests: list[dict[str, Any]] = Field(default_factory=list)
    apra_min_artifacts: int | None = None
    apra_fallback_url: HttpUrl | None = None
    edai_base_url: str = "https://hub.arcgis.com/api/v3/datasets/"
    edai_spatial_ref_id: int = 4326
    edai_include_pending: bool = False

    @field_validator("apra_base_url", "edai_base_url", mode="before")
    @classmethod
    def ensure_trailing_slash(cls, value: str) -> str:
        """Ensure the URL ends with a trailing slash."""
        return value if value.endswith("/") else f"{value}/"


class DiscoveredArtifact(BaseModel):
    """A single downloadable artifact discovered from a source page."""

    product: str
    name: str
    url: str
    file_format: str = "unknown"
    source_page_url: str
    faa_filename: str | None = None
    cycle: str | None = None
    edition_label: str | None = None
    effective_start: date | None = None
    effective_end: date | None = None
    next_effective_start: date | None = None
    release_date: date | None = None
    reflects_changes_from: date | None = None
    reflects_changes_to: date | None = None
    publication_status: PublicationStatus = PublicationStatus.UNKNOWN
    mutable_url: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    discovered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def storage_key(self) -> str:
        """Return a filesystem-safe storage key for this artifact."""
        safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in self.name).strip("_")
        return f"{self.product}/{self.cycle or 'uncycled'}/{safe_name}/{self.file_format}"
