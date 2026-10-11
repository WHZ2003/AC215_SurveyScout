# mcp-service: the library tools (search, grep, filters, citation graph) over MCP, port 8080.
#
# The build context is src/ (see docker-compose.yml), so the shared contract in src/common is
# visible to COPY. Build by hand from the repository root with:
#   docker build -f src/mcp-service/Dockerfile -t surveyscout-mcp-service src

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

FROM python:3.12-slim-bookworm

# No prompts from apt, UTF-8, unbuffered logs (course Dockerfiles). The environment lives in
# /opt/venv, outside /app, so a bind mount of the code over /app never hides it (L04 tutorial).
ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

COPY --from=uv /uv /usr/local/bin/uv

# Run as a non-root user (L02, L04)
RUN useradd -ms /bin/bash app -d /home/app -u 1000 \
    && mkdir -p /app /data /opt/venv /home/app/.cache \
    && chown app:app /app /data /opt/venv /home/app/.cache
USER 1000:1000
WORKDIR /app/mcp-service

# 1. Third-party packages only, exactly as uv.lock says. This layer is reused until the lockfile
#    changes, so a code edit never reinstalls them (L04: dependencies first, code last).
COPY --chown=app:app common/pyproject.toml /app/common/pyproject.toml
COPY --chown=app:app mcp-service/pyproject.toml mcp-service/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-install-package surveyscout-common

# 2. The shared contract and this service's code: the only layers a code edit rebuilds
COPY --chown=app:app common /app/common
COPY --chown=app:app mcp-service ./
RUN uv sync --locked --no-dev --no-editable

EXPOSE 8080
ENTRYPOINT ["python", "-m", "mcp_server.server"]
