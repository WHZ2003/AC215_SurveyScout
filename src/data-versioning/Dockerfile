# data-versioning: DVC with a GCS remote, as in the course's data-versioning tutorial.
# The repository is mounted at /repo, so DVC tracks the real data/ folder and git sees the .dvc
# files. Two stages (L04): uv installs DVC in the first; the second ships only the environment.
#   docker build -t surveyscout-data-versioning src/data-versioning

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

# ---- build: DVC, exactly as uv.lock says, in /opt/venv ---------------------------------------
FROM python:3.12-slim-bookworm AS build
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/tool
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project

# ---- run: git (DVC writes .dvc pointer files that git commits and tags) and the environment ---
FROM python:3.12-slim-bookworm AS run
ENV LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -ms /bin/bash app -d /home/app -u 1000 \
    && mkdir -p /repo \
    && chown app:app /repo \
    && git config --system --add safe.directory /repo
COPY --from=build /opt/venv /opt/venv
USER 1000:1000
WORKDIR /repo
ENTRYPOINT ["/bin/bash"]
