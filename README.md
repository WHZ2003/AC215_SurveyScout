# SurveyScout

**A coverage-tracked literature-review harness over an arXiv library.** Ask a research question;
SurveyScout splits it into subtopics, searches a library of arXiv papers, decides which papers
belong with Jev, keeps a short card for each, searches again where coverage is thin, stops when
new searches stop finding new papers, and writes a report whose every citation is checked.

AC215 Fall 2026 · Yuhui Liu, Ziheng Qi, Wenhao Zhang

![The live run view](docs/images/frontend_run.png)

## Quick start

You need Docker Desktop, `uv` and `make`.

```bash
cp .env.example .env    # optional: OPENAI_API_KEY, TYPESAFE_API_KEY; without keys it runs offline
make run                # one command: the data pipeline, then the app
```

| URL | What |
|---|---|
| http://localhost:3000 | the app |
| http://localhost:9000/docs | the API, interactive |
| http://localhost:8080/mcp | the MCP server with the library tools |

`make` lists every task: `make logs`, `make ps`, `make pipeline`, `make test`, `make check`,
`make retrieval-example`, `make data-version`, `make down`.

## How it works

```mermaid
flowchart LR
    C[data-collector] --> D[(data/raw)] --> P[data-processor] --> L[(library files,<br/>PostgreSQL, Chroma)]
    M[mcp-service] --> L
    A[api-service<br/>review harness] -->|MCP| M
    A --> J[Jev] & O[OpenAI]
    F[frontend-app] --> A
    X[Codex baseline] -->|MCP| M
```

1. **data-collector** downloads paper metadata from the arXiv API and citation edges from
   Semantic Scholar into versioned snapshots.
2. **data-processor** is agent system 1: it keeps the library. One Markdown file and one card
   per paper, chunk vectors in Chroma, and a graph index built from the same chunks in
   PostgreSQL: the concepts of every chunk, papers linked by the concepts they share and by
   citations, and topic communities.
3. **mcp-service** serves the library as MCP tools: graph search (the vector hits and the concept
   graph, fused), semantic search, keyword grep, metadata filters, the citation and concept
   graph, and the communities.
4. **api-service** runs agent system 2: planner, retrieval, Jev relevance, cards, re-planning,
   the stop rule, the report and the citation verifier, behind FastAPI.
5. **frontend-app** starts reviews and shows them live.

The design, with the decisions and the context each step sees, is in
[docs/architecture.md](docs/architecture.md).

## Repository

```text
.
├── docker-compose.yml        the pipeline and the app, one command
├── Makefile                  every task (L09: one interface)
├── pyproject.toml            dev tools and the shared ruff rules
├── .env.example              every setting, all optional
├── data/                     DVC-tracked data (README inside)
├── docs/                     architecture, environment, data versioning, baseline, evidence
├── scripts/                  retrieval_example.py
├── tests/                    repository checks: compose, Dockerfiles and locks agree
└── src/
    ├── common/               the shared contract: records, schema, embeddings, manifests
    ├── data-collector/       arXiv and Semantic Scholar -> raw snapshots
    ├── data-processor/       raw -> library, PostgreSQL, Chroma
    ├── mcp-service/          the library tools over MCP (FastMCP)
    ├── api-service/          FastAPI and the review harness
    ├── frontend-app/         Next.js
    └── data-versioning/      DVC with a GCS remote
```

Every Python service has its own `pyproject.toml`, `uv.lock`, `Dockerfile`, `README.md` and tests.

## Course conventions this follows

| Convention | Where |
|---|---|
| uv, with `pyproject.toml` and `uv.lock` per container; `uv sync --locked` (L01, L09) | every service |
| Dockerfiles: slim base, dependencies before code, non-root user, `.dockerignore`, multi-stage for the frontend (L02 to L04) | `src/*/Dockerfile` |
| Compose: build vs image, healthchecks, `service_healthy` and `service_completed_successfully`, named volumes for databases, ports on 127.0.0.1 (L03, L04) | `docker-compose.yml` |
| Secrets outside the repository, mounted read-only; service accounts with least privilege (L04, L10) | `.env.example`, `docs/environment.md` |
| RAG: chunking, one embedding model for documents and queries, Chroma with cosine, top-k, metadata filters, and a graph index fused with the vectors (L05) | data-processor, mcp-service |
| Tools and MCP with FastMCP (L06) | mcp-service |
| Context engineering, harness, action boundary, evaluation by outcome, trajectory and cost (L07) | api-service |
| Format, lint, config checks, coverage, pre-commit hook (L09) | `Makefile`, `.pre-commit-config.yaml` |
| DVC with a GCS remote (data-versioning tutorial) | `src/data-versioning`, `docs/data_versioning.md` |

## Milestone 2 deliverables

| Deliverable | Where |
|---|---|
| Environment, screenshots of running instances | [docs/environment.md](docs/environment.md), `docs/images/` |
| Dockerfiles, `pyproject.toml` with uv per container, compose, run instructions | `src/*`, `docker-compose.yml`, this README |
| One-command pipeline with data versions | `make run`, [docs/data_versioning.md](docs/data_versioning.md) |
| Containerized RAG: chunking, vectorization, vector DB and graph index | `src/data-processor`, `src/mcp-service` |
| Logs of sample runs and an end-to-end retrieval example | [docs/evidence/](docs/evidence/), [docs/retrieval_example.md](docs/retrieval_example.md) |
| App skeleton with UI and back-end interaction | `src/frontend-app`, `src/api-service` |

## Status

Working end to end, offline or with keys: 500 papers, 15,824 citation edges, 1,138 chunks, and
a graph index over the same chunks; the review loop retrieves through it and reports with
verified citations. Tests: 154 across six suites, with coverage from 90% to 98%. Not done yet:
the evaluation runner and gold sets, LLM cards for the whole corpus, the NLI contradiction check,
CI, cloud deployment (MS3 to MS5).

## Changes since the first MS2 commit

The first MS2 commit (`7575dd1`) retrieved by vector search alone. This update adds a **graph
index** next to the vector index and makes it the default retrieval path. Run `git diff 7575dd1`
for every line.

| Area | What changed | Where |
|---|---|---|
| Graph index | A new `graph` step at the end of the pipeline. It extracts concepts from every chunk (a heuristic by default, or OpenAI with `GRAPH_EXTRACTOR=openai`), links papers that share specific concepts (weighted by idf) or cite each other, and groups them into topic communities (Louvain). It writes five new PostgreSQL tables, `processed/concepts-*.jsonl` and `processed/graph.json` | `src/data-processor/processor/graph.py`, `src/common/surveyscout_common/library_schema.py` |
| Concept extractor | One shared extractor, so papers and queries are read the same way, as with the embedding model | `src/common/surveyscout_common/concepts.py` |
| MCP tools | New `graph_search`: vector hits and concept hits fused by reciprocal rank fusion, then one step along the graph, with the same filters on every signal. New `list_communities`; `get_neighbors` adds `related`; `filter_papers` adds `community`; `library_stats` reports the graph | `src/mcp-service/mcp_server/` |
| Review harness | Retrieves with `graph_search` by default; `retrieval: "vector"` keeps vector search alone as an ablation. Each card records which signals found it | `src/api-service/api/harness/` |
| API and app | `POST /api/v1/search` takes `mode` (`graph` or `vector`). The app shows which signals found each paper, its concepts, and the size of the graph | `src/api-service/api/routers/search.py`, `src/frontend-app/src/app/` |
| Retrieval evidence | Regenerated against the stack `make run` starts. It now explains the flow and why each paper was found, compares the same query on vectors alone, and calls the context block "retrieved context", since the search does not call an LLM | `docs/retrieval_example.md`, `scripts/retrieval_example.py` |
| Settings | `GRAPH_EXTRACTOR`, `GRAPH_MAX_DF_RATIO`, `GRAPH_NEIGHBORS`, all optional | `docker-compose.yml`, `.env.example` |
| Tests and docs | Tests go from 122 to 154; the architecture and every affected README describe the graph index | `docs/architecture.md`, `src/*/README.md`, `data/README.md` |

What did not change: data collection, chunking, the Chroma vector index (still loaded, and still
the first signal of `graph_search`), the containers (no new service; the graph lives in the
existing PostgreSQL), and the one-command run.

The regenerated retrieval example ran on a library with no citation edges: Semantic Scholar
rate-limited the collector (HTTP 429, no `S2_API_KEY`), so its graph links come from shared
concepts only. The 15,824 edges above are from the first MS2 run.

