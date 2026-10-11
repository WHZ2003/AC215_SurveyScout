# data-versioning: DVC with a GCS remote, as in the course's data-versioning tutorial.
# The repository is mounted at /repo, so DVC tracks the real data/ folder and git sees the .dvc files.
#   docker build -t surveyscout-data-versioning src/data-versioning

FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

COPY --from=uv /uv /usr/local/bin/uv

# git: DVC writes .dvc pointer files that git commits and tags (dataset versions)
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -ms /bin/bash app -d /home/app -u 1000 \
    && mkdir -p /opt/venv /repo \
    && chown app:app /opt/venv /repo \
    && git config --system --add safe.directory /repo
USER 1000:1000
WORKDIR /opt/tool

COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project

WORKDIR /repo
ENTRYPOINT ["/bin/bash"]
