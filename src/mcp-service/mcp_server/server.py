"""The MCP server: the library's read tools for agents (L06 tools and MCP).

Run it with `python -m mcp_server.server`. It serves streamable HTTP at http://<host>:8080/mcp and
a plain health check at /health. Any MCP client can connect: our review harness (api-service),
the Codex baseline (docs/baseline_codex.md), or an MCP inspector.
"""

import logging
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_server.library import Library, LibraryNotReadyError, read_index
from mcp_server.settings import Settings

log = logging.getLogger("mcp_server")

INSTRUCTIONS = """Tools over a library of arXiv papers (title, abstract, metadata, a summary card,
and citation links). Use search_papers for a topic: hybrid combines meaning and exact words;
mode=graph also matches concepts and follows one graph hop. list_communities lists graph topics.
grep_papers for exact terms, names, acronyms or ids in the full entries, filter_papers to restrict
by category, author or year, and get_neighbors to follow citations. Read a paper's full entry with
read_paper before relying on it. Cite papers by their arxiv_id."""

mcp = FastMCP("SurveyScout Library", instructions=INSTRUCTIONS)

_library: Library | None = None
_injected = False


def set_library(library: Library | None) -> None:
    """Use this library for every tool call (tests inject one; None reconnects lazily)."""
    global _library, _injected  # noqa: PLW0603 - one process-wide connection
    _library = library
    _injected = library is not None


def get_library() -> Library:
    """The library, reopened whenever the pipeline has written a new index.

    The pipeline can rebuild the collection while this server runs (a new snapshot, or automated
    retraining in MS5). Reading index.json is cheap, so every call checks the version and the
    server never queries a collection that no longer exists.
    """
    global _library  # noqa: PLW0603
    if _injected and _library is not None:
        return _library
    settings = Settings.from_env()
    if _library is not None:
        current = read_index(settings.data_dir).version_id
        if current == _library.index.version_id:
            return _library
        log.info("Index changed from %s to %s: reopening", _library.index.version_id, current)
    _library = Library.from_settings(settings)
    return _library


Year = Annotated[int | None, Field(description="Inclusive year bound, e.g. 2023")]
Count = Annotated[int, Field(ge=1, le=100, description="How many results to return")]


@mcp.tool
def search_papers(
    query: Annotated[str, Field(description="What to look for, in natural language")],
    k: Count = 10,
    year_min: Year = None,
    year_max: Year = None,
    categories: Annotated[
        list[str] | None, Field(description="Primary arXiv categories to keep, e.g. ['cs.CL']")
    ] = None,
    mode: Annotated[
        Literal["hybrid", "semantic", "keyword", "graph", "vector"],
        Field(
            description="hybrid fuses the meaning-based and the word-based rankings; semantic "
            "uses embeddings only (vector is its legacy alias); keyword uses BM25; graph "
            "fuses semantic, keyword, concept and one-hop graph signals"
        ),
    ] = "hybrid",
    expand_citations: Annotated[
        bool,
        Field(
            description="hybrid only: also return library papers that cite or are cited by "
            "the top three hits"
        ),
    ] = False,
    expand_graph: Annotated[bool, Field(description="graph only: expand one graph hop")] = True,
    profile: Literal["baseline", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4"] = "baseline",
    cutoff_date: Annotated[
        str | None, Field(description="Experiment only: strict published/updated cutoff YYYY-MM-DD")
    ] = None,
    excluded_ids: list[str] | None = None,
    candidate_depth: Annotated[int, Field(ge=1, le=1000)] = 100,
) -> list[dict[str, Any]]:
    """Search with semantic, keyword, hybrid or graph retrieval. Scores retain their own
    meaning: cosine similarity, BM25 and fused rank score are not probabilities."""
    return get_library().retrieve(
        query,
        k,
        year_min,
        year_max,
        categories,
        mode,
        expand_citations,
        expand_graph,
        profile,
        cutoff_date,
        excluded_ids,
        candidate_depth,
    )


@mcp.tool
def graph_search(
    query: str,
    k: Count = 10,
    year_min: Year = None,
    year_max: Year = None,
    categories: list[str] | None = None,
    expand: bool = True,
) -> list[dict[str, Any]]:
    """Compatibility alias for search_papers(mode=graph), including BM25 and graph provenance."""
    return get_library().retrieve(
        query, k, year_min, year_max, categories, mode="graph", expand_graph=expand
    )


@mcp.tool
def list_communities(k: Annotated[int, Field(ge=1, le=200)] = 20) -> list[dict[str, Any]]:
    """List linked-paper communities, largest first, labeled by their shared concepts."""
    return get_library().list_communities(k)


@mcp.tool
def grep_papers(
    pattern: Annotated[
        str, Field(description="A keyword or regular expression, e.g. 'LoRA|QLoRA'")
    ],
    k: Count = 20,
    ignore_case: bool = True,
) -> list[dict[str, Any]]:
    """Keyword search over the paper files, like grep: exact terms, acronyms, author names, ids."""
    return get_library().grep(pattern, k, ignore_case)


@mcp.tool
def read_paper(
    arxiv_id: Annotated[str, Field(description="The paper's arXiv id, e.g. 2401.01234")],
) -> str:
    """The paper's full library entry: metadata, abstract, summary card and in-library citations."""
    return get_library().read_paper(arxiv_id)


@mcp.tool
def filter_papers(
    category: Annotated[str | None, Field(description="Any arXiv category, e.g. cs.LG")] = None,
    author: Annotated[str | None, Field(description="Part of an author's name")] = None,
    year_min: Year = None,
    year_max: Year = None,
    k: Annotated[int, Field(ge=1, le=500)] = 50,
    community: int | None = None,
) -> list[dict[str, Any]]:
    """Select papers by metadata, newest first. Useful before or instead of a search."""
    return get_library().filter_papers(category, author, year_min, year_max, k, community)


@mcp.tool
def get_neighbors(
    arxiv_id: Annotated[str, Field(description="The paper to start from")],
    relation: Annotated[
        str, Field(description="cites, cited_by, coauthors, or related (shared concepts)")
    ] = "cites",
    k: Annotated[int, Field(ge=1, le=500)] = 50,
) -> list[dict[str, Any]]:
    """Follow the citation graph one step; in_library says whether a neighbour can be read."""
    return get_library().neighbors(arxiv_id, relation, k)


@mcp.tool
def library_stats() -> dict[str, Any]:
    """How large the library is, which version it is, and which embedding model it uses."""
    return get_library().stats()


@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    """Liveness for docker compose and Kubernetes; says whether the library is ready."""
    try:
        stats = get_library().stats()
    except (LibraryNotReadyError, Exception) as error:  # report, never crash the probe
        return JSONResponse({"status": "starting", "detail": str(error)}, status_code=503)
    return JSONResponse({"status": "ok", "library": stats})


def main() -> None:
    """Serve over streamable HTTP on all interfaces of the container."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    settings = Settings.from_env()
    mcp.run(transport="http", host="0.0.0.0", port=settings.port, show_banner=False)


if __name__ == "__main__":
    main()
