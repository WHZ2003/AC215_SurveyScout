"""Review runs: start one, then poll it for the live view and the final report."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from api.harness.contracts import RunConfig, RunState

router = APIRouter(prefix="/api/v1", tags=["reviews"])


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
    """A one-line summary of every run in this process."""
    return [
        {
            "run_id": s.run_id,
            "status": s.status,
            "question": s.config.question,
            "papers": len(s.cards),
        }
        for s in request.app.state.runs.all()
    ]
