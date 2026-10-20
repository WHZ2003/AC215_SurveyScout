# SurveyScout

**A coverage-tracked literature-review harness over a versioned arXiv library.**

Ask a research question. SurveyScout splits it into subtopics, searches the library through MCP
tools (meaning and exact words, fused), judges every paper against every subtopic, keeps one card
per accepted paper, searches again where coverage is thin, and writes a report in which every
citation is checked against the papers it accepted. Research state, evidence and project memory
persist, so a run survives a restart and the next run of the same project can build on it.

AC215 Fall 2026 · Yuhui Liu, Ziheng Qi, Wenhao Zhang

![The run view: subtopics with coverage, accepted papers with their cards, the event log](docs/images/frontend_run.png)

## Milestone 2 at a glance

Every MS2 deliverable, and where to find it. Verified on 2026-10-20 from a fresh clone with no API
keys: `make run` reached a healthy stack in about three minutes
([log](docs/evidence/pipeline_run.log)), and the 248 tests pass (`make check`).

| MS2 deliverable | Where it is |
|---|---|
| **1. Environment setup** | |
| Setup documentation | [Quick start](#quick-start) below; [docs/environment.md](docs/environment.md) (laptop, GCP VM, secrets); [setup.md](setup.md) (Windows PowerShell, step by step with checks) |
| Screenshot of running instances | [docs/images/running_instances.png](docs/images/running_instances.png) |
| **2. End-to-end containerized pipeline** | |
| Dockerfiles and build instructions | `src/<service>/Dockerfile` (build, dev and run stages); [Build and run one container](#build-and-run-one-container) |
| A `pyproject.toml` managed with uv for each container | `src/<service>/pyproject.toml` and `uv.lock`, installed with `uv sync --locked` (the Next.js frontend uses `package.json` and `package-lock.json`) |
| `docker-compose.yml`, one command | [docker-compose.yml](docker-compose.yml); `make run` is `docker compose up --build` |
| Pipeline documentation and exact run instructions | [Quick start](#quick-start), [The data pipeline](#the-data-pipeline) |
| Data versions, and which version each container uses | [docs/data_versioning.md](docs/data_versioning.md): content-addressed manifests, DVC |
| Evidence: logs, a small sample input and output | [pipeline log of a fresh clone](docs/evidence/pipeline_run.log); [one paper from arXiv record to model context](docs/evidence/sample/README.md); [all evidence](docs/evidence/README.md) |
| **3. RAG (LLM teams)** | |
| Collection, chunking, vectorization, database | [src/data-collector](src/data-collector); [chunking.py](src/data-processor/processor/chunking.py), [indexing.py](src/data-processor/processor/indexing.py) (embeddings, Chroma), [database.py](src/data-processor/processor/database.py) (PostgreSQL), [graph.py](src/data-processor/processor/graph.py) (concept graph) |
| Pipeline design and usage | [How it works](#how-it-works), [docs/architecture.md](docs/architecture.md), [docs/graph_integration.md](docs/graph_integration.md) |
| One end-to-end retrieval example | [docs/retrieval_example.md](docs/retrieval_example.md), regenerated with `make retrieval-example` |
| **5. Application mock-up** | |
| Mock-up and a working app skeleton | [MS1 wireframe](docs/images/wireframe_ms1.png); the app ([home](docs/images/frontend_home.png), [run](docs/images/frontend_run.png)) in [src/frontend-app](src/frontend-app) over [src/api-service](src/api-service) |
| Design refined since MS1 | [What changed since MS1](#what-changed-since-ms1), including the TF's MS1 feedback |

## Quick start

Prerequisites: Docker Desktop with Compose v2, and `make`. Nothing else: every service brings its
own Python or Node inside its image.

```bash
git clone --branch milestone2 https://github.com/WHZ2003/AC215_SurveyScout.git
cd AC215_SurveyScout
cp .env.example .env    # optional: model keys. With none, every step runs offline
make run                # one command: collect, process, then serve the app
```

The first run builds the images, collects 500 papers from the arXiv API and their references
from Semantic Scholar, downloads an 80 MB embedding model, and indexes everything; later runs
reuse every stage whose inputs did not change. Keep `LLM_PROVIDER=auto` unless you add a key:
`auto` picks the first provider with a key and otherwise runs offline.

| Address | What |
|---|---|
| http://localhost:3000 | the app: start a review, search the library, open past runs |
| http://localhost:9000/docs | the API, interactive (FastAPI) |
| http://localhost:8080/mcp | the library's MCP endpoint, for the Codex baseline or an MCP inspector |

`make` lists every task: `make ps`, `make logs`, `make retrieval-example`, `make test`,
`make test-images`, `make check`, `make down`. `make down` keeps the data and the named volumes.
On Windows, [setup.md](setup.md) gives the same steps in PowerShell. To serve an existing local
SQLite corpus instead of collecting one, see [docs/local_run.md](docs/local_run.md).

## How it works

```mermaid
flowchart LR
    subgraph system1 [Agent system 1: the library, rebuilt by the pipeline]
        C[data-collector<br/>arXiv API, Semantic Scholar] --> R[(data/raw<br/>versioned snapshots)]
        R --> P[data-processor<br/>files, cards, tables, vectors, concept graph]
        P --> L[(data/library<br/>one Markdown file per paper)]
        P --> PG[(PostgreSQL<br/>papers, authors, citations,<br/>concept graph)]
        P --> CH[(Chroma<br/>chunk vectors)]
        M[mcp-service<br/>library tools over MCP] --> L & PG & CH
    end
    subgraph system2 [Agent system 2: the review]
        A[api-service<br/>review workflow, memory] -->|MCP| M
        A -->|relevance| J[Jev or the LLM]
        A -->|plan, cards, report| D[DeepSeek, OpenAI or Gemini]
        A --> S[(PostgreSQL<br/>runs, evidence, memory)]
        F[frontend-app<br/>Next.js] -->|HTTP| A
    end
    X[Codex baseline] -->|MCP| M
```

Following the TF's advice, there are two agent systems. The first keeps a library that is easy
for agents to search: every paper once, as a file, a card, rows in graph tables and vectors. The
second runs the review over it. Both reach the library only through the MCP tools, as does the
Codex baseline, so an evaluation compares workflows and not data access.

### The data pipeline

| Stage | Container | Writes | Version in the [fresh-clone run](docs/evidence/pipeline_run.log) |
|---|---|---|---|
| collect papers | data-collector | `data/raw/arxiv/<version>/papers.jsonl` | `arxiv-20261020-471b9b36` |
| collect citations | data-collector | `data/raw/s2/<version>/citations.jsonl` | `s2-20261020-0def2902` |
| build the library | data-processor | `data/library/papers/<id>.md`, cards | `library-20261020-a7666ebe` |
| library tables | data-processor | PostgreSQL: papers, authors, categories, citations, cards | the library's |
| chunk, embed, load | data-processor | `data/processed/`, a Chroma collection | `index-20261020-07907eec` |
| concept graph | data-processor | PostgreSQL: concepts, paper links, communities; `data/processed/graph.json` | `graph-20261020-aba9d5a0` |

Each version id is a date and a hash of the stage's inputs and output. A stage whose inputs did
not change reuses its output and keeps its version, so `make run` is cheap the second time and
every result traces back to the raw snapshot it came from. The arXiv hash `471b9b36` is the same
as in the first run on 2026-10-11, because the same 500 papers came back. DVC versions the same
folders in a GCS bucket ([docs/data_versioning.md](docs/data_versioning.md)).

### Retrieval (RAG, L05)

- **Chunking**: the three methods of the llm-rag tutorial, `recursive` (default), `char` and
  `semantic`, which cuts where the embedding model sees the topic move.
- **Embeddings**: all-MiniLM-L6-v2 locally (default), OpenAI or Vertex AI. The collection records
  its model, and the MCP server refuses to query it with another one.
- **Four search modes**, all through the MCP tool `search_papers`. Each hit says which signals
  found it.
  - `hybrid` (the API's default): metadata filters first, then a semantic ranking from Chroma and
    a BM25 keyword ranking over titles and abstracts, fused with reciprocal rank fusion and
    de-duplicated by paper; optionally the papers that cite or are cited by the top hits.
  - `semantic` and `keyword`: either side alone.
  - `graph`: the processor also extracts concepts (phrases of two to four words, no model) from
    every chunk, links papers that share specific concepts or cite each other, and groups them
    into communities. Graph mode fuses the semantic, BM25 and concept rankings, then follows one
    link from the top five papers ([docs/graph_integration.md](docs/graph_integration.md)).
- **More ways in**, eight MCP tools in all: `grep_papers` (exact patterns in the paper files),
  `filter_papers` (category, author, year, community), `get_neighbors` (citations, co-authors,
  papers related by concepts), `list_communities`, `read_paper`, `library_stats`, and
  `graph_search`, an alias of `search_papers(mode="graph")`.

[docs/retrieval_example.md](docs/retrieval_example.md) shows one query from request to the
context a model receives, with each retriever's ranks.

### The review workflow (L06, L07)

1. **Plan**: the LLM splits the question into subtopics and queries.
2. **Search**: through MCP in the run's retrieval mode (`hybrid` unless the request says
   otherwise; the app's form preselects `graph`), under the run's year and category limits.
3. **Screen**: Jev judges each new paper against every open subtopic in one request; the LLM
   judges six papers at a time against every open subtopic in one call. Accept above 0.7,
   reject below 0.3, and only the uncertain band goes to an LLM adjudicator, again in batches.
   The LLM accepts a pair only with a quote from the paper's title or abstract, which code
   checks; the quote is kept as the reason the paper is in the review.
4. **Card**: one card per accepted paper, reused from the library when it exists.
5. **Re-plan**: the LLM sees only the coverage table (with the ids and titles of each
   subtopic's best papers) and adds queries where coverage is thin. It may also choose another
   library tool for a gap: grep an exact term, or follow the citations of an accepted paper. The
   harness checks each such lead and runs it under the same filters. The run stops when two
   rounds bring little that is new, or at its round and call limits.
6. **Report**: one section per subtopic from its cards and their abstracts. Code checks that every
   cited id is an accepted paper; an unknown id triggers one rewrite, then it is removed.

The harness, not the model, owns the loop, the budgets, the stopping rule and the citation check.
When the calls left are only enough to write the report, searching stops, so a run ends with a
written report rather than an extract; if a budget runs out anyway, the run is `partial` and
continues with more calls from where it stopped. With DeepSeek on the 500-paper library, a review
now finishes its rounds and writes every section in 38 to 42 of its 80 calls; before batching,
screening alone used all 80 in the first round
([three recorded runs](docs/evidence/deepseek_batch_screening.json)).
Every model call goes through one context builder that decides what that role may see.

### Memory and context

The review keeps four layers of memory in PostgreSQL (SQLite in the local stack):

| Layer | What it holds |
|---|---|
| Evidence | every abstract and snippet a run read, by content hash, so a card traces to its source |
| Task state | the run's checkpoint after every step, so a failed or interrupted run resumes without paying twice |
| Project memory | user constraints, decisions and card findings, shared by the runs of one `project_id` |
| Working context | the exact messages of each model call, and what was left out and why |

Details, rules and recorded verifications: [docs/memory.md](docs/memory.md).

### Providers

| Setting | Values | `auto` picks |
|---|---|---|
| `LLM_PROVIDER` | `deepseek`, `gemini`, `openai`, `offline` | the first whose key is set, in that order; else offline |
| `RELEVANCE_PROVIDER` | `jev`, `llm`, `offline` | Jev with `TYPESAFE_API_KEY`, else the LLM, else retrieval similarity |

DeepSeek is reached through its own API or through OpenRouter (`DEEPSEEK_BASE_URL`; see
`.env.example`). No model is fine-tuned (TF advice); keys come from `.env` at run time and never
enter an image.
Every step has an offline implementation, so `make run` and the tests work with no key at all.

## Build and run one container

`make run` builds every image. To build or run one service on its own:

| Service | Build | Run |
|---|---|---|
| any service in compose | `docker compose build <service>` | `docker compose up <service>` (starts what it depends on) |
| data-collector | `docker build -f src/data-collector/Dockerfile -t surveyscout-data-collector src` | `docker compose run --rm data-collector all` |
| data-processor | `docker build -f src/data-processor/Dockerfile -t surveyscout-data-processor src` | `docker compose run --rm data-processor all` |
| mcp-service | `docker build -f src/mcp-service/Dockerfile -t surveyscout-mcp-service src` | `docker compose up mcp-service` |
| api-service | `docker build -t surveyscout-api-service src/api-service` | `docker compose up api-service` |
| frontend-app | `docker build -t surveyscout-frontend-app src/frontend-app` | `docker compose up frontend-app` |
| data-versioning | `docker build -t surveyscout-data-versioning src/data-versioning` | `make data-version` |

The collector, processor and MCP images build from `src/` so that they can include the shared
package in `src/common`; the others build from their own folder. `--target dev` builds the image
with the tests, which `src/<service>/docker-shell.sh` opens with the code mounted.

## Credentials

No key or credential is in the repository or in an image. Model keys (`DEEPSEEK_API_KEY`,
`TYPESAFE_API_KEY`, ...) live in `.env`, which git and the pre-commit hook refuse; Compose reads it
only to fill the `${VAR}` values of `docker-compose.yml`, and each container receives just the
variables listed under its `environment:`. The GCP service account key stays outside the
repository in `../secrets/`, mounted read-only at `/secrets`, and `GOOGLE_APPLICATION_CREDENTIALS`
points the Google libraries at it (L10). Logs and the API report which providers are in use,
never a key. Setup and the service account's roles: [docs/environment.md](docs/environment.md#secrets).

## Containers and the course conventions

| Convention | Where | Lecture |
|---|---|---|
| One service per container, found by name on the compose network | [docker-compose.yml](docker-compose.yml) | L03, L04 |
| Dependencies before code, so a code edit reuses the dependency layer | every Dockerfile | L04 |
| Multi-stage builds: uv only in `build`; `dev` adds the tests; `run` ships `/opt/venv` and the code | `src/*/Dockerfile` | L04, L09 |
| Slim base images; the frontend's run stage is the standalone Next.js server | `python:3.12-slim-bookworm`, `node:20-alpine` | L04 |
| A non-root user in every image | `USER 1000:1000` | L02, L04 |
| `.dockerignore` keeps caches, environments, data and secrets out of builds | `src/.dockerignore`, `src/*/.dockerignore` | L04 |
| Start order by readiness, not just start | `depends_on` with `service_healthy` and `service_completed_successfully` | L04 |
| Named volumes for databases; bind mounts for data; secrets read-only | `postgres_data`, `chroma_data`, `../secrets:/secrets:ro` | L02, L03 |
| Ports published on localhost only | `127.0.0.1:<port>:<port>` | L04 |
| uv with one lockfile per project, `uv sync --locked`, dependency groups | every `pyproject.toml` | L01, L09 |
| A dev shell per service with the code mounted | `src/<service>/docker-shell.sh` | L02 to L04 |
| Keys only at run time; a service account kept outside the repository | `.env`, `../secrets/` | L10 |

Measured with `docker images`: data-collector 170 MB, data-processor 702 MB, mcp-service 735 MB,
api-service 337 MB, frontend 154 MB. The processor and MCP images carry onnxruntime and Chroma.

### The course template

The layout follows the course template ([dlops-io/project-setup-template](https://github.com/dlops-io/project-setup-template/tree/milestone2)):
one folder per service under `src/`, each with its `Dockerfile`, `pyproject.toml` (uv),
`README.md`, code and `tests/`; PostgreSQL and Chroma in Compose; `.env.example` for settings.
`model-training`, `ml-workflow`, `model-deploy` and `deployment` are the template's placeholders,
each with a README saying what it will hold. Deliberate differences:

| Template | Here | Why |
|---|---|---|
| `uv.lock` in `.gitignore` | every lockfile committed | L09: one locked environment on every machine, `uv sync --locked` |
| `env_file: .env` passes every variable to every container | `.env` only fills `${VAR}`; each service lists what it gets | least privilege: a container sees only its own keys (L04, L10) |
| ports published on all interfaces | `127.0.0.1:<port>` only | L04: nothing reachable from the network by accident |
| api-service on port 8000 | 9000 | 8000 is Chroma's port inside the network; one number per service avoids mix-ups |
| code bind-mounted into the running services | the run images hold the code; `docker-shell.sh` mounts it for development | what `make run` starts is what would be deployed |
| no shared code | `src/common`, a small package the Python services depend on by path | one definition of records, tables and embedding models (L09) |
| | `src/data-versioning` | DVC in a container, as in the data-versioning tutorial |

## Testing and quality (L09)

```bash
make check          # format, lint, YAML, pyproject, lockfiles, Dockerfiles, then every test suite
make test-images    # the same test suites inside each service's dev image: only Docker needed
```

248 hermetic tests (no network, no keys, no running services), with an 85% coverage floor
in every suite; ruff with the rule families of L09; yamllint, validate-pyproject, `uv lock
--check` and hadolint; a pre-commit hook (`make setup`) that runs the fast checks and refuses
`.env` files, service-account keys and large files.

## What changed since MS1

The design is the one of the [MS1 workflow](docs/images/workflow_ms1.png), refined with the TF's
advice and what building it taught us:

| MS1 plan | Now | Why |
|---|---|---|
| a relevance classifier we train | Jev (TypeSafe) as the decision model, the LLM as its comparison | TF advice; Jev returns calibrated probabilities without generating text |
| one relevance call per paper and subtopic | one call judges a batch of papers against every subtopic | membership no longer depends on which query found a paper; a review fits its call budget |
| PEFT fine-tuning | API models, no fine-tuning; DeepSeek by default | TF advice: the contribution is the workflow |
| one pipeline | two agent systems: the library, then the review | TF advice |
| vector retrieval | hybrid: BM25 and vectors fused, metadata filters, citation graph, grep; a concept graph with its own search mode | TF: a vector database alone is not enough |
| a simple baseline | B0, B1 and Codex using the same MCP tools | TF advice: a strong agent with the same tools |
| a fixed search step | the re-planner may also grep a term or follow an accepted paper's citations; code checks and runs it | the model knows what is missing, the harness keeps the action safe (L07) |
| an in-memory ledger | persistent runs, evidence, project memory and audited contexts | resumable runs and reuse across a project |
| 200k to 400k abstracts | 500 abstracts (cs.CL, cs.LG, 2024) while the workflow is built | the pipeline scales by settings; MS3 grows the corpus |

### The TF's MS1 feedback

| Feedback | Where it stands |
|---|---|
| Training a reranker | MS3: gold sets from survey papers give the labels (a survey's references in the library are positives; papers retrieved but not cited are hard negatives), and a reranker trained on them orders the candidates before screening ([src/model-training](src/model-training/README.md)) |
| Agent-assisted paper processing, with labels for metadata pre-filtering | the library is built by its own pipeline: a card per paper, citation and author tables, and now concepts and communities, which `filter_papers` accepts. Next: labels written by an LLM (task, contribution type, modality) as search filters |
| Agentic search that refines queries from what it finds | the re-planner adds queries where coverage is thin and may grep a term or follow an accepted paper's citations, which the harness checks and runs. Next: let it see the key terms of the papers accepted so far |

## Status and next steps

Working now: the containerized pipeline, the versioned library, hybrid and graph retrieval
through MCP, the persistent review workflow with DeepSeek, the app. Next (MS3): gold sets from
survey papers and the evaluation runner (recall against B0, B1 and Codex, with ablations, which
will also show whether graph mode beats hybrid); the reranker; real Jev runs; a larger corpus;
the GCS bucket for DVC and Vertex AI; the contradiction check between cards.
Known limits: evidence is abstract-level, and the citation check validates ids, not whether a
paper supports the sentence citing it ([docs/memory.md](docs/memory.md#verified-behavior-and-remaining-limits)).

## Repository layout

```text
src/
  common/            shared contracts: records, manifests, library tables, embedding models
  data-collector/    arXiv API and Semantic Scholar -> versioned raw snapshots
  data-processor/    library files, cards, tables, chunks, embeddings, Chroma, concept graph
  mcp-service/       the library's tools over MCP: four search modes, grep, filters, graphs
  api-service/       FastAPI: the review workflow, its memory, contexts and providers
  frontend-app/      Next.js app
  data-versioning/   DVC with a GCS remote
  model-training/    template placeholders, each README says what it will hold (MS3 to MS5):
  ml-workflow/         relevance model and evaluation, Vertex AI pipeline,
  model-deploy/        model serving, infrastructure as code
  deployment/
docker-compose.yml        the full pipeline and app (make run)
docker-compose.local.yml  the app over an existing local SQLite corpus (docs/local_run.md)
setup.md                  setup and checks step by step, in PowerShell
Dockerfile.checks         repository checks in a container
scripts/                  retrieval example and verification helpers
tests/                    checks that compose, Dockerfiles and lockfiles agree
docs/                     design, setup, data versions, memory, evidence
data/                     pipeline output: in DVC, not in git
```

## Further reading

- [Architecture: services, both agent systems, decisions, failure handling, evaluation plan](docs/architecture.md)
- [Environment setup on a laptop or a GCP VM, secrets, screenshots](docs/environment.md)
- [Setup and checks step by step on Windows](setup.md)
- [Data versions and DVC](docs/data_versioning.md)
- [Graph retrieval: concepts, communities, the four modes, verification and limits](docs/graph_integration.md)
- [Memory, context assembly, recovery, DeepSeek](docs/memory.md)
- [Evidence: logs, sample input and output, recorded runs](docs/evidence/README.md)
- [The local stack over an existing SQLite corpus, and its verification](docs/local_run.md)
- [Retrieval example](docs/retrieval_example.md)
- [The Codex baseline over the same MCP tools](docs/baseline_codex.md)
- Each service's README in `src/<service>/README.md`
