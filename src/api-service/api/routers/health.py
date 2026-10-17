"""Health and status."""

from typing import Any

from fastapi import APIRouter, Request

from api.routers.dependencies import Library

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    """Liveness for docker compose and Kubernetes; does not touch the library."""
    return {
        "status": "ok",
        "service": "api-service",
        "providers": request.app.state.providers,
        "llm_provider": getattr(
            request.app.state.llm, "provider", type(request.app.state.llm).__name__
        ),
        "memory_schema": "memory-v1",
    }


@router.get("/api/v1/status")
async def status(request: Request, library: Library) -> dict[str, Any]:
    """The providers in use and the library's size and versions, through the MCP server."""
    return {
        "providers": request.app.state.providers,
        "library": await library.call("library_stats", {}),
    }
