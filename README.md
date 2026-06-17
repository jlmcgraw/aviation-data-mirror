[![Latest Version](https://img.shields.io/pypi/v/aviation-data-mirror?label=pypi-version&logo=python&style=plastic)](https://pypi.org/project/aviation-data-mirror/)
[![Python Versions](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fjlmcgraw%2Faviation-data-mirror%2Fmain%2Fpyproject.toml&style=plastic&logo=python&label=python-versions)](https://www.python.org/)
[![Build Status](https://github.com/jlmcgraw/aviation-data-mirror/actions/workflows/main.yml/badge.svg)](https://github.com/jlmcgraw/aviation-data-mirror/actions/workflows/main.yml)
[![Documentation Status](https://github.com/jlmcgraw/aviation-data-mirror/actions/workflows/docs.yml/badge.svg)](https://jlmcgraw.github.io/aviation-data-mirror/)

# aviation-data-mirror

`aviation-data-mirror` is a Python 3.13 package for mirroring FAA Aeronautical Information Services digital products locally.

This data is converted by [processFaaData](https://github.com/jlmcgraw/processFaaData) into sqlite/spatialite
which is used in the the [aviationMap](https://github.com/jlmcgraw/aviationMap) project and could also be used by EFBs

A full set of data requires ~32GB of free storage

It is designed around four rules:

1. **Discover from FAA product pages** instead of hard-coding download URLs.
2. **Never overwrite downloaded content**; files are stored by SHA-256.
3. **Track effective/validity windows** separately from download time.
4. **Support mutable "latest" URLs**, especially Daily DOF, by recording every observed content hash.

The FAA digital-products landing page links product families such as d-TPP, d-CS, CIFP, VFR raster charts, IFR enroute charts, MVA/MIA, DOF, Daily DOF, and obstacle construction notices.
The mirror also includes the 28-Day NASR Subscription under the `nasr` product key.

Full documentation: [aviation-data-mirror home page](https://jlmcgraw.github.io/aviation-data-mirror)

## Quick start

```bash
make container
```

This runs the complete pipeline in order:
1. Build the container image
2. Initialize the mirror directory and database (`./aviation_data/`)
3. Discover and download all configured products
4. Prune expired downloads
5. Extract downloaded archives
6. Export a JSON manifest to `./aviation_data/manifest.json`

To rebuild the image and re-run from scratch on a different output path:

```bash
make container OUT_DIR=/path/to/storage
```

## Running with Docker / container (recommended)

The image mounts a host directory as `/data`, which becomes the mirror root.
All data persists on the host between runs.

```bash
# Build the image
make container/build      # uses Apple container CLI, falls back to docker
# or
make docker/build

# Initialize + full sync (creates ./aviation_data on the host)
make container/run
# or
make docker/run

# Discover all products without downloading
make container/discover

# Export a downstream manifest to ./aviation_data/manifest.json
make container/manifest
```

The `OUT_DIR` variable controls where data lands (default: `./aviation_data`):

```bash
make container/run OUT_DIR=/mnt/aviation
```

Run one-off commands against an existing mirror:

```bash
docker run --rm -v "$PWD/aviation_data":/data aviation-data-mirror list --root /data
docker run --rm -v "$PWD/aviation_data":/data aviation-data-mirror valid-at vfr 2026-06-01 --root /data
docker run --rm -v "$PWD/aviation_data":/data aviation-data-mirror sync vfr --root /data --limit 1
```

## Install (local development)

```bash
uv venv --python 3.13
uv sync
```

Run commands with `uv run ...`, or activate the environment with `source .venv/bin/activate` and run `aviation-data-mirror ...` directly.

## Initialize a mirror (local)

```bash
uv run aviation-data-mirror init --root ./aviation_data
uv run aviation-data-mirror products
```

This creates:

```text
aviation_data/
  data/blobs/sha256/...
  data/products/...
  db/mirror.sqlite
  tmp/
```

## Discover without downloading

```bash
uv run aviation-data-mirror discover vfr --root ./aviation_data
uv run aviation-data-mirror discover all --root ./aviation_data
uv run aviation-data-mirror list --root ./aviation_data --product vfr
```

## Download

FAA chart/product files can be large. Start with `--limit` while testing:

```bash
uv run aviation-data-mirror sync daily_dof --root ./aviation_data --limit 2
uv run aviation-data-mirror sync vfr --root ./aviation_data --limit 1
```

Then run full syncs intentionally:

```bash
uv run aviation-data-mirror sync all --root ./aviation_data
```

## Delete downloaded product files

Delete is dry-run by default:

```bash
uv run aviation-data-mirror delete vfr --root ./aviation_data
uv run aviation-data-mirror delete all --root ./aviation_data
```

Actually remove product paths and unreferenced blobs with `--delete`:

```bash
uv run aviation-data-mirror delete vfr --root ./aviation_data --delete
```

Blobs referenced by other downloaded artifacts are retained. The mirror clears
local path/cache-validator metadata for deleted artifacts so later syncs can
download the files again.

## Extract downloaded archives

Every ZIP-like product is recursively extracted during sync. To apply the same
post-processing to files that were downloaded before this behavior existed, run:

```bash
uv run aviation-data-mirror extract all --root ./aviation_data
uv run aviation-data-mirror extract cifp --root ./aviation_data
```

Extraction output is written beside each product file under `extracted/`, and
nested ZIP files are expanded recursively.

Use `--refresh` to remove existing generated extraction directories first:

```bash
uv run aviation-data-mirror extract all --root ./aviation_data --refresh
```

## Prune expired artifacts

Remove downloads whose validity window has passed (dry-run by default):

```bash
uv run aviation-data-mirror prune-expired --root ./aviation_data --as-of 2026-06-01
uv run aviation-data-mirror prune-expired --root ./aviation_data --delete
```

## Query by validity date

```bash
uv run aviation-data-mirror valid-at vfr 2026-06-01 --root ./aviation_data --name Albuquerque
uv run aviation-data-mirror valid-at daily_dof 2026-05-16 --root ./aviation_data
```

## Export a downstream manifest

Use the manifest as the handoff contract for tools that build databases,
seamless charts, or QGIS map inputs:

```bash
uv run aviation-data-mirror manifest --root ./aviation_data --out ./aviation_data/manifest.json
uv run aviation-data-mirror manifest --root ./aviation_data --product cifp --out ./aviation_data/cifp-manifest.json
```

By default, the manifest includes only downloaded artifacts. Add
`--include-pending` to include discovered but not-yet-downloaded records.

The JSON includes:

- configured product source URLs and adapters
- fetched source pages/manifests
- each artifact's source URL, FAA filename, cycle, validity window, hash, size,
  blob path, product path, and extracted directory when one exists
- product `current` and `next` aliases when present

Downstream tools should prefer the manifest `paths.product` entry for normal
inputs and use `paths.blob` when they need immutable content-addressed files.
See `DATA_LAYOUT.md` for a fuller description of what is stored where and how
other tools should consume it.

## Scheduling

Example cron entries using the container image:

```cron
# Daily discovery of all pages at 03:15 local time
15 3 * * * docker run --rm -v /srv/aviation_data:/data aviation-data-mirror discover all --root /data

# Daily DOF full sync at 04:15 local time
15 4 * * * docker run --rm -v /srv/aviation_data:/data aviation-data-mirror sync daily_dof --root /data

# Weekly sync for unscheduled/changing products
15 5 * * 2 docker run --rm -v /srv/aviation_data:/data aviation-data-mirror sync mva_mia --root /data
```

For production, prefer a `systemd` timer or container scheduler and run high-volume products around FAA cycle windows.

## Configuration

Edit `config/products.yaml` or pass your own config:

```bash
uv run aviation-data-mirror sync vfr --config ./my-products.yaml --root ./aviation_data
```

Important fields:

```yaml
products:
  vfr:
    url: "https://www.faa.gov/air_traffic/flight_info/aeronav/digital_products/vfr/"
    adapter: faa_table
    cycle_days: 56
    next_available_days_before_effective: 20
    mutable_urls: false
```

## Database

SQLite schema includes:

- `source_page`: fetched FAA manifest/page metadata.
- `artifact`: discovered/downloaded file records.
- `artifact_validity`: effective dates, cycle labels, publication status.
- `download_event`: operational history.

## Notes and limitations

- The included parser is intentionally resilient and generic. FAA pages are semi-structured static HTML, and product-specific parser refinements can be added in `discovery.py`.
- Some products do not expose clean effective dates near every link. Those artifacts are still mirrored and can later be enriched by parser-specific logic.
- This package stores original artifacts. It does not certify data for operational aviation use.

## FAA API reference

The FAA APRA (Aeronautical Products & Raster Applications) API is documented at:
<https://app.swaggerhub.com/apis/FAA/APRA/1.2.0>
