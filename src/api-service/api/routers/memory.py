"""Local inspection and correction API for scoped project memory and evidence."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from api.memory import Memory

router = APIRouter(prefix="/api/v1", tags=["memory"])


@router.get("/projects/{project_id}/memories")
def list_memories(project_id: str, request: Request) -> list[Memory]:
    """List all versions, including stale and superseded entries."""
    return request.app.state.runs.storage.list_memories(project_id)


@router.post("/projects/{project_id}/memories", status_code=201)
def write_memory(project_id: str, candidate: Memory, request: Request) -> Memory:
    """Write a validated candidate; same-key user constraints supersede old versions."""
    if candidate.project_id != project_id:
        raise HTTPException(422, "Project mismatch")
    try:
        return request.app.state.runs.storage.write_memory(candidate)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


class MemoryUpdate(BaseModel):
    """Explicit content revision or invalidation; no verification promotion."""

    content: str | None = None
    status: str | None = None


@router.patch("/projects/{project_id}/memories/{memory_id}")
def update_memory(
    project_id: str, memory_id: str, change: MemoryUpdate, request: Request
) -> Memory:
    """Keep old versions when revising; preserve opposing findings for review."""
    storage = request.app.state.runs.storage
    old = next((m for m in storage.list_memories(project_id) if m.memory_id == memory_id), None)
    if old is None:
        raise HTTPException(404, "Memory not found")
    try:
        if change.status:
            return storage.revoke(project_id, memory_id, change.status)
        if change.content:
            data = old.model_dump(exclude={"memory_id", "created_at", "updated_at"})
            data.update(
                content=change.content,
                supersedes=old.memory_id,
                status="active",
                verification_status="unverified",
            )
            return storage.write_memory(Memory.model_validate(data))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    raise HTTPException(422, "Supply content or status")


@router.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: str, request: Request) -> dict:
    """Read the exact source version used, not a fabricated page reference."""
    source = request.app.state.runs.storage.source(evidence_id)
    if source is None:
        raise HTTPException(404, "Evidence not found")
    return source
