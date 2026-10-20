"""Retrieval: a query in, the retrieved papers and the context an LLM would receive out (MS2)."""

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api.library_client import LibraryError
from api.routers.dependencies import Library

router = APIRouter(prefix="/api/v1", tags=["search"])

TOOLS = {"graph": "graph_search", "vector": "search_papers"}


class SearchRequest(BaseModel):
    """A search over the library: the graph index by default, or the vector index alone."""

    query: str = Field(min_length=2, max_length=500)
    k: int = Field(default=8, ge=1, le=50)
    year_min: int | None = None
    year_max: int | None = None
    categories: list[str] | None = None
    mode: Literal["graph", "vector"] = Field(
        default="graph",
        description="graph: vector, concept and graph signals fused; vector: Chroma",
    )


class SearchResponse(BaseModel):
    """The retrieved papers and the prompt-ready context built from them."""

    query: str
    results: list[dict[str, Any]]
    context: str = Field(description="What a RAG prompt would include, one block per paper")


def build_context(results: list[dict[str, Any]]) -> str:
    """Format results as the context block of a RAG prompt (L05: prompt + query + context)."""
    blocks = [
        f"[{r['arxiv_id']}] {r.get('title')} ({r.get('year') or 'n.d.'}), "
        f"similarity {r.get('similarity')}"
        + (f", found by {'+'.join(r['signals'])}" if r.get("signals") else "")
        + f"\n{r.get('snippet', '')}"
        for r in results
    ]
    return "\n\n".join(blocks)


@router.post("/search")
async def search(request: SearchRequest, library: Library) -> SearchResponse:
    """Search the graph index (or the vector index alone) and return the best papers."""
    arguments = request.model_dump(exclude_none=True, exclude={"mode"})
    try:
        results = await library.call(TOOLS[request.mode], arguments)
    except LibraryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return SearchResponse(query=request.query, results=results, context=build_context(results))
