.ONESHELL:
.DEFAULT_GOAL:=help
SHELL:=/bin/bash
PACKAGE_TARGET:=src/aviation_data_mirror
IMAGE:=aviation-data-mirror
OUT_DIR?=./aviation_data


# ==== Helpers =========================================================================================================
.PHONY: confirm
confirm:  ## Don't use this directly
	@echo -n "Are you sure? [y/N] " && read ans && [ $${ans:-N} = y ]


.PHONY: help
help:  ## Show help message
	@awk 'BEGIN {FS = ": .*##"; printf "\nUsage:\n  make \033[36m\033[0m\n"} /^[$$()% 0-9a-zA-Z_\/-]+(\\:[$$()% 0-9a-zA-Z_\/-]+)*:.*?##/ { gsub(/\\:/,":", $$1); printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2 } /^##@/ { printf "\n\033[1m%s\033[0m\n", substr($$0, 5) } ' $(MAKEFILE_LIST)


.PHONY: clean
clean:  ## Clean up build artifacts and other junk
	@rm -rf .venv
	@uv run pyclean . --debris
	@rm -rf dist
	@rm -rf .ruff_cache
	@rm -rf .pytest_cache
	@rm -rf .mypy_cache
	@rm -f .coverage*
	@rm -f .junit.xml


# ==== Container (recommended) =========================================================================================
.PHONY: container
container: container/build container/run  ## Build image and run a full sync (shortcut)


.PHONY: container/build
container/build:  ## Build the container image
	container build -t $(IMAGE) . || docker build -t $(IMAGE) .


.PHONY: container/run
container/run: container/init container/sync container/prune container/extract container/manifest  ## Run all pipeline steps in order


.PHONY: container/init
container/init:  ## Initialize the mirror root directory and database
	mkdir -p $(OUT_DIR)
	container run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) init --root /data


.PHONY: container/sync
container/sync:  ## Sync (discover + download) all products
	mkdir -p $(OUT_DIR)
	container run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) sync all --root /data


.PHONY: container/prune
container/prune:  ## Delete expired downloads
	mkdir -p $(OUT_DIR)
	container run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) prune-expired --root /data --delete


.PHONY: container/extract
container/extract:  ## Extract all downloaded archives
	mkdir -p $(OUT_DIR)
	container run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) extract all --root /data


.PHONY: container/discover
container/discover:  ## Discover all products without downloading
	mkdir -p $(OUT_DIR)
	container run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) discover all --root /data


.PHONY: container/manifest
container/manifest:  ## Export a downstream manifest to $(OUT_DIR)/manifest.json
	mkdir -p $(OUT_DIR)
	container run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) manifest --root /data --out /data/manifest.json


# ==== Docker (alias for container targets) ============================================================================
.PHONY: docker
docker: docker/build docker/run  ## Build image and run a full sync (shortcut)


.PHONY: docker/build
docker/build:  ## Build the container image
	docker build -t $(IMAGE) .


.PHONY: docker/run
docker/run: docker/init docker/sync docker/prune docker/extract docker/manifest  ## Run all pipeline steps in order


.PHONY: docker/init
docker/init:  ## Initialize the mirror root directory and database
	mkdir -p $(OUT_DIR)
	docker run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) init --root /data


.PHONY: docker/sync
docker/sync:  ## Sync (discover + download) all products
	mkdir -p $(OUT_DIR)
	docker run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) sync all --root /data


.PHONY: docker/prune
docker/prune:  ## Delete expired downloads
	mkdir -p $(OUT_DIR)
	docker run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) prune-expired --root /data --delete


.PHONY: docker/extract
docker/extract:  ## Extract all downloaded archives
	mkdir -p $(OUT_DIR)
	docker run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) extract all --root /data


.PHONY: docker/discover
docker/discover:  ## Discover all products without downloading
	mkdir -p $(OUT_DIR)
	docker run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) discover all --root /data


.PHONY: docker/manifest
docker/manifest:  ## Export a downstream manifest to $(OUT_DIR)/manifest.json
	mkdir -p $(OUT_DIR)
	docker run --rm -v "$(PWD)/$(OUT_DIR)":/data $(IMAGE) manifest --root /data --out /data/manifest.json


# ==== Quality Control =================================================================================================
.PHONY: qa/test
qa: qa/full  ## Shortcut for qa/full


.PHONY: qa/test
qa/test:  ## Run the tests
	uv run pytest


.PHONY: qa/types
qa/types:  ## Run static type checks
	uv run mypy ${PACKAGE_TARGET} tests --pretty
	uv run basedpyright ${PACKAGE_TARGET} tests
	uv run ty check ${PACKAGE_TARGET}

.PHONY: qa/lint
qa/lint:  ## Run linters
	uv run ruff check ${PACKAGE_TARGET} tests


.PHONY: qa/full
qa/full: qa/format qa/test qa/lint qa/types  ## Run the full set of quality checks
	@echo "All quality checks pass!"


.PHONY: qa/format
qa/format:  ## Run code formatters
	uv run ruff format ${PACKAGE_TARGET} tests
	uv run ruff check --select I --fix ${PACKAGE_TARGET} tests


# ==== Documentation ===================================================================================================
.PHONY: docs
docs: docs/serve  ## Shortcut for docs/serve


.PHONY: docs/build
docs/build:  ## Build the documentation
	uv run mkdocs build --config-file=docs/mkdocs.yaml


.PHONY: docs/serve
docs/serve:  ## Build the docs and start a local dev server
	uv run mkdocs serve --config-file=docs/mkdocs.yaml --dev-addr=localhost:10000


# ==== Other Commands ==================================================================================================
.PHONY: publish
publish: confirm
	@if [[ "$$(git rev-parse --abbrev-ref HEAD)" != "main" ]]; then \
		echo "You must be on the main branch to publish." && exit 1; \
	fi
	@git tag v$$(uv version --short) && git push origin v$$(uv version --short)
