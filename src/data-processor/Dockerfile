# data-processor: raw snapshots -> library files, PostgreSQL tables, chunks, embeddings, Chroma.
#
# One lockfile, three images (L04 multi-stage builds; L09 "two images from one lockfile"):
#   build   uv installs exactly what uv.lock says into /opt/venv, dependencies before code
#   dev     build plus the test tools; docker-shell.sh opens a shell in it with the code mounted
#   run     a fresh slim image with /opt/venv and the code only, no uv and no tests (the default
#           target, and what docker compose runs)
#
# The build context is src/ (see docker-compose.yml), so the shared package in src/common is
# visible to COPY. By hand, from the repository root:
#   docker build -f src/data-processor/Dockerfile -t surveyscout-data-processor src

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

# ---- base: the Python every stage shares, and a non-root user (L02, L04) --------------------
# ~/.cache holds the embedding model, downloaded once into the model_cache volume
FROM python:3.12-slim-bookworm AS base
ENV LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
RUN useradd -ms /bin/bash app -d /home/app -u 1000 \
    && mkdir -p /data /home/app/.cache \
    && chown app:app /data /home/app/.cache

# ---- build: the locked environment in /opt/venv ---------------------------------------------
# /opt/venv is outside /app, so a bind mount of the code over /app never hides it (L04 tutorial)
FROM base AS build
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/data-processor

# 1. Third-party packages only, exactly as uv.lock says. This layer is reused until the lockfile
#    changes, so a code edit never reinstalls them (L04: dependencies first, code last).
COPY common/pyproject.toml /app/common/pyproject.toml
COPY data-processor/pyproject.toml data-processor/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-install-package surveyscout-common

# 2. The shared package and this service's code: the only layers a code edit rebuilds
COPY common /app/common
COPY data-processor ./
RUN uv sync --locked --no-dev --no-editable

# ---- dev: the same environment plus pytest; src/common becomes editable, so mounted edits are live
FROM build AS dev
RUN uv sync --locked \
    && chown -R app:app /app
USER 1000:1000
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# ---- run: only the environment and the code -------------------------------------------------
FROM base AS run
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/data-processor/processor /app/data-processor/processor
WORKDIR /app/data-processor
USER 1000:1000
ENTRYPOINT ["python", "-m", "processor.cli"]
CMD ["help"]
