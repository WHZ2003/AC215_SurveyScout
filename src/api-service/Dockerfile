# api-service: FastAPI app with the review harness, port 9000.
# It has no shared code, so its build context is its own folder:
#   docker build -t surveyscout-api-service src/api-service

# uv itself, copied from its own image, pinned to the version that wrote uv.lock (L09)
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

RUN useradd -ms /bin/bash app -d /home/app -u 1000 \
    && mkdir -p /app /opt/venv \
    && chown app:app /app /opt/venv
USER 1000:1000
WORKDIR /app

# Dependencies first, from the lockfile; the code last (L04 layer order)
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY --chown=app:app . ./
RUN uv sync --locked --no-dev

EXPOSE 9000
CMD ["uvicorn", "api.service:app", "--host", "0.0.0.0", "--port", "9000"]
