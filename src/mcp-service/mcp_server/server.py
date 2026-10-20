"""The MCP server: the library's read tools for agents (L06 tools and MCP).

Run it with `python -m mcp_server.server`. It serves streamable HTTP at http://<host>:8080/mcp and
a plain health check at /health. Any MCP client can connect: our review harness (api-service),
the Codex baseline (docs/baseline_codex.md), or an MCP inspector.
"""

import logging
from typing import Annotated, Any

from fastmcp import FastMCP
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_server.library import Library, LibraryNotReadyError, read_index
from mcp_server.settings import Settings

log = logging.getLogger("mcp_server")

INSTRUCTIONS = """Tools over a library of arXiv papers (title, abstract, metadata, a summary card,
citation links, and a graph of the concepts papers share). Use graph_search first for a question
in natural language: it fuses semantic search with the concept graph. Use search_papers for
semantic search alone, grep_papers for exact terms, names, acronyms or ids, filter_papers to
restrict by category, author, year or graph community, list_communities for the topics of the
library, and get_neighbors to follow citations or shared concepts. Read a paper's full entry with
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
) -> list[dict[str, Any]]:
    """Semantic search: the papers whose title and abstract are closest in meaning to the query."""
    return get_library().search(query, k, year_min, year_max, categories)


@mcp.tool
def graph_search(
    query: Annotated[str, Field(description="What to look for, in natural language")],
    k: Count = 10,
    year_min: Year = None,
    year_max: Year = None,
    categories: Annotated[
        list[str] | None, Field(description="Primary arXiv categories to keep, e.g. ['cs.CL']")
    ] = None,
    expand: Annotated[
        bool, Field(description="Also follow shared concepts and citations from the best hits")
    ] = True,
) -> list[dict[str, Any]]:
    """Hybrid search over the graph index: semantic hits and concept hits, fused, then one step
    along shared concepts and citations. `signals` says which of vector, concept and graph found
    each paper; `concepts` lists the query concepts it mentions, `related_to` its linked hits."""
    return get_library().graph_search(query, k, year_min, year_max, categories, expand)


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
    community: Annotated[
        int | None, Field(description="A community_id from list_communities")
    ] = None,
) -> list[dict[str, Any]]:
    """Select papers by metadata, newest first. Useful before or instead of a search."""
    return get_library().filter_papers(
        category, author, year_min, year_max, k=k, community=community
    )


@mcp.tool
def get_neighbors(
    arxiv_id: Annotated[str, Field(description="The paper to start from")],
    relation: Annotated[
        str,
        Field(
            description="cites (its references), cited_by, coauthors, or related (shared concepts)"
        ),
    ] = "cites",
    k: Annotated[int, Field(ge=1, le=500)] = 50,
) -> list[dict[str, Any]]:
    """Follow the graph one step; in_library says whether a neighbour can be read."""
    return get_library().neighbors(arxiv_id, relation, k)


@mcp.tool
def list_communities(
    k: Annotated[int, Field(ge=1, le=200, description="How many communities")] = 20,
) -> list[dict[str, Any]]:
    """The library's topics: communities of papers linked by shared concepts, largest first."""
    return get_library().list_communities(k)


@mcp.tool
def library_stats() -> dict[str, Any]:
    """How large the library and its graph index are, their versions, and the embedding model."""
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
