# mcp-service

The library's read tools, served over the Model Context Protocol (L06) with FastMCP at
`http://localhost:8080/mcp`. It is the only service that knows how the library is stored. Our
review harness and the Codex baseline both use it, so a comparison between them compares the
workflows, not the data access (TF advice; see docs/baseline_codex.md).

| Tool | Kind of access | Backed by |
|---|---|---|
| `graph_search(query, k, year_min, year_max, categories, expand)` | the graph index: semantic and concept hits fused, then one step along the graph | Chroma, PostgreSQL |
| `search_papers(query, k, year_min, year_max, categories)` | semantic only | Chroma |
| `grep_papers(pattern, k, ignore_case)` | keywords, names, acronyms, ids | the paper files |
| `read_paper(arxiv_id)` | one paper's full entry | the paper files |
| `filter_papers(category, author, year_min, year_max, k, community)` | metadata pre-filtering | PostgreSQL |
| `get_neighbors(arxiv_id, relation, k)` | citations, co-authors, papers sharing concepts (`related`) | PostgreSQL |
| `list_communities(k)` | the library's topics: communities of linked papers | PostgreSQL |
| `library_stats()` | sizes and versions | all three |

`graph_search` ranks papers by three signals and fuses them with reciprocal rank fusion
(`1 / (60 + rank)` per signal), so their scores never need one scale:

1. **vector:** the nearest chunks in Chroma, as `search_papers` finds them.
2. **concept:** the papers that hold the query's concepts (`surveyscout_common.concepts`, the
   same extractor the pipeline used), by summed idf; one shared word is not enough.
3. **graph:** the papers linked to the five best of 1 and 2, by shared concepts or citations.

All three apply the same year and category filters. Each result says which `signals` found it,
which query `concepts` it holds and which hits it is `related_to`, and keeps its best chunk and
similarity. With an empty graph, `graph_search` returns the vector ranking.

`GET /health` answers `ok` with the library's stats once the pipeline has built the library, and
`503 starting` before that; compose waits on it.

The service reads `processed/index.json` to find the collection and its embedder, and refuses
to start querying a collection made with a different embedder (L05: documents and queries in the
same space).

## Run and try

```bash
make run                     # from the repository root
cd src/mcp-service
uv run python - <<'PY'
import asyncio
from fastmcp import Client

async def main():
    async with Client("http://localhost:8080/mcp") as client:
        result = await client.call_tool("graph_search", {"query": "long context evaluation", "k": 3})
        print(result.data)

asyncio.run(main())
PY
```

Tests build a small library in a temporary folder (SQLite, a local Chroma, the hashing embedder)
and call the tools through an in-memory MCP client:

```bash
cd src/mcp-service && uv run pytest
```
