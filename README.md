# SurveyScout

**A containerized literature-review application with scoped project memory and auditable context assembly.**

SurveyScout plans a question into subtopics, retrieves arXiv papers through MCP, screens each
paper against its target topic, creates reusable paper cards, and writes a cited report.
Research state survives API restarts. DeepSeek is the default local LLM provider; Gemini,
OpenAI, Jev relevance, and offline implementations remain available.

AC215 Fall 2026 · Yuhui Liu, Ziheng Qi, Wenhao Zhang

![The run view](docs/images/frontend_run.png)

## Update summary — October 17, 2026

- Four logical memory layers: versioned evidence, durable task checkpoints, scoped project
  memory, and a unified context builder used by the workflow's actual LLM calls.
- DeepSeek JSON responses validated with Pydantic, bounded retries, request/usage accounting,
  explicit provider/model reporting, and no silent cloud-provider fallback.
- Docker-only application runtime with uv-locked Python environments. The local Compose stack
  reuses SQLite research history, paper files, and the embedded Chroma index.
- Oversized synthesis contexts split into checkpointed whole-paper batches without cutting
  evidence or silently increasing the input budget.
- Topic-scoped screening and coverage: one paper can support several topics while retaining
  one card. Historical reports remain preserved and are labeled as legacy coverage.

**Current limits:** sources are abstract-level; citation checks validate IDs, not factual
entailment. The latest same-question rerun fixed the all-papers-in-one-topic distribution,
but exhausted its original 80-call budget and produced a partial extractive report. Topic
classification remains permissive. See the verification and limitations sections below.

## Quick start: preserve existing local data

Prerequisites: Docker Desktop running Linux containers with the Compose plugin. The host does
not need Python, Node, or a virtual environment. Google Cloud is not required for the local
MiniLM/DeepSeek configuration. Keep any existing `.env`; never overwrite configured credentials.

Create `.env` from `.env.example` only if absent, and configure these variables locally:

```dotenv
DEEPSEEK_API_KEY=your-key
DEEPSEEK_MODEL=deepseek-flash
LLM_PROVIDER=deepseek
RELEVANCE_PROVIDER=llm
EMBEDDER=minilm
CARD_PROVIDER=heuristic
```

`deepseek-flash` is the model used in the recorded October 17 real API verification. Provider
settings and the supported request shape are documented in [memory.md](docs/memory.md).
Never commit `.env` or include keys in commands, screenshots, logs, or issues.

From the project root on Windows:

```powershell
./scripts/start-local.ps1
```

Equivalent cross-platform command:

```bash
docker compose -f docker-compose.local.yml up --build --detach --wait
docker compose -f docker-compose.local.yml ps
```

| Address | Purpose |
|---|---|
| http://localhost:3000 | Frontend: reviews, library search, and historical runs |
| http://localhost:9000/docs | API schemas and interactive requests |
| http://localhost:9000/health | API health and selected providers |
| http://localhost:8080/mcp | Streamable HTTP MCP endpoint |

Normal startup launches MCP, API, and frontend containers. Collection, preprocessing,
verification, and tests are separate one-shot services. Startup does not recollect the corpus
or reset the database. A fresh clone needs corpus preparation; see the explicit demonstration
corpus commands in [local_run.md](docs/local_run.md#optional-corpus-rebuild-all-computation-in-containers).

Stop while retaining data and volumes:

```bash
docker compose -f docker-compose.local.yml down
```

Do not use `down -v` or delete `data/` when preserving work. Do not run another MCP process or
preprocessing job against the same embedded Chroma files while the local stack is serving.

## New review versus Search the library

**Search the library** performs one retrieval operation: embed the query with the library's
model and return nearby papers. It does not execute planning, screening, or report generation.

**New review** starts a persisted research task: plan topics and queries, retrieve candidates,
screen topic-paper pairs, create cards, revisit gaps, and produce a report. This uses paid
LLM calls with DeepSeek. Search rounds, logical model calls, actual API attempts, unique cards,
and input tokens have separate limits.

The run page displays saved progress, topic coverage, cards, events, errors, and reports.
Inspect `report.partial` and `report.written_by`: a `done` status can include an extractive
budget-stop report and does not guarantee completed model synthesis.

## Architecture and containers

```mermaid
flowchart LR
    C[Collector container] --> R[Raw snapshots]
    R --> P[Processor container]
    P --> L[(Paper files, SQL metadata, Chroma)]
    M[MCP container] --> L
    A[API container: review workflow] -->|library tools| M
    A --> B[ContextBuilder]
    B --> D[DeepSeek API]
    A --> S[(Evidence, runs, memories, contexts)]
    F[Frontend container] --> A
    X[Codex baseline client] -->|MCP| M
```

| Component | Responsibility |
|---|---|
| `data-collector` | Collect arXiv metadata and Semantic Scholar citation edges into snapshots |
| `data-processor` | Build Markdown entries, cards, SQL metadata/graph tables, and chunk vectors |
| `mcp-service` | Expose semantic search, file/keyword, metadata, and citation-graph tools |
| `api-service` | Plan, retrieve, screen, checkpoint, assemble contexts, synthesize, validate citation IDs |
| `frontend-app` | Start/inspect reviews, search papers, and resume eligible stopped runs |
| `data-versioning` | Optional DVC/GCS tooling |

The workflow retains its existing retrieval path. This update does not add hybrid ranking,
a complete GraphRAG implementation, PDF parsing, or a new multi-agent framework.

All core local computation runs in Linux containers. Python images use their `pyproject.toml`,
`uv.lock`, pinned uv, and `uv sync --locked`; environments live at `/opt/venv`. Next.js uses
`npm ci` and its lockfile inside Docker. MiniLM/ONNX runs on CPU; there is no local GPU training
or inference workload. DeepSeek inference runs at the provider.

| Configuration | Backend | Intended use |
|---|---|---|
| `docker-compose.local.yml` | Existing SQLite, paper files, embedded Chroma | Preserve local research history |
| `docker-compose.yml` / `make run` | PostgreSQL, Chroma server, collection/processing pipeline | Original end-to-end pipeline |

Run only one stack at a time: they share ports and paper paths. Switching does not migrate
SQLite research history to PostgreSQL. Latest runtime verification covers the local SQLite
stack, not a fresh deployment of the alternate PostgreSQL stack.

## Four-layer memory

The layers separate responsibilities and reuse SQLAlchemy and the existing database.

| Layer | Representation | Write/read lifecycle |
|---|---|---|
| L1: evidence | `review_sources`: paper ID, source type, saved text, hash, source-relative ranges | Capture paper/snippet reads; trace cards and contexts to the observed version |
| L2: task state | `review_runs`, `review_artifacts`: state and completed operation results | Checkpoint safe boundaries; inspect history and resume without replaying completed steps |
| L3: project memory | `project_memories`: constraints, findings, decisions, supported procedures | Validate writes; select applicable memories in later runs of the same project |
| L4: working context | Recorded `ContextBundle` artifacts and IDs in run state | Assemble and audit input before each actual model call |

Locally these SQL tables live in mounted `data/library.sqlite`. Corpus Markdown and
`data/chromadb-local` remain separate resources. `MEMORY_DATABASE_URL` overrides `DATABASE_URL`;
tables are initialized additively.

Set the same `project_id` through the API to reuse applicable memory. Omitting it creates an
isolated `run:<run_id>` project; ordinary UI reviews do not share a global pool. Non-constraint
memories additionally require scoped question/source matching. Rejection in one question or
topic does not automatically exclude the paper elsewhere.

Constraint updates supersede older versions and retain history. Changed evidence invalidates
dependent memories. Conflicting findings remain as unresolved alternatives. `active` does not
mean `verified`: model-derived findings remain unverified. Procedure memory requires recorded
supporting events; the workflow does not invent lessons after every run.

## Context, recovery, and coverage rules

`ContextBuilder` deterministically selects role-specific state, memories, and evidence.
Application instructions remain separate from reference data. Audits retain selected IDs,
omitted materials/reasons, state version, and estimates. Planner, relevance, carder, replanner,
synthesizer, and citation-rewrite model calls use the same assembly entry point.

The default application input budget is 24,000 estimated tokens. Conservative UTF-8 byte
accounting plus framing is used, not an exact DeepSeek tokenizer. The provider window, output
allocation, and safety allowance also bound input. Duplicate material is removed and optional
memories may be omitted. Current constraints and required evidence are not silently truncated.
No extra LLM compression call is introduced.

Oversized synthesis sections split into whole-paper batches. Partitions/results persist for
recovery; batch paragraphs are joined without further cross-batch synthesis. If one paper's
required material cannot fit, the run becomes `needs_split`. Resume can accept a larger input
budget; it does not change model-call limits or repair a budget-exhausted `done` run.

Completed checkpoints are reused. Database leases prevent concurrent workers; another resume
returns HTTP 409. After a hard kill, lease expiry can take about 90 seconds. An external request
may finish before its local checkpoint and be charged again on retry; uncertainty is recorded,
not described as exactly-once API execution.

New runs use `coverage_version=2`. Each `(subtopic_id, paper_id)` has its own decision and
candidates deduplicate within each topic. One card holds multiple `subtopic_ids`. Coverage is
the count of distinct accepted papers per topic; its sum may exceed unique paper count.
It is not a research-completeness percentage. Version-1 reports are retained, not rewritten.

## API examples

Create a bounded review through the API docs or HTTP:

```http
POST /api/v1/reviews
Content-Type: application/json

{
  "question": "How is long-context retrieval in large language models evaluated?",
  "project_id": "long-context-study",
  "constraints": {"evidence_policy": "Use abstract-level evidence only."},
  "max_rounds": 1,
  "k_per_query": 3,
  "max_cards": 3,
  "max_llm_calls": 20,
  "max_api_attempts": 24,
  "input_token_budget": 24000
}
```

These limits cap work; they do not guarantee a full report. Poll the returned `run_id`.

```text
GET   /api/v1/reviews
GET   /api/v1/reviews/{run_id}
GET   /api/v1/reviews/{run_id}/contexts
POST  /api/v1/reviews/{run_id}/resume                 body: {}
POST  /api/v1/reviews/{run_id}/resume                 body: {"input_token_budget":48000}
GET   /api/v1/projects/{project_id}/memories
GET   /api/v1/evidence/{evidence_id}
PATCH /api/v1/projects/{project_id}/memories/{id}     body: {"status":"revoked"}
PATCH /api/v1/projects/{project_id}/memories/{id}     body: {"content":"Revised constraint"}
```

Resume retains saved state for eligible failed/interrupted/needs-split tasks. Creating a new
run is a separate operation. Memory schemas, lifecycle, provider retries, and further examples
are in [docs/memory.md](docs/memory.md).

## Verification and observed results

Automated tests run in uv-based containers without paid model calls:

```bash
docker compose -f docker-compose.local.yml run --rm --build api-tests
docker compose -f docker-compose.local.yml run --rm --build repo-checks
docker compose -f docker-compose.local.yml run --rm --build repo-checks ruff check src tests scripts
```

Retrieval/MCP checks against the serving stack:

```bash
docker compose -f docker-compose.local.yml run --rm --build verify-retrieval
```

Explicitly paid, bounded DeepSeek memory smoke test:

```bash
docker compose -f docker-compose.local.yml run --rm --build verify-memory
```

On Windows, `./scripts/verify-containers.ps1 -SkipPaid` checks infrastructure, tests, retrieval,
and restart retention. Omit `-SkipPaid` to include the bounded paid test. These preserve the
corpus; the paid verifier creates new research history.

| Verification | Recorded result | Evidence |
|---|---|---|
| API suite after coverage fixes | 72 passed; 90% coverage | [Test log](docs/evidence/topic_coverage_tests.txt) |
| Repository checks at container verification | 11 passed | [Test log](docs/evidence/container_repository_tests.txt) |
| Local Docker/uv | Serving stack, one-shot images, uv environments checked | [Stack](docs/evidence/container_stack_verification.json), [uv](docs/evidence/container_uv_runtime.json) |
| Real RAG/MCP smoke test | HTTP retrieval and six MCP tools passed on 15-paper corpus | [Results](docs/evidence/container_retrieval_verification.json) |
| Real DeepSeek memory test | Three reviews, nine API attempts; reuse, isolation, resume, restart retention | [Results](docs/evidence/container_memory_verification.json) |
| Synthesis overflow recovery | Two bounded synthesis calls; original six papers retained | [Results](docs/evidence/synthesis_budget_recovery.json) |
| Same-question rerun | 28 consistency checks passed; partial report after 80 calls | [Comparison](docs/evidence/review_coverage_comparison.json) |

Observed memory example: constraint memory `fd8ff153837d49e2b1f3419760b7d428` originated in run
`3305c6f198d5`, entered selected contexts for same-project run `c3f7d9c13056`, and was absent
from different-project run `a03e0d3e5ccd`. These are local verification IDs, not records seeded
into a fresh clone.

The latest same-question comparison used the same configuration, source version, provider,
and six-paper set:

| Measure | Old run `97c3d158b9bd` | New run `a2344245207b` |
|---|---|---|
| Topics with papers | 1 of 5 | 5 of 5 |
| Accepted counts in topic order | 6, 0, 0, 0, 0 | 3, 2, 6, 4, 2 |
| Actual API attempts | 26 | 80 |
| Report | One model-written section | Five extractive sections; `partial=true` |

The planner generated different scopes, so identical topic IDs are not a fixed-plan A/B
comparison. The new run completed 69 of 70 candidate-pair decisions and retained 17 memberships
across six cards. Counts, memberships, and section citation sets agreed; the old task was
unchanged. RULER's inclusion in the RAG topic illustrates remaining permissiveness. These
checks validate bookkeeping, not semantic relevance or factual entailment.

## Known limitations and next work

1. **Classification precision:** tighten direct-topic support and evaluate against labeled
   topic-paper pairs; balanced counts alone are not a quality metric.
2. **Call allocation:** per-topic screening increases model use. Reserve synthesis budget and
   clarify partial completion; the current budget-stop `done` fallback cannot be resumed as
   a completed model-written review.
3. **Evidence:** abstracts/snippets do not establish full-text verification. Citation-ID
   validation is distinct from semantic/factual verification, which is not implemented.
4. **Memory:** exact scope/snapshot matching limits recall; conflict detection is conservative;
   there is no semantic conflict resolution or automatic retention/compaction policy.
5. **Context:** estimates are conservative; split synthesis lacks cross-batch comparison.
   Separating instructions and data is not a formal prompt-injection defense.
6. **Recovery:** uncertain external calls can be billed twice; hard-kill recovery waits for
   lease expiry. Alternate PostgreSQL runtime and cloud deployment need separate validation.
7. **Evaluation:** the latest local corpus has 15 papers. Earlier larger-corpus evidence is
   historical. Gold-set evaluation, CI, semantic claim verification, and cloud deployment
   remain future work.

## Repository and further reading

```text
docker-compose.local.yml       Existing corpus and local research history
docker-compose.yml             Original full pipeline and database services
Dockerfile.checks              uv-based repository checks
src/common/                    Shared records, embeddings, manifests, schema
src/data-collector/             Data acquisition
src/data-processor/             Library/index construction
src/mcp-service/                Library MCP tools
src/api-service/api/harness/    Workflow, providers, contracts, ContextBuilder
src/api-service/api/storage.py  Persistent state, artifacts, leases
src/api-service/api/memory.py   Scoped memory and evidence lifecycle
src/frontend-app/              Next.js interface
src/data-versioning/            DVC tooling
scripts/                       Container launch and verification helpers
tests/                         Repository configuration checks
docs/evidence/                 Dated tests and real-run evidence
```

- [Local operation, data preservation, and troubleshooting](docs/local_run.md)
- [Memory, context, recovery, and DeepSeek](docs/memory.md)
- [Original architecture](docs/architecture.md)
- [Environment and Milestone 2 screenshots](docs/environment.md)
- [Data versions and DVC](docs/data_versioning.md)
- [Retrieval example](docs/retrieval_example.md)
- [Codex/MCP baseline](docs/baseline_codex.md)

Milestone 2 deliverables include service Dockerfiles/uv locks, Compose pipeline commands,
data-version manifests, RAG/MCP evidence, and the frontend/backend app skeleton. The local
stack assumes a prepared corpus; use the documented full pipeline or explicit demo preparation
when demonstrating collection through retrieval from scratch.
