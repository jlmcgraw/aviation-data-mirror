"""Configuration loading for aviation-data-mirror."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel

from .models import ProductConfig


class MirrorConfig(BaseModel):
    """Top-level mirror configuration containing all product definitions."""

    products: dict[str, ProductConfig]


def default_config_path() -> Path:
    """Return the bundled products.yaml path relative to this package."""
    package_root = Path(__file__).resolve().parents[2]
    return package_root / "config" / "products.yaml"


def load_config(path: Path | None = None) -> MirrorConfig:
    """Load and validate the products config from *path*, defaulting to the bundled file."""
    path = path or default_config_path()
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return MirrorConfig.model_validate(raw)
