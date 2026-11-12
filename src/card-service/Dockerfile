# card-service: the card API on Cloud Run. It holds no model: it calls the Gemini model that
# model-training tuned on Vertex AI.
#
# One lockfile, three images (L04 multi-stage builds; L09 "two images from one lockfile"):
#   build   uv installs exactly what uv.lock says into /opt/venv, dependencies before code
#   dev     build plus the test tools; its default command runs the tests
#   run     a fresh slim image with /opt/venv and the code only, no uv and no tests (the default
#           target, and the image Cloud Run runs)
#
# The build context is src/, so the shared package in src/common is visible to COPY. By hand,
# from the repository root:
#   docker build -f src/card-service/Dockerfile -t surveyscout-card-service src

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

# ---- base: the Python every stage shares, and a non-root user (L02, L04) --------------------
FROM python:3.12-slim-bookworm AS base
ENV LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
RUN useradd -ms /bin/bash app -d /home/app -u 1000

# ---- build: the locked environment in /opt/venv ---------------------------------------------
FROM base AS build
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/card-service

# 1. Third-party packages only, exactly as uv.lock says. This layer is reused until the lockfile
#    changes, so a code edit never reinstalls them (L04: dependencies first, code last).
COPY common/pyproject.toml /app/common/pyproject.toml
COPY card-service/pyproject.toml card-service/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-install-package surveyscout-common

# 2. The shared package and this service's code: the only layers a code edit rebuilds
COPY common /app/common
COPY card-service ./
RUN uv sync --locked --no-dev --no-editable

# ---- dev: the same environment plus pytest; src/common becomes editable ----------------------
FROM build AS dev
RUN uv sync --locked \
    && chown -R app:app /app
USER 1000:1000
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# ---- run: only the environment and the code -------------------------------------------------
FROM base AS run
ENV PORT=8080
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/card-service/card_service /app/card-service/card_service
WORKDIR /app/card-service
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "card_service"]
