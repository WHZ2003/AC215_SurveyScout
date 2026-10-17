# api-service: FastAPI app with the review harness, port 9000.
# Root context also supplies the verification scripts (never .env or local environments).
#   docker build -f src/api-service/Dockerfile -t surveyscout-api-service .

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

FROM python:3.12-slim-bookworm AS base

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

COPY --from=uv /uv /usr/local/bin/uv

RUN useradd -ms /bin/bash app -d /home/app -u 1000 \
    && mkdir -p /app /opt/venv \
    && chown app:app /app /opt/venv
USER 1000:1000
WORKDIR /app

# Dependencies first, from the lockfile; the code last (L04 layer order)
COPY --chown=app:app src/api-service/pyproject.toml src/api-service/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY --chown=app:app src/api-service/ ./
RUN uv sync --locked --no-dev

FROM base AS verification
ENV SURVEYSCOUT_CONTAINER=1
COPY --chown=app:app scripts/ /checks/
CMD ["python", "/checks/verify_memory.py"]

FROM base AS tests
ENV PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
RUN uv sync --locked --group test
CMD ["python", "-m", "pytest", "-p", "pytest_cov", "-q"]

FROM base AS runtime
EXPOSE 9000
CMD ["uvicorn", "api.service:app", "--host", "0.0.0.0", "--port", "9000"]
