<div align="center">

<img src="docs/images/surveyscout_logo.svg" alt="SurveyScout" width="520">

**A coverage-tracked literature-review harness over a versioned arXiv library**

[Quick start](#quick-start) | [MS2 deliverables](#milestone-2-deliverables) | [Architecture](docs/architecture.md) | [Evidence](docs/evidence/README.md)

</div>

Ask a research question. SurveyScout splits it into subtopics, searches a library of arXiv papers
through MCP tools, judges every paper against every subtopic, searches again where coverage is
thin, and writes a report in which every citation is checked against the papers it accepted.

AC215 Fall 2026 · Yuhui Liu, Ziheng Qi, Wenhao Zhang

Optional [retrieval and reranking experiments](#retrieval-experiments) compare Qwen dense+sparse,
local Cross-Encoder reranking, and query variants. **BM25 + MiniLM remains the default.**
The bounded reranking experiments run locally without paid API calls.

## Milestone 2 deliverables

Verified on 2026-10-20 from a fresh clone with no API keys: `make run` reached a healthy stack in
about three minutes ([log](docs/evidence/pipeline_run.log)), and the 246 tests pass.

| MS2 deliverable | Where it is |
|---|---|
| **1. Virtual environment setup** | |
| Setup documentation | [setup.md](setup.md) (step by step in PowerShell, with checks); [docs/environment.md](docs/environment.md) (laptop or GCP VM, secrets) |
| Screenshot of running instances | [docs/images/running_instances.png](docs/images/running_instances.png) |
| **2. End-to-end containerized pipeline** | |
| Dockerfiles + build instructions | [data-collector](src/data-collector/Dockerfile), [data-processor](src/data-processor/Dockerfile), [mcp-service](src/mcp-service/Dockerfile), [api-service](src/api-service/Dockerfile), [frontend-app](src/frontend-app/Dockerfile), [data-versioning](src/data-versioning/Dockerfile); build instructions in [Development](#development) |
| `pyproject.toml` (using uv) for each container | [data-collector](src/data-collector/pyproject.toml), [data-processor](src/data-processor/pyproject.toml), [mcp-service](src/mcp-service/pyproject.toml), [api-service](src/api-service/pyproject.toml), [data-versioning](src/data-versioning/pyproject.toml), each with its `uv.lock`; the Next.js frontend uses [package.json](src/frontend-app/package.json) |
| Scripts or `docker-compose.yml` | [docker-compose.yml](docker-compose.yml), [Makefile](Makefile) |
| Documentation explaining the pipeline and exact run instructions | [Quick start](#quick-start), [Data pipeline](#data-pipeline), [data versions](docs/data_versioning.md) |
| Evidence it works end-to-end (logs + a small sample input → output artifact) | [pipeline log](docs/evidence/pipeline_run.log); [one paper from arXiv record to model context](docs/evidence/sample/README.md) |
| **3. Teams using LLMs** | |
| Containerized RAG pipeline with scripts for chunking, vectorization, and DB integration | [chunking.py](src/data-processor/processor/chunking.py), [indexing.py](src/data-processor/processor/indexing.py) (embeddings, Chroma), [database.py](src/data-processor/processor/database.py) (PostgreSQL) |
| Documentation of the pipeline design and usage | [Retrieval](#retrieval), [docs/architecture.md](docs/architecture.md) |
| Logs showing pipeline runs with sample data | [pipeline log](docs/evidence/pipeline_run.log); [all evidence](docs/evidence/README.md) |
| Evidence of one end-to-end retrieval example | [docs/retrieval_example.md](docs/retrieval_example.md) |
| **5. Application mock-up** | |
| Mock-up/wireframe plus a minimal working app skeleton | [MS1 wireframe](docs/images/wireframe_ms1.png); [src/frontend-app](src/frontend-app) ([home](docs/images/frontend_home.png), [run](docs/images/frontend_run.png)) |

## Quick start

Prerequisites: Docker Desktop with Compose v2, and `make`.

```bash
git clone --branch milestone2 https://github.com/WHZ2003/AC215_SurveyScout.git
cd AC215_SurveyScout
cp .env.example .env    # optional: model keys; with none, every step runs offline
make run                # collect, process, then serve the app
```

The first run builds the images, collects 500 papers from arXiv and their references from
Semantic Scholar, downloads an 80 MB embedding model and indexes everything. The data stays in
`data/`, so later runs collect nothing: every stage whose inputs did not change is reused.
Keep `LLM_PROVIDER=auto` unless you add a key.

| Address | What |
|---|---|
| http://localhost:3000 | the app: start a review, search the library, open past runs |
| http://localhost:9000/docs | the API (FastAPI) |
| http://localhost:8080/mcp | the library's MCP endpoint |

Other tasks: `make ps`, `make logs`, `make retrieval-example`, `make down` (keeps the data).

Setup in more detail: [docs/environment.md](docs/environment.md) (laptop or GCP VM) and
[setup.md](setup.md) (Windows PowerShell).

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
| chunk, embed, load | data-processor | `data/processed/`, a Chroma collection | `index-20261020-c0f9df0c` |
| concept graph | data-processor | PostgreSQL concept and link tables, `data/processed/graph.json` | `graph-20261020-aba9d5a0` |

Each version id is a date and a hash of the stage's inputs and output; a stage whose inputs did
not change keeps its output and version. DVC is configured to version the same folders in a GCS
bucket ([docs/data_versioning.md](docs/data_versioning.md)).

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

### Retrieval experiments

The experiment tools run separately from the default retrieval workflow. They provide:

- Eight BM25, MiniLM and Qwen dense/sparse profiles over shared, immutable candidate bundles.
- Conservative citation-to-gold mapping repair, preserving original gold for comparison.
- Three primary controls: original MiniLM Top20; local Cross-Encoder reranking of MiniLM
  Top100; and the same reranker over the complete MiniLM Top100 / cached Qwen dense Top100 union.
- Separate scope-rewrite and original-question-plus-three-subquery ablations, with no keyword
  bonuses or retrieval priors that suppress dense-only candidates before reranking.
- Input/window coverage checks, candidate recall, Recall@20, nDCG@20, per-question changes,
  latency, new-candidate contributions, and anonymized review packets.
- A training selection lock followed by a bounded, group-disjoint validation run. Queries and
  candidate construction do not use gold labels.

The [bounded configuration](src/data-processor/experiments/controlled-rag-v1.json) is used by
`python -m processor.controlled_rag` and `python -m processor.controlled_validation` from the
data-processor environment. These commands require prepared datasets/caches and local MiniLM
and Cross-Encoder weights; they do not download models or call paid APIs. Follow the
[setup, complete commands and experiment report](docs/retrieval_experiments.md#controlled-cross-encoder-and-query-experiments-2026-10-29).
Raw corpora, model weights, credentials and embedding caches remain outside Git; compact
[experiment evidence](docs/evidence/controlled_rag_20261029.json) is checked in.

The five-question training exploration, using frozen corrected citation gold, found:

| Configuration | Recall@20 | nDCG@20 | Candidate recall |
|---|---:|---:|---:|
| Original MiniLM | **10.68%** | 0.3340 | 40.50% |
| MiniLM Top100 + original-question Cross-Encoder | 6.37% | 0.2025 | 40.50% |
| MiniLM/Qwen Top100 union + same Cross-Encoder | 6.37% | 0.2047 | 50.01% |
| MiniLM Top100 + scope-rewritten Cross-Encoder | 9.79% | 0.3344 | 40.50% |
| Subquery-expanded candidates + original-question Cross-Encoder | 6.37% | 0.2047 | 64.10% |

These training pools include the original gold papers and are not full-corpus benchmarks.
On three held-out questions, original MiniLM, original-question reranking and the locked local
rewrite configuration all achieved 5.45% Recall@20. The gold-blind validation pool covered only
7.21% of corrected gold; the Qwen union lacked held-out query caches and was not independently
validated. Human relevance judgments remain pending. These limits do not support replacing
the default baseline. Improving task-aware reranking, especially negation and graph-construction
direction, is the next research task; additional search and generation changes remain deferred.
Track that work in [issue #3: Improve reranking quality and task-scope fidelity](https://github.com/WHZ2003/AC215_SurveyScout/issues/3).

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

## Development

```bash
docker compose build <service>       # build one image, e.g. api-service
docker compose up <service>          # run it, with what it depends on
src/<service>/docker-shell.sh        # the service's dev image with the code mounted
make test-images                     # every test suite in its service's dev image (Docker only)
make check                           # lint, config files, Dockerfiles, then every suite (needs uv)
```

Each Python Dockerfile has three stages: `build` (uv installs the locked environment), `dev`
(adds the tests) and `run`. The 246 tests need no network, keys or running services, with an
85% coverage floor per suite. Keys live in `.env`, which git ignores, and each container receives
only the variables it lists in `docker-compose.yml`
([secrets and the GCP service account](docs/environment.md#secrets)).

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
docker-compose.yml   the full pipeline and app (make run)
setup.md             setup step by step in PowerShell
docs/                design, setup, data versions, memory, evidence
data/                pipeline output, not in git
```
