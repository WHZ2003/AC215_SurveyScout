# SurveyScout relevance-model API for Cloud Run.
FROM ghcr.io/astral-sh/uv:0.13.0 AS uv

FROM python:3.12-slim-bookworm AS base
ENV LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
RUN useradd -ms /bin/bash app -d /home/app -u 1000

FROM base AS build
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY model_service ./model_service
COPY model ./model

FROM build AS dev
# Local tests are optional and are not published on the source-only milestone3 branch.
COPY . ./
RUN uv sync --locked && chown -R app:app /app
USER 1000:1000
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

FROM base AS run
ENV MODEL_PATH=/app/model/model.json \
    PORT=8080
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/model_service /app/model_service
COPY --from=build /app/model /app/model
WORKDIR /app
USER 1000:1000
EXPOSE 8080
CMD ["python", "-m", "model_service"]
