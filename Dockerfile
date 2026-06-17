#
# Builds the `aviation-data-mirror` CLI image. Works with both the Docker engine
# and Apple's `container` CLI (vanilla OCI features only — no BuildKit-only mounts).

FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:/root/.local/bin:$PATH

# ca-certificates required for httpx TLS connections to FAA/ArcGIS APIs
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# Install uv from its official image (works in any OCI builder, no curl required).
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

WORKDIR /app

# Lockfile-first install for layer caching.
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY config ./config
RUN uv sync --frozen --no-dev

VOLUME ["/data"]
WORKDIR /data

ENTRYPOINT ["aviation-data-mirror"]
CMD ["--help"]
