"""The FastAPI app: `uvicorn api.service:app --host 0.0.0.0 --port 9000`.

Interactive docs are at http://localhost:9000/docs once the service runs.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.library_client import MCPLibraryClient
from api.routers import health, memory, papers, reviews, search
from api.runs import RunStore, make_decider, make_llm
from api.settings import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app with its routers and the state the routers share."""
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Create the shared state once, at startup."""
        llm = make_llm(settings)
        decider = make_decider(settings, llm)
        app.state.llm = llm
        app.state.decider = decider
        app.state.providers = {"llm": llm.name if llm else "offline", "relevance": decider.name}
        app.state.runs = RunStore(settings.database_url)
        if not hasattr(app.state, "library_factory"):
            app.state.library_factory = lambda: MCPLibraryClient(settings.mcp_url)
        try:
            yield
        finally:
            await app.state.runs.close()

    app = FastAPI(
        title="SurveyScout API",
        description="A coverage-tracked literature-review harness over an arXiv library",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    for router in (health.router, search.router, papers.router, reviews.router, memory.router):
        app.include_router(router)
    return app


app = create_app()
