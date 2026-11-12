"""Review runs: start one, then poll it for the live view and the final report."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from api.harness.contracts import RunConfig, RunState

router = APIRouter(prefix="/api/v1", tags=["reviews"])


@router.get("/skills")
async def runtime_skills() -> list[dict]:
    """List implemented local runtime skills and their current fingerprints."""
    from api.harness.skills.registry import list_skills

    return list_skills()


@router.post("/reviews", status_code=202)
async def start_review(config: RunConfig, request: Request) -> dict[str, str]:
    """Start a review in the background and return its id."""
    app = request.app.state
    state = app.runs.start(config, app.providers, app.library_factory, app.llm, app.decider)
    return {"run_id": state.run_id, "status": state.status}


@router.get("/reviews/{run_id}")
async def get_review(run_id: str, request: Request) -> RunState:
    """The run's state: subtopics, cards, budget, events and, when done, the report."""
    state = request.app.state.runs.get(run_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"No run {run_id}")
    return state


@router.get("/reviews")
async def list_reviews(request: Request) -> list[dict[str, Any]]:
    """A one-line summary of persisted runs, including previous service processes."""
    return [
        {
            "run_id": s.run_id,
            "status": s.status,
            "question": s.config.question,
            "papers": len(s.cards),
            "project_id": s.project_id,
            "phase": s.phase,
            "error": s.error,
        }
        for s in request.app.state.runs.all()
    ]


class ResumeRequest(BaseModel):
    """Optional larger budgets: input tokens for an oversized step, calls for a partial run."""

    input_token_budget: int | None = Field(default=None, ge=256, le=100000)
    max_llm_calls: int | None = Field(default=None, ge=5, le=400)
    max_api_attempts: int | None = Field(default=None, ge=1, le=1200)


@router.post("/reviews/{run_id}/resume", status_code=202)
async def resume_review(
    run_id: str, request: Request, options: ResumeRequest | None = None
) -> dict:
    """Continue from saved steps without creating a new run."""
    app = request.app.state
    options = options or ResumeRequest()
    try:
        state = app.runs.resume(
            run_id,
            app.library_factory,
            app.llm,
            app.decider,
            options.input_token_budget,
            options.max_llm_calls,
            options.max_api_attempts,
        )
    except KeyError as error:
        raise HTTPException(404, "Run not found") from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return {"run_id": state.run_id, "status": state.status}


@router.get("/reviews/{run_id}/contexts")
async def contexts(run_id: str, request: Request) -> list:
    """Inspect the exact selected messages and excluded memory IDs."""
    store = request.app.state.runs
    state = store.get(run_id)
    if not state:
        raise HTTPException(404, "Run not found")
    return [store.storage.artifact(key) for key in state.context_ids]
