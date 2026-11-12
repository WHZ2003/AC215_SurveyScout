"""FastAPI card API deployed on Cloud Run: a title and an abstract in, a paper card out.

The service holds no model. It forwards each request to the Gemini model that model-training
tuned on Vertex AI (`CARD_MODEL`, an endpoint) and checks the answer before returning it.
"""

import json
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, Request
from starlette.responses import Response

from card_service.schemas import CardRequest, CardResponse
from card_service.writer import CardWriter, make_client
from surveyscout_common.cards import CARD_FIELDS

log = logging.getLogger("card_service")


def writer_from_environment() -> CardWriter:
    """The writer the deployed service uses; a missing setting stops the container at start."""
    missing = [name for name in ("GOOGLE_CLOUD_PROJECT", "CARD_MODEL") if not os.environ.get(name)]
    if missing:
        raise RuntimeError(f"Set {', '.join(missing)}")
    client = make_client(
        os.environ["GOOGLE_CLOUD_PROJECT"], os.environ.get("GOOGLE_CLOUD_LOCATION", "us")
    )
    return CardWriter(os.environ["CARD_MODEL"], client)


def create_app(writer: CardWriter | None = None, model_version: str | None = None) -> FastAPI:
    """Create the application around one card writer (tests pass a writer with a fake client)."""
    writer = writer or writer_from_environment()
    version = model_version or os.environ.get("MODEL_VERSION", "unversioned")
    application = FastAPI(
        title="SurveyScout Card API",
        version="0.1.0",
        description="Paper cards written by the Gemini model tuned in model-training.",
    )

    @application.middleware("http")
    async def structured_request_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """One JSON line per request on stdout, which Cloud Run sends to Cloud Logging."""
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.log = {}  # what the endpoint adds: paper id and tokens, never the text
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-request-id"] = request_id
            return response
        finally:
            line = {
                "severity": "ERROR" if status >= 500 else "INFO",
                "message": "card_request",
                "request_id": request_id,
                "path": request.url.path,
                "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "model_version": version,
            }
            print(json.dumps(line | request.state.log), flush=True)

    @application.get("/health")
    def health() -> dict[str, str]:
        """Readiness and the model version; does not call the model."""
        return {"status": "ok", "model_version": version}

    @application.get("/model-info")
    def model_info() -> dict[str, object]:
        """Which model answers and what a card holds."""
        return {"model_version": version, "model": writer.model, "fields": list(CARD_FIELDS)}

    @application.post("/card", response_model=CardResponse)
    def card(body: CardRequest, request: Request) -> CardResponse:
        """Write the card of one paper with the tuned model."""
        request.state.log["arxiv_id"] = body.arxiv_id
        try:
            written = writer.write(body.title, body.abstract)
        except Exception as error:
            log.exception("The card model failed")
            request.state.log["error"] = type(error).__name__
            raise HTTPException(status_code=502, detail="The card model failed") from error
        request.state.log |= {
            "input_tokens": written.input_tokens,
            "output_tokens": written.output_tokens,
        }
        if written.card is None:
            request.state.log["error"] = "incomplete_card"
            raise HTTPException(status_code=502, detail="The model's answer was not a card")
        return CardResponse(
            arxiv_id=body.arxiv_id,
            card=written.card,
            model_version=version,
            input_tokens=written.input_tokens,
            output_tokens=written.output_tokens,
        )

    return application
