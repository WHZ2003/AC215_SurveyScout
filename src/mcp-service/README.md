# mcp-service

The library's read tools, served over the Model Context Protocol (L06) with FastMCP at
`http://localhost:8080/mcp`. It is the only service that knows how the library is stored. Our
review harness and the Codex baseline both use it, so a comparison between them compares the
workflows, not the data access (TF advice; see docs/baseline_codex.md).

| Tool | Kind of access | Backed by |
|---|---|---|
| `search_papers(query, k, year_min, year_max, categories, mode, expand_citations, expand_graph)` | `hybrid` (default), `semantic`, `keyword`, or `graph`; `vector` aliases `semantic` | Chroma, BM25 and SQL graph |
| `graph_search(query, k, year_min, year_max, categories, expand)` | compatibility wrapper for `search_papers(mode="graph")` | same unified retrieval implementation |
| `grep_papers(pattern, k, ignore_case)` | keywords, names, acronyms, ids | the paper files |
| `read_paper(arxiv_id)` | one paper's full entry | the paper files |
| `filter_papers(category, author, year_min, year_max, k, community)` | metadata/community pre-filtering | SQLite or PostgreSQL |
| `get_neighbors(arxiv_id, relation, k)` | citations, co-authors, or shared concepts (`related`) | SQLite or PostgreSQL |
| `list_communities(k)` | linked paper groups and representative concepts | SQLite or PostgreSQL |
| `library_stats()` | sizes and versions | all three |

## Hybrid search

For graph ranking, index bootstrapping, provenance fields and memory compatibility, see
[graph integration](../../docs/graph_integration.md). Graph mode adds concept matching
and a one-hop graph ranking to the semantic/BM25 fusion described below.

Embeddings match meaning but blur exact terms, so `search_papers` ranks every query twice (the TF's
advice that a vector database alone is not enough):

1. **Pre-filter** by year and primary category, the same filters on both sides.
2. **Semantic:** embed the query with the library's model; Chroma returns the nearest chunks, kept
   as the best chunk per paper.
3. **Keyword:** BM25 over titles and abstracts (`mcp_server/keyword.py`, built in memory from the
   papers table on first use): rare shared words count most, long abstracts are discounted.
4. **Fuse** the two rankings with reciprocal rank fusion, `1/(60 + rank)` summed, and de-duplicate
   by paper. Both sides look deeper than `k`, so agreement between them wins.
5. **Score** every hit against the query embedding, also the keyword-only ones, so the caller
   compares all hits on one scale. Each hit reports its two ranks and `found_by`.
6. **Expand** (optional): papers in the library that cite or are cited by the top three hits,
   under the same filters, marked `found_by: citation`.

`mode="semantic"` and `mode="keyword"` return one side alone, for ablations and comparisons.
`grep_papers` remains the exact-pattern tool over the whole paper files, cards included.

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
        result = await client.call_tool("search_papers", {"query": "long context evaluation", "k": 3})
        print(result.data)

asyncio.run(main())
PY
```

Tests build a small library in a temporary folder (SQLite, a local Chroma, the hashing embedder)
and call the tools through an in-memory MCP client:

```bash
cd src/mcp-service && uv run pytest
```
