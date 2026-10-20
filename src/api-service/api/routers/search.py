"""Retrieval: a query in, the retrieved papers and the context an LLM would receive out (MS2)."""

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.harness.contracts import RetrievalMode, normalize_retrieval
from api.library_client import LibraryError
from api.routers.dependencies import Library

router = APIRouter(prefix="/api/v1", tags=["search"])


class SearchRequest(BaseModel):
    """A search over the library: hybrid (meaning and exact words, fused), semantic or keyword."""

    query: str = Field(min_length=2, max_length=500)
    k: int = Field(default=8, ge=1, le=50)
    year_min: int | None = None
    year_max: int | None = None
    categories: list[str] | None = None
    mode: RetrievalMode = "hybrid"
    expand_citations: bool = False
    expand_graph: bool = True

    _mode_alias = field_validator("mode", mode="before")(normalize_retrieval)


class SearchResponse(BaseModel):
    """The retrieved papers and the prompt-ready context built from them."""

    query: str
    results: list[dict[str, Any]]
    context: str = Field(description="What a RAG prompt would include, one block per paper")


def build_context(results: list[dict[str, Any]]) -> str:
    """Format results as the context block of a RAG prompt (L05: prompt + query + context)."""
    blocks = []
    for r in results:
        found = f", found by {' + '.join(r['found_by'])}" if r.get("found_by") else ""
        score = (
            f"cosine similarity {r['similarity']}" if "similarity" in r else f"BM25 {r.get('bm25')}"
        )
        blocks.append(
            f"[{r['arxiv_id']}] {r.get('title')} ({r.get('year') or 'n.d.'}), "
            f"{score}{found}\n{r.get('snippet', '')}"
        )
    return "\n\n".join(blocks)


@router.post("/search")
async def search(request: SearchRequest, library: Library) -> SearchResponse:
    """Retrieve papers through the library's search tool and build the RAG context from them."""
    arguments = request.model_dump(exclude_none=True)
    try:
        results = await library.call("search_papers", arguments)
    except LibraryError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return SearchResponse(query=request.query, results=results, context=build_context(results))
