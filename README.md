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

For the native Windows setup with Gemini, see [docs/local_run.md](docs/local_run.md).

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
   per paper, graph tables in PostgreSQL, chunk vectors in Chroma.
3. **mcp-service** serves the library as MCP tools: semantic search, keyword grep, metadata
   filters and the citation graph.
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
| RAG: chunking, one embedding model for documents and queries, Chroma with cosine, top-k, metadata filters (L05) | data-processor, mcp-service |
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
| Containerized RAG: chunking, vectorization, DB integration | `src/data-processor`, `src/mcp-service` |
| Logs of sample runs and an end-to-end retrieval example | [docs/evidence/](docs/evidence/), [docs/retrieval_example.md](docs/retrieval_example.md) |
| App skeleton with UI and back-end interaction | `src/frontend-app`, `src/api-service` |

## Status

Working end to end, offline or with keys: 500 papers, 15,824 citation edges, 1,138 chunks; the
review loop runs and reports with verified citations. Tests: 122 across six suites, with
coverage from 87% to 98%. Not done yet: the evaluation runner and gold sets, LLM cards for the
whole corpus, the NLI contradiction check, CI, cloud deployment (MS3 to MS5).
