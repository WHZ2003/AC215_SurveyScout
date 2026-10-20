# SurveyScout

**A coverage-tracked literature-review harness over a versioned arXiv library.**

Ask a research question. SurveyScout splits it into subtopics, searches a library of arXiv papers
through MCP tools, judges every paper against every subtopic, searches again where coverage is
thin, and writes a report in which every citation is checked against the papers it accepted.

AC215 Fall 2026 · Yuhui Liu, Ziheng Qi, Wenhao Zhang

## Milestone 2 deliverables

Verified on 2026-10-20 from a fresh clone with no API keys: `make run` reached a healthy stack in
about three minutes ([log](docs/evidence/pipeline_run.log)), and the 248 tests pass.

| Deliverable | Where it is |
|---|---|
| Setup documentation | [Quick start](#quick-start); [docs/environment.md](docs/environment.md); [setup.md](setup.md) (Windows PowerShell) |
| Screenshot of running instances | [docs/images/running_instances.png](docs/images/running_instances.png) |
| Dockerfiles and build instructions | `src/<service>/Dockerfile`; [Build one container](#build-one-container) |
| `pyproject.toml` with uv for each container | `src/<service>/pyproject.toml` and `uv.lock` (the Next.js frontend: `package.json`) |
| `docker-compose.yml`, one command | [docker-compose.yml](docker-compose.yml); `make run` |
| Pipeline documentation and run instructions | [Quick start](#quick-start), [Data pipeline](#data-pipeline) |
| Data versions used by each container | [docs/data_versioning.md](docs/data_versioning.md) |
| Evidence: logs, sample input and output | [pipeline log](docs/evidence/pipeline_run.log), [one paper from arXiv record to model context](docs/evidence/sample/README.md), [all evidence](docs/evidence/README.md) |
| RAG: chunking, vectorization, database | [chunking.py](src/data-processor/processor/chunking.py), [indexing.py](src/data-processor/processor/indexing.py) (embeddings, Chroma), [database.py](src/data-processor/processor/database.py) (PostgreSQL), [graph.py](src/data-processor/processor/graph.py) (concept graph) |
| RAG design and usage | [Retrieval](#retrieval), [docs/architecture.md](docs/architecture.md), [docs/graph_integration.md](docs/graph_integration.md) |
| One end-to-end retrieval example | [docs/retrieval_example.md](docs/retrieval_example.md) (`make retrieval-example`) |
| Mock-up and working app skeleton | [MS1 wireframe](docs/images/wireframe_ms1.png); screenshots of the app: [home](docs/images/frontend_home.png), [run](docs/images/frontend_run.png) |
| Design refined since MS1 | [Changes since MS1](#changes-since-ms1) |

## Quick start

Prerequisites: Docker Desktop with Compose v2, and `make`.

```bash
git clone --branch milestone2 https://github.com/WHZ2003/AC215_SurveyScout.git
cd AC215_SurveyScout
cp .env.example .env    # optional: model keys; with none, every step runs offline
make run                # collect, process, then serve the app
```

The first run builds the images, collects 500 papers from arXiv and their references from
Semantic Scholar, downloads an 80 MB embedding model and indexes everything. Later runs reuse
every stage whose inputs did not change. Keep `LLM_PROVIDER=auto` unless you add a key.

| Address | What |
|---|---|
| http://localhost:3000 | the app: start a review, search the library, open past runs |
| http://localhost:9000/docs | the API (FastAPI) |
| http://localhost:8080/mcp | the library's MCP endpoint |

Other tasks: `make ps`, `make logs`, `make retrieval-example`, `make check`, `make down` (keeps the
data). An existing local SQLite corpus can be served with `docker-compose.local.yml`
([docs/local_run.md](docs/local_run.md)).

## How it works

```mermaid
flowchart LR
    subgraph library [The library, built by the pipeline]
        C[data-collector<br/>arXiv, Semantic Scholar] --> R[(data/raw<br/>versioned snapshots)]
        R --> P[data-processor<br/>files, cards, vectors, concept graph]
        P --> PG[(PostgreSQL)]
        P --> CH[(Chroma)]
        M[mcp-service<br/>library tools over MCP] --> PG & CH
    end
    subgraph review [The review]
        A[api-service<br/>review workflow, memory] -->|MCP| M
        A --> D[DeepSeek or another LLM;<br/>Jev for relevance]
        F[frontend-app<br/>Next.js] -->|HTTP| A
    end
```

### Data pipeline

| Stage | Container | Writes | Version in the [fresh-clone run](docs/evidence/pipeline_run.log) |
|---|---|---|---|
| collect papers | data-collector | `data/raw/arxiv/<version>/papers.jsonl` | `arxiv-20261020-471b9b36` |
| collect citations | data-collector | `data/raw/s2/<version>/citations.jsonl` | `s2-20261020-0def2902` |
| build the library | data-processor | `data/library/papers/<id>.md` with a card; PostgreSQL tables | `library-20261020-a7666ebe` |
| chunk, embed, load | data-processor | `data/processed/`, a Chroma collection | `index-20261020-07907eec` |
| concept graph | data-processor | PostgreSQL concept and link tables, `data/processed/graph.json` | `graph-20261020-aba9d5a0` |

Each version id is a date and a hash of the stage's inputs and output; a stage whose inputs did
not change keeps its output and version. DVC versions the same folders in a GCS bucket.

### Retrieval

- **Chunking**: `recursive` (default), `char` or `semantic`. **Embeddings**: all-MiniLM-L6-v2.
- **Search modes** of the MCP tool `search_papers`:
  - `hybrid` (default): metadata filters, then an embedding ranking (Chroma) and a BM25 keyword
    ranking, fused with reciprocal rank fusion;
  - `semantic` or `keyword`: one ranking alone;
  - `graph`: also matches the query's concepts and adds papers linked to the top hits by shared
    concepts or citations.
- **Other tools**: `grep_papers`, `filter_papers`, `get_neighbors`, `read_paper`,
  `list_communities`, `library_stats`, `graph_search`.

### Review workflow

1. **Plan**: the LLM splits the question into subtopics and search queries.
2. **Search** the library through MCP.
3. **Screen**: Jev, or the LLM six papers per call, gives the probability that each paper supports
   each subtopic. Uncertain pairs go to an LLM adjudicator. An LLM must quote the paper to
   accept it, and code checks the quote.
4. **Card**: one summary per accepted paper.
5. **Re-plan**: from a coverage table, the LLM adds queries where coverage is thin, or asks to
   grep a term or follow a paper's citations. It stops when new rounds find little.
6. **Report**: one section per subtopic; code removes citations of papers that were not accepted.

Code owns the loop, the budgets and the checks. Runs are checkpointed and resumable, and a
project's runs share their memory ([docs/memory.md](docs/memory.md)). With no key, every step
has an offline version.

## Build one container

`make run` builds everything. One service at a time:

| Service | Build | Run |
|---|---|---|
| data-collector | `docker build -f src/data-collector/Dockerfile -t surveyscout-data-collector src` | `docker compose run --rm data-collector all` |
| data-processor | `docker build -f src/data-processor/Dockerfile -t surveyscout-data-processor src` | `docker compose run --rm data-processor all` |
| mcp-service | `docker build -f src/mcp-service/Dockerfile -t surveyscout-mcp-service src` | `docker compose up mcp-service` |
| api-service | `docker build -t surveyscout-api-service src/api-service` | `docker compose up api-service` |
| frontend-app | `docker build -t surveyscout-frontend-app src/frontend-app` | `docker compose up frontend-app` |
| data-versioning | `docker build -t surveyscout-data-versioning src/data-versioning` | `make data-version` |

Each Python Dockerfile has three stages: `build` (uv installs the locked environment), `dev`
(adds the tests; `src/<service>/docker-shell.sh` opens it with the code mounted) and `run`.

Keys live in `.env`, which git ignores; each container receives only the variables it lists
in `docker-compose.yml`. The GCP service account key stays outside the repository and is mounted
read-only ([docs/environment.md](docs/environment.md#secrets)).

## Testing

```bash
make check          # format, lint, config files, Dockerfiles, then every test suite
make test-images    # the same suites inside each service's dev image
```

248 tests run without network, keys or running services, with an 85% coverage floor per suite.

## Changes since MS1

| MS1 plan | Now |
|---|---|
| train a relevance classifier | Jev as the relevance model, the LLM as the comparison |
| one relevance call per paper and subtopic | one call judges a batch of papers against every subtopic |
| fine-tune a model | API models (DeepSeek by default), no fine-tuning |
| vector retrieval | hybrid retrieval, metadata filters, citation and concept graphs |
| an in-memory ledger | persistent runs, evidence and project memory |
| 200k to 400k abstracts | 500 abstracts while the workflow is built; MS3 grows the corpus |

Next (MS3): gold sets from survey papers and an evaluation against simple baselines and Codex
with the same MCP tools; a trained reranker; a larger corpus; GCP.

## Repository layout

```text
src/
  common/            shared records, manifests, tables and embedding models
  data-collector/    arXiv and Semantic Scholar -> versioned raw snapshots
  data-processor/    library files, cards, tables, chunks, embeddings, concept graph
  mcp-service/       the library's tools over MCP
  api-service/       FastAPI: the review workflow and its memory
  frontend-app/      Next.js app
  data-versioning/   DVC with a GCS remote
  model-training/ ml-workflow/ model-deploy/ deployment/   placeholders for MS3 to MS5
docker-compose.yml        the full pipeline and app (make run)
docker-compose.local.yml  the app over an existing local SQLite corpus
docs/                     design, setup, data versions, memory, evidence
data/                     pipeline output, not in git
```
