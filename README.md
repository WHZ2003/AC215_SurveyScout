<div align="center">

<img src="docs/images/surveyscout_logo.svg" alt="SurveyScout" width="520">

**A coverage-tracked literature-review harness over a versioned arXiv library**

[Live application](https://surveyscout-6diii3o43q-uc.a.run.app) | [Quick start](#quick-start) | [MS2 deliverables](#milestone-2-deliverables) | [MS3 training and pipeline](#milestone-3-model-training-and-pipeline) | [Architecture](docs/architecture.md) | [Evidence](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/README.md)

</div>

Ask a research question. SurveyScout splits it into subtopics, searches a library of arXiv papers
through MCP tools, judges every paper against every subtopic, searches again where coverage is
thin, and writes a report in which every citation is checked against the papers it accepted.

AC215 Fall 2026 · Yuhui Liu, Ziheng Qi, Wenhao Zhang

Optional [retrieval and reranking experiments](#retrieval-experiments) compare Qwen dense+sparse,
local Cross-Encoder reranking, and query variants. **BM25 + MiniLM remains the default.**
The bounded reranking experiments run locally without paid API calls.

## Changes since Milestone 2

`milestone3` is the submitted branch and holds the work of all three members. Milestone 2 is
the commit `d7ed2d4` on the `milestone2` branch.

| Area | What is new | Where it is |
|---|---|---|
| Model training | the paper-card writer is fine-tuned on Vertex AI, tracked in W&B | [model-training](src/model-training/README.md) |
| ML pipeline | preprocessing, training and evaluation as one Vertex AI pipeline | [ml-workflow](src/ml-workflow/README.md) |
| Serverless deployment | three Cloud Run services: the application, the relevance API and the card API | [application](src/deployment/CLOUD_RUN.md), [model-deploy](src/model-deploy/README.md), [card-service](src/card-service/README.md) |
| Review workflow | scoped planning, and project memory with three modes per review: improved (default), off, and the Milestone 2 behaviour for comparison | [planning](docs/planner-scope-skills.md), [memory](docs/memory.md) |
| Retrieval | offline experiments with Qwen embeddings, reranking and query variants; the default is unchanged | [retrieval experiments](#retrieval-experiments) |
| Tests | new suites for model-training, ml-workflow, model-deploy and card-service | [Development](#development) |

The two sections below give the details. The scripts that compare the three memory modes are in
`scripts/` (`merge_memory_benchmark.py`, `summarize_merge_memory.py`); their result files are not
part of this repository, so this README reports no numbers from them. The `.gitignore` excludes
runtime secrets, local SDKs, database files and migration backups.

## Milestone 3 deployment additions

The [public application](https://surveyscout-6diii3o43q-uc.a.run.app) runs its frontend and
actual DeepSeek RAG API together on [Cloud Run](src/deployment/CLOUD_RUN.md). One HTTPS URL
supports retrieval, review generation, history and project memory. The existing
[GCP VM](src/deployment/README.md) retains the persistent data and MCP service, reached over
private VPC networking. The cloud library now matches the local 1,000-paper, 2,287-chunk
library, with the previous review history and memory preserved.

The [Cloud Run relevance API](src/model-deploy/README.md) adds containerized inference,
versioned artifacts, request logging and a deployment script. The API backend can
select it with `RELEVANCE_PROVIDER=trained` and `RELEVANCE_MODEL_URL`; Compose forwards both.
Cloud Run is deployed in `jovial-root-508703-n0/us-central1`; access instructions and the current
authentication policy are in the service README
([screenshot of the service answering `curl`](docs/images/ms3_cloud_run_curl.png)). The model behind that API is a manually
specified baseline; the model tuned in the next section is served by a second Cloud Run
service, the [card-service](src/card-service/README.md).

## Milestone 3: model training and pipeline

Run on 2026-11-12 in the Google Cloud project `surveyscout-ac215` (a different project from the
deployment above). This section covers the training and pipeline objectives of MS3, and the
deployment of the model they produce.

| MS3 objective | Status | Where it is |
|---|---|---|
| Experiment tracking with W&B | done: two logged runs with configuration, loss curves and test scores | [model-training: experiment tracking](src/model-training/README.md#experiment-tracking), [results](src/model-training/README.md#results); [screenshot of a W&B run](docs/images/ms3_wandb_run.png) |
| Serverless training on Vertex AI | done: a managed supervised tuning job of `gemini-3.5-flash-lite`, started with one command | [model-training](src/model-training/README.md#how-the-training-job-works) |
| Automated ML pipeline on Vertex AI Pipelines | done: preprocessing (`label`, `build`), training (`tune`) and evaluation (`evaluate`) in one run | [ml-workflow](src/ml-workflow/README.md), [recorded run](src/ml-workflow/README.md#a-recorded-run); [screenshot of the run](docs/images/ms3_vertex_pipeline.png) |
| Logs of the training workflow in Cloud Logging | done for the pipeline steps; the commands were checked against the recorded run | [ml-workflow: logs](src/ml-workflow/README.md#logs) |
| Deployment of the trained model on Cloud Run | done: a FastAPI service that calls the tuned model's endpoint, public for grading (no login needed); checked with `curl` on the deployed service | [card-service](src/card-service/README.md), [logs](src/card-service/README.md#logs); [screenshot of the service answering `curl`](docs/images/ms3_card_service_curl.png) |

What was trained: a small Gemini model that writes the five-sentence paper cards, by
distillation from a larger teacher model. What came out: the tuned models match the base model
on the test papers and do not beat it, so the tuned endpoints stay experiments and the
data-processor's card writer is unchanged
([numbers and reading](src/model-training/README.md#results)).

The tuned model is deployed behind its own Cloud Run API, the
[card-service](src/card-service/README.md): `POST /card` takes a title and an abstract and returns
the card written by the model that the pipeline run tuned. The service is public for the grading
period, so the teaching staff can call it with `curl` and no Google account
([commands](src/card-service/README.md#the-deployed-service)); it was private before, and public
access will be removed afterwards. It runs as a service account whose only role is Vertex AI User, and
writes one structured log line per request to Cloud Logging. This closes the loop of this
section: data, training job, evaluation, deployed API. The review application above does not
call this service yet: it uses DeepSeek, and connecting the two is planned, not done.

Changes since MS2 in this part: `src/model-training` and `src/ml-workflow` are services with
their own lockfile and Dockerfile instead of placeholders; `src/card-service` is new; the card
prompt moved to
`src/common/surveyscout_common/cards.py` so the data-processor and the tuning examples use the
same text; the documents no longer say "no fine-tuning": the review workflow still uses API
models only, and one model, the card writer, is tuned.

## Milestone 2 deliverables

Verified on 2026-10-20 from a fresh clone with no API keys: `make run` reached a healthy stack in
about three minutes ([log](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/pipeline_run.log)), and the 246 tests pass.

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
| Evidence it works end-to-end (logs + a small sample input → output artifact) | [pipeline log](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/pipeline_run.log); [one paper from arXiv record to model context](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/sample/README.md) |
| **3. Teams using LLMs** | |
| Containerized RAG pipeline with scripts for chunking, vectorization, and DB integration | [chunking.py](src/data-processor/processor/chunking.py), [indexing.py](src/data-processor/processor/indexing.py) (embeddings, Chroma), [database.py](src/data-processor/processor/database.py) (PostgreSQL) |
| Documentation of the pipeline design and usage | [Retrieval](#retrieval), [docs/architecture.md](docs/architecture.md) |
| Logs showing pipeline runs with sample data | [pipeline log](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/pipeline_run.log); [all evidence](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/README.md) |
| Evidence of one end-to-end retrieval example | [docs/retrieval_example.md](docs/retrieval_example.md) |
| **5. Application mock-up** | |
| Mock-up/wireframe plus a minimal working app skeleton | [MS1 wireframe](docs/images/wireframe_ms1.png); [src/frontend-app](src/frontend-app) ([home](docs/images/frontend_home.png), [run](docs/images/frontend_run.png)) |

## Quick start

Prerequisites: Docker Desktop with Compose v2, and `make`.

```bash
git clone --branch milestone3 https://github.com/WHZ2003/AC215_SurveyScout.git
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

| Stage | Container | Writes | Version in the [fresh-clone run](https://github.com/WHZ2003/AC215_SurveyScout/blob/d7ed2d458956e0b0e10ee545dde2c113b047c43f/docs/evidence/pipeline_run.log) |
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
[setup, complete commands and experiment report](docs/retrieval_experiments.md#controlled-cross-encoder-and-query-experiments).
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
(adds the tests) and `run`. The tests need no network, keys or running services, with an 85%
coverage floor per suite. On 2026-11-12, from a clean checkout, the nine service suites passed
476 tests (4 skipped) and the repository checks in `tests/` passed 11. Keys live in `.env`,
which git ignores, and each container receives only the variables it lists in `docker-compose.yml`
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
  model-training/    fine-tunes the card writer on Vertex AI, tracked in W&B
  ml-workflow/       the training steps as a Vertex AI pipeline
  model-deploy/      Cloud Run relevance API, deployment and verification scripts
  card-service/      Cloud Run card API: serves the tuned card writer
  deployment/        scripts for the GCP VM deployment
docker-compose.yml   the full pipeline and app (make run)
setup.md             setup step by step in PowerShell
docs/                design, setup, data versions, memory, evidence
data/                pipeline output, not in git
```
