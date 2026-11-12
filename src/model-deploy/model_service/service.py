"""FastAPI relevance-model service deployed on Cloud Run."""

import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.responses import Response

from model_service.model import FEATURE_NAMES, LogisticModel
from model_service.schemas import Prediction, PredictRequest, PredictResponse


def create_app(model_path: Path | None = None) -> FastAPI:
    """Create an application around one immutable model artifact."""
    path = model_path or Path(os.environ.get("MODEL_PATH", "model/model.json"))
    model = LogisticModel.load(path)
    application = FastAPI(
        title="SurveyScout Relevance Model",
        version="0.1.0",
        description="Serverless paper/subtopic relevance probabilities for SurveyScout.",
    )
    application.state.model = model

    @application.middleware("http")
    async def structured_request_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-request-id"] = request_id
            return response
        finally:
            print(
                json.dumps(
                    {
                        "severity": "ERROR" if status >= 500 else "INFO",
                        "message": "model_request",
                        "request_id": request_id,
                        "path": request.url.path,
                        "status": status,
                        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                        "model_version": model.version,
                    }
                ),
                flush=True,
            )

    @application.get("/health")
    async def health() -> dict[str, str]:
        """Return readiness and the active model version."""
        return {"status": "ok", "model_version": model.version}

    @application.get("/model-info")
    async def model_info() -> dict[str, object]:
        """Describe the immutable artifact without exposing internal training data."""
        return {
            "model_version": model.version,
            "features": list(FEATURE_NAMES),
            "threshold": model.threshold,
        }

    @application.post("/predict", response_model=PredictResponse)
    async def predict(body: PredictRequest) -> PredictResponse:
        """Predict relevance for every instance in the same order."""
        predictions = []
        for instance in body.instances:
            probability, _ = model.predict(instance)
            predictions.append(
                Prediction(
                    arxiv_id=instance.paper.arxiv_id,
                    probability=round(probability, 6),
                    label="relevant" if probability >= model.threshold else "not_relevant",
                )
            )
        return PredictResponse(model_version=model.version, predictions=predictions)

    return application


app = create_app()
