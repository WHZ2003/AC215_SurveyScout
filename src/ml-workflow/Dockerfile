# ml-workflow: compiles the training pipeline and submits it to Vertex AI Pipelines.
#
# One lockfile, three images (L04 multi-stage builds; L09 "two images from one lockfile"):
#   build   uv installs exactly what uv.lock says into /opt/venv, dependencies before code
#   dev     build plus the test tools; docker-shell.sh opens a shell in it with the code mounted
#   run     a fresh slim image with /opt/venv and the code only, no uv and no tests (the default
#           target). The image only describes and submits the pipeline: its steps run the
#           model-training image on Vertex AI.
#
# The build context is src/, as for the other Python services. By hand, from the repository root:
#   docker build -f src/ml-workflow/Dockerfile -t surveyscout-ml-workflow src

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

# ---- base: the Python every stage shares, and a non-root user (L02, L04) --------------------
FROM python:3.12-slim-bookworm AS base
ENV LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
RUN useradd -ms /bin/bash app -d /home/app -u 1000

# ---- build: the locked environment in /opt/venv ---------------------------------------------
# /opt/venv is outside /app, so a bind mount of the code over /app never hides it (L04 tutorial)
FROM base AS build
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/ml-workflow

# Dependencies first, exactly as uv.lock says; the code last (L04 layer order)
COPY ml-workflow/pyproject.toml ml-workflow/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY ml-workflow ./
RUN uv sync --locked --no-dev

# ---- dev: the same environment plus pytest ---------------------------------------------------
FROM build AS dev
RUN uv sync --locked \
    && chown -R app:app /app
USER 1000:1000
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# ---- run: only the environment and the code -------------------------------------------------
FROM base AS run
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/ml-workflow/workflow /app/ml-workflow/workflow
WORKDIR /app/ml-workflow
USER 1000:1000
ENTRYPOINT ["python", "-m", "workflow.cli"]
CMD ["help"]
