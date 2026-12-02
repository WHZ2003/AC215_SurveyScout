# Application design (Milestone 4)

This document describes SurveyScout as an application: what the user sees, which parts serve
each screen, how data moves from arXiv to a report, the HTTP contract between the frontend and
the API, and where the code lives. The design of the review harness itself, with its decision
boundaries and failure handling, is in [architecture.md](architecture.md); project memory is in
[memory.md](memory.md).

**The user and the job.** A researcher has a question ("How are LLM agents trained and evaluated
on software engineering tasks?") and wants a short, cited map of the literature. SurveyScout
splits the question into subtopics, searches a versioned arXiv library, judges each paper
against each subtopic, searches again where coverage is thin, and writes a report in which
every citation is a paper it accepted. Follow-up questions in the same project reuse what
earlier reviews established.

## 1. User interface and user flow

The interface is a conversation with the library: the user asks a question, watches the
review work, reads the answer, and asks the next question in the same project, which carries
the earlier findings forward. The MS1 wireframe it grew from is
[wireframe_ms1.png](images/wireframe_ms1.png).

```mermaid
flowchart LR
    H[Home] -->|ask a question| R[Review page<br/>live progress]
    R -->|run finishes| RP[Report<br/>export .md and .bib]
    RP -->|next question,<br/>same project| H
    RP --> K[Project knowledge<br/>claims, evidence, history]
    K -->|start another question| H
    H -->|search| S[Search results<br/>and the RAG context]
    H -->|recent reviews| R
```

| Screen | Route | What the user does there | Screenshot |
|---|---|---|---|
| Home | `/` | asks a question (with optional project, rounds, year and category filters), searches the library, sees the library's size and the recent reviews | [home](images/ms4_home.png), [search results](images/ms4_search.png) |
| Review | `/runs/{run_id}` | watches the subtopics, accepted papers and log update every 1.5 s; reads the report; exports Markdown or BibTeX; resumes a stopped run with a larger budget | [in progress](images/ms4_review_running.png), [report](images/ms4_report.png) |
| Project knowledge | `/projects/{project_id}/memory` | reads the claims the project's reviews saved, with their verdicts and quoted evidence; edits, archives or marks a claim unsupported; reads its version history | [project knowledge](images/ms4_project_knowledge.png) |

### Loading, empty and error states

Every screen says what is happening instead of showing a blank panel or raw JSON.

| Situation | What the user sees |
|---|---|
| a search is running | the button reads "Searching..." and is disabled; a status line announces the search |
| a search finds nothing | "No papers matched. Try other words or another retrieval mode." |
| the question is too short to start | the start button is disabled, with the hint "Enter a research question of at least 10 characters" |
| a review is loading | "Loading the review..." |
| a review id does not exist | "Review not found" with a link back to the reviews ([screenshot](images/ms4_not_found.png)) |
| the API answers with an error | the sentence from FastAPI's `detail` field, not the JSON body |
| a project has no saved knowledge, or the filter matches nothing | "No saved knowledge in this project yet." or "No saved claims match ..." |
| a run stops on a budget (`partial`, `needs_split`) | the reason in words and a resume form with a larger budget |

Accessibility: every input has a label, status messages use `role="status"`, errors use
`role="alert"`, and ESLint runs the Next.js core web vitals rules in CI with no warnings
allowed.

## 2. Solution architecture

The solution has two agent systems around one library. The first builds the library once;
the second answers questions against it. Code owns every loop, budget and check; models only
make the judgements that need language.

```mermaid
flowchart LR
    U((Researcher)) --> UI[Web app<br/>ask, watch, read, correct]
    UI --> H[Review harness<br/>plan, search, screen,<br/>re-plan, write, verify]
    H -->|library tools| L[Paper library<br/>papers, cards, chunks,<br/>citations, concepts]
    H -->|plan, judge, write| LLM[LLM provider<br/>DeepSeek, Gemini, OpenAI<br/>or the offline rules]
    H <--> PM[(Project memory<br/>runs, evidence, claims)]
    B[Library builder<br/>collect, card, chunk,<br/>embed, link] --> L
    AX[arXiv and<br/>Semantic Scholar] --> B
```

| Part | Responsibility | Why it is separate |
|---|---|---|
| Library builder (agent system 1) | turns arXiv records into one file and one card per paper, chunk vectors, citation and concept tables | paid once per paper, reused by every review |
| Paper library (MCP) | answers `search_papers`, `grep_papers`, `filter_papers`, `get_neighbors`, `read_paper` and `library_stats` | one tool interface for the harness, the Codex baseline and inspectors |
| Review harness (agent system 2) | runs the review as checkpointed steps within call, token and round budgets | predictable cost; a stopped run resumes without paying again |
| Project memory | keeps runs, the exact evidence each claim used, and the claims with their versions | follow-up questions build on earlier ones; every claim stays auditable |
| Web app | the only user interface | no model or database access in the browser |

## 3. Technical architecture

```mermaid
flowchart TB
    subgraph browser [Browser]
        UI[Next.js 14 pages, React 18]
    end
    subgraph compose [docker compose: one container per service]
        FE[frontend-app :3000<br/>Next.js standalone server]
        API[api-service :9000<br/>FastAPI, uvicorn, Pydantic v2]
        MCP[mcp-service :8080<br/>FastMCP over streamable HTTP]
        PG[(postgres :5432<br/>PostgreSQL 16)]
        CH[(chromadb :8001<br/>Chroma 1.5)]
        DC[data-collector<br/>runs to completion]
        DP[data-processor<br/>runs to completion]
    end
    UI -->|HTTPS, JSON| FE
    UI -->|JSON over HTTP<br/>NEXT_PUBLIC_API_URL| API
    FE -.->|/api/* rewrite<br/>API_INTERNAL_URL| API
    API -->|MCP| MCP
    API -->|SQLAlchemy, psycopg 3| PG
    API -->|HTTPS| EXT[DeepSeek, Gemini<br/>or OpenAI API]
    MCP --> PG
    MCP --> CH
    DC -->|data/raw| DP
    DP --> PG
    DP --> CH
    DP -.->|HTTPS, optional:<br/>CARD_PROVIDER=service| CARD[card-service on Cloud Run<br/>the Gemini model tuned in MS3]
```

| Layer | Technology | Notes |
|---|---|---|
| Frontend | Next.js 14.2 app router, React 18, plain CSS | `output: "standalone"`; client components poll the API |
| API | FastAPI, Pydantic v2, uvicorn | request and response models are the contract; OpenAPI at `/docs` |
| Review harness | Python 3.12 asyncio, one background task per run | leases and checkpoints in PostgreSQL; resumable |
| Library tools | FastMCP (Model Context Protocol) over streamable HTTP | the same tools serve the harness and the Codex baseline |
| Retrieval | all-MiniLM-L6-v2 embeddings in Chroma, BM25 over titles and abstracts (`src/common`), reciprocal rank fusion, citation and concept graph | hybrid by default |
| Storage | PostgreSQL 16 (papers, graph, runs, artifacts, memory), Chroma (vectors), files in `data/` | data versions tracked with DVC on GCS |
| Packaging | one Dockerfile and one `pyproject.toml` + `uv.lock` per service; npm `package-lock.json` | multi-stage builds, non-root user 1000 |
| CI | GitHub Actions | lint, frontend unit tests and build, 9 Python unit suites, integration on PostgreSQL, system tests in a browser ([README](../README.md#continuous-integration)) |

**Two deployments, one set of images.** Locally, `docker compose` runs every service and the
browser calls the API at `http://localhost:9000`. On Cloud Run
([CLOUD_RUN.md](../src/deployment/CLOUD_RUN.md)) the `surveyscout` service runs the frontend
and the API as two containers in one instance; the browser calls `/api/v1/...` on the same
HTTPS origin and Next.js forwards it to the API on `127.0.0.1:9000`. The API reaches the
library's MCP server and PostgreSQL on a GCP VM over private VPC networking. Keys come from
`.env` locally and from Secret Manager on Cloud Run; neither image contains one.

## 4. Data flow

```mermaid
flowchart LR
    subgraph build [Build the library: make run]
        AX[arXiv API] --> C[data-collector]
        S2[Semantic Scholar] --> C
        C --> RAW[(data/raw/arxiv/VERSION<br/>data/raw/s2/VERSION)]
        RAW --> P[data-processor]
        P -.->|title, abstract| CW[card writer:<br/>heuristic by default, or the<br/>card API of the tuned model]
        CW -.->|five-field card| P
        P --> LIB[(data/library/papers/ID.md<br/>metadata, abstract, card)]
        P --> PGT[(PostgreSQL<br/>papers, authors, citations,<br/>concepts, communities)]
        P --> VEC[(Chroma<br/>chunk vectors)]
    end
    subgraph serve [Answer a question]
        Q[question, filters,<br/>project id] --> API[api-service<br/>review harness]
        API -->|queries| MCP[mcp-service]
        MCP --> LIB & PGT & VEC
        MCP -->|ranked papers,<br/>snippets| API
        API -->|one context per call,<br/>within a token budget| LLM[LLM]
        LLM -->|subtopics, verdicts,<br/>quotes, sections| API
        API --> RUN[(PostgreSQL<br/>run state, contexts, artifacts,<br/>evidence, claims)]
        RUN -->|project memory for<br/>the next question| API
        API -->|run state and report| UI[browser]
    end
```

What each store holds and who writes it:

| Store | Written by | Read by | Contents |
|---|---|---|---|
| `data/raw/` | data-collector | data-processor | versioned arXiv records and citation edges, one folder per version |
| `data/library/`, `data/processed/` | data-processor | mcp-service | one Markdown file per paper, chunks, the concept graph, `index.json` with the versions |
| PostgreSQL, library tables | data-processor | mcp-service | papers, authors, categories, citations, cards, concepts |
| Chroma | data-processor | mcp-service | chunk embeddings, one collection per chunking method and embedder |
| PostgreSQL, run tables | api-service | api-service | run state with its leases, every model context, the evidence each decision quoted, project claims and their versions |

**Where the Milestone 3 model enters.** Every paper gets a five-field card when it enters the
library, and the review reads these cards. The card writer is a setting of the data-processor
(`CARD_PROVIDER`): the default is a heuristic that needs no key, and `service` asks the
[card API](../src/card-service/README.md) for each card, which is the Gemini model tuned and
deployed in Milestone 3. A card records the model version that wrote it, and a review that
reuses it records its source as `library:<model version>`.

## 5. Sequence: one review

```mermaid
sequenceDiagram
    actor U as Researcher
    participant FE as Next.js page
    participant API as FastAPI
    participant H as Review harness (background task)
    participant M as mcp-service
    participant L as LLM
    participant DB as PostgreSQL

    U->>FE: question, project, filters
    FE->>API: POST /api/v1/reviews
    API->>DB: save run (queued), take a lease
    API-->>FE: 202 {run_id, status: running}
    FE->>FE: go to /runs/{run_id}
    API->>H: start the run
    H->>DB: load project memory
    H->>L: plan: subtopics and queries
    loop each round, while budget and novelty allow
        H->>M: search_papers(query, filters)
        M-->>H: new papers with snippets
        H->>L: screen a batch of whole papers against the subtopics
        L-->>H: verdicts with quotes
        H->>H: check every quote against the paper
        H->>DB: checkpoint cards, evidence, coverage
        H->>L: re-plan from the coverage table
    end
    H->>L: write each section from its cards
    H->>H: drop any citation that is not an accepted paper
    H->>DB: save the report and claims, status done
    loop every 1.5 s until done, partial, failed or needs_split
        FE->>API: GET /api/v1/reviews/{run_id}
        API->>DB: read run state
        API-->>FE: subtopics, cards, events, report
    end
    FE-->>U: report with linked citations
```

A run that stops early (`partial` on a call budget, `needs_split` on an input that cannot be
split further, `interrupted` by a restart) keeps its checkpoints; `POST
/api/v1/reviews/{run_id}/resume` continues from them.

## 6. API contract

All routes are JSON over HTTP, served by `src/api-service`. The request and response models are
Pydantic classes, and the full schema is generated at `http://localhost:9000/docs`. Errors
answer `{"detail": "..."}`: 404 for an unknown id, 409 for a conflict, 422 for an invalid
request, 503 when the library is unreachable.

| Method | Path | Request | Response | Errors |
|---|---|---|---|---|
| GET | `/health` | | `status`, `providers`, `llm_provider`, `memory_schema` | |
| GET | `/api/v1/status` | | `providers`; `library`: versions, papers, chunks, citations, concepts | 503 |
| POST | `/api/v1/search` | `query` (2 to 500 chars), `k` (1 to 50, default 8), `mode` (`hybrid`, `semantic`, `keyword`, `graph`), `year_min`, `year_max`, `categories`, `expand_citations` | `query`, `results` (id, title, year, score, snippet, found_by), `context` (the RAG prompt block) | 422, 503 |
| GET | `/api/v1/papers/{arxiv_id}` | | `arxiv_id`, `markdown` (the paper's library entry) | 404 |
| POST | `/api/v1/reviews` | `question` (10 to 1000 chars); optional `project_id`, `max_rounds` (1 to 8), `year_max`, `categories`, `retrieval`, `memory_mode` (`improved`, `off`, `legacy`), `distillation_enabled`, budgets | 202, `run_id`, `status` | 422 |
| GET | `/api/v1/reviews` | | one line per run: `run_id`, `status`, `question`, `papers`, `project_id`, `phase`, `error` | |
| GET | `/api/v1/reviews/{run_id}` | | the run state: `status` (`queued`, `running`, `interrupted`, `needs_split`, `partial`, `done`, `failed`), `phase`, `subtopics`, `cards`, `budget`, `events`, `report` | 404 |
| POST | `/api/v1/reviews/{run_id}/resume` | optional `input_token_budget`, `max_llm_calls`, `max_api_attempts` | 202, `run_id`, `status` | 404, 409 |
| GET | `/api/v1/reviews/{run_id}/contexts` | | every model input of the run, with the memories it left out and why | 404 |
| GET | `/api/v1/skills` | | the runtime skills and their fingerprints | |
| GET | `/api/v1/projects/{project_id}/memories` | | every claim in the project, all versions | |
| POST | `/api/v1/projects/{project_id}/memories` | a memory record | 201, the stored memory | 422 |
| PATCH | `/api/v1/projects/{project_id}/memories/{memory_id}` | `content` or `status`, and `expected_revision` | the new version | 404, 409, 422 |
| GET | `/api/v1/projects/{project_id}/memories/{memory_id}/history` | | the claim's versions | |
| GET | `/api/v1/projects/{project_id}/memory-audit` | | `revision`, `events`, maintenance `jobs` | |
| POST | `/api/v1/projects/{project_id}/maintenance/{run_id}` | | the maintenance result | 404, 422 |
| GET | `/api/v1/evidence/{evidence_id}` | | the exact source version a claim used | 404 |

The frontend calls these through one client, [api.js](../src/frontend-app/src/lib/api.js),
which turns an error response into an `Error` whose message is the `detail` sentence and whose
`status` is the HTTP code.

## 7. Code organization

```text
src/
  frontend-app/                 Next.js app
    src/app/page.jsx            home: new review, search, library, recent reviews
    src/app/runs/[id]/          the review page: progress, report, exports, resume
    src/app/projects/[id]/memory/  project knowledge
    src/lib/api.js              the one HTTP client
    src/__tests__/              unit tests of the client and the pages (Vitest)
  api-service/                  FastAPI
    api/service.py              the app factory: settings, providers, storage, routers
    api/routers/                one module per resource: health, search, papers, reviews, memory
    api/harness/                the review: workflow (the loop), planner, relevance, scope,
                                carder, synthesizer, context (what each call sees), llm (providers)
    api/runs.py, storage.py     run lifecycle with leases; PostgreSQL or SQLite persistence
    api/memory*.py              project memory: store, retrieval, compaction, maintenance
    tests/                      unit tests, and the PostgreSQL integration tests
  mcp-service/                  the library's tools over MCP
  data-collector/               arXiv and Semantic Scholar to versioned raw snapshots
  data-processor/               library files, cards, chunks, embeddings, concept graph
  common/                       shared records, manifests, tables and embedding models
  model-training/, ml-workflow/, model-deploy/, card-service/   MS3 training, pipeline and serving
  deployment/                   GCP VM and Cloud Run scripts
tests/                          repository checks (compose, Dockerfiles, locks)
tests/system/                   browser tests of the running stack (Playwright)
.github/workflows/ci.yml        continuous integration
```

Each Python service is its own uv project with its own lockfile, Dockerfile and test suite, so a
change to one service builds and tests that service alone. The services share data contracts
only through `src/common`.

## 8. Testing

How the tests are organized, what each level covers and how to run them by hand is in the
README: [Testing](../README.md#testing) and [Continuous integration](../README.md#continuous-integration).
