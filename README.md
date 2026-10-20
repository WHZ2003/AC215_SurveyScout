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
cp .env.example .env    # optional: OPENAI_API_KEY or DEEPSEEK_API_KEY, TYPESAFE_API_KEY; without
                        # keys it runs offline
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
    A --> J[Jev] & O[OpenAI or DeepSeek]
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
verified citations. Tests: 161 across six suites, with coverage from 90% to 98%. Not done yet:
the evaluation runner and gold sets, LLM cards for the whole corpus, the NLI contradiction check,
CI, cloud deployment (MS3 to MS5).

## Changes since the first MS2 commit

The first MS2 commit (`7575dd1`) retrieved by vector search alone and ran its LLM steps on
OpenAI only. This update adds a **graph index** next to the vector index and makes it the default
retrieval path, and lets **DeepSeek** run the review's LLM steps. Run `git diff 7575dd1` for
every line.

| Area | What changed | Where |
|---|---|---|
| Graph index | A new `graph` step at the end of the pipeline. It extracts concepts from every chunk (a heuristic by default, or OpenAI with `GRAPH_EXTRACTOR=openai`), links papers that share specific concepts (weighted by idf) or cite each other, and groups them into topic communities (Louvain). It writes five new PostgreSQL tables, `processed/concepts-*.jsonl` and `processed/graph.json` | `src/data-processor/processor/graph.py`, `src/common/surveyscout_common/library_schema.py` |
| Concept extractor | One shared extractor, so papers and queries are read the same way, as with the embedding model | `src/common/surveyscout_common/concepts.py` |
| MCP tools | New `graph_search`: vector hits and concept hits fused by reciprocal rank fusion, then one step along the graph, with the same filters on every signal. New `list_communities`; `get_neighbors` adds `related`; `filter_papers` adds `community`; `library_stats` reports the graph | `src/mcp-service/mcp_server/` |
| Review harness | Retrieves with `graph_search` by default; `retrieval: "vector"` keeps vector search alone as an ablation. Each card records which signals found it | `src/api-service/api/harness/` |
| API and app | `POST /api/v1/search` takes `mode` (`graph` or `vector`). The app shows which signals found each paper, its concepts, and the size of the graph | `src/api-service/api/routers/search.py`, `src/frontend-app/src/app/` |
| Retrieval evidence | Regenerated against the stack `make run` starts. It now explains the flow and why each paper was found, compares the same query on vectors alone, and calls the context block "retrieved context", since the search does not call an LLM | `docs/retrieval_example.md`, `scripts/retrieval_example.py` |
| DeepSeek | The review's LLM steps can run on DeepSeek: `LLM_PROVIDER=deepseek`, or just `DEEPSEEK_API_KEY` without an OpenAI key. It calls the OpenAI-compatible Chat Completions API in JSON mode; since that mode does not enforce a schema, the prompt carries the schema and an example, the answer is validated with Pydantic, and an invalid or empty answer is asked for once more | `src/api-service/api/harness/llm.py`, `src/api-service/api/settings.py` |
| Settings | `GRAPH_EXTRACTOR`, `GRAPH_MAX_DF_RATIO`, `GRAPH_NEIGHBORS`, `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL`, `DEEPSEEK_BASE_URL`, all optional | `docker-compose.yml`, `.env.example` |
| Tests and docs | Tests go from 122 to 161; the architecture and every affected README describe the graph index | `docs/architecture.md`, `src/*/README.md`, `data/README.md` |

What did not change: data collection, chunking, the Chroma vector index (still loaded, and still
the first signal of `graph_search`), the containers (no new service; the graph lives in the
existing PostgreSQL), and the one-command run.

The regenerated retrieval example ran on a library with no citation edges: Semantic Scholar
rate-limited the collector (HTTP 429, no `S2_API_KEY`), so its graph links come from shared
concepts only. The 15,824 edges above are from the first MS2 run.

### How the graph index works

The graph index has two halves. The data-processor builds it once, from the same chunks the
vector index embeds. The mcp-service then searches it together with Chroma on every query.

```mermaid
flowchart LR
    subgraph build ["Build: data-processor, step graph"]
        CH[chunks] --> EX[concepts<br/>per chunk] --> W[idf weights] --> LK[paper links:<br/>shared concepts,<br/>citations] --> CM[communities<br/>Louvain]
    end
    subgraph query ["Query: mcp-service, graph_search"]
        Q[query] --> V[vector hits<br/>Chroma]
        Q --> C[concept hits<br/>PostgreSQL]
        V & C --> F1[RRF] --> G[graph step<br/>from the 5 best]
        V & C & G --> F2[RRF] --> R[ranked papers]
    end
    LK -.-> G
    EX -.-> C
```

**Building it** (`src/data-processor/processor/graph.py`):

1. **Concepts.** The extractor reads every chunk and keeps phrases of two to four words that
   sit between stopwords and punctuation. Words are put in lower case and singular, and hyphens
   are read as spaces, so "Long-context LLMs" gives `long context` and `llm`. A single word counts
   only when it is written as a name or an acronym (RAG, LoRA, BERT). A phrase that starts or ends
   with a filler word ("novel", "large") or is made only of broad words ("learning model") is
   dropped. With `GRAPH_EXTRACTOR=openai`, a model lists each chunk's concepts instead, normalized
   the same way. The extractor is shared code (`surveyscout_common/concepts.py`), so queries are
   read exactly as papers were.
2. **Weights.** Each concept gets an idf, `log(papers / papers that mention it)`. A concept in more
   than 10% of the papers (`GRAPH_MAX_DF_RATIO`) is too common to link anything.
3. **Links.** Two papers are linked when they share at least two concepts or one multi-word
   concept; one shared word is often chance. A link weighs the sum of the shared concepts' idf, and
   it is kept when it is among the 10 strongest (`GRAPH_NEIGHBORS`) of either paper. Citations
   inside the library are links too.
4. **Communities.** Louvain modularity groups the linked papers into topics, each named by the
   concepts its members share and other papers rarely have.
5. **Storage.** Five PostgreSQL tables (`concepts`, `paper_concepts`, `paper_edges`,
   `communities`, `paper_communities`). The extraction is cached in
   `processed/concepts-*.jsonl` and redone only when the chunks or the extractor change; the
   version is recorded in `processed/graph.json`.

On the MS2 corpus (500 papers, 1,138 chunks) this gives 27,157 concepts, 3,254 links and 14
communities, among them retrieval-augmented generation, federated learning, time series, graph
neural networks, diffusion and vision-language models, and low-resource languages.

**Querying it** (`graph_search` in `src/mcp-service/mcp_server/library.py`):

1. **vector:** the nearest chunks in Chroma, exactly as `search_papers` finds them.
2. **concept:** the query's concepts are looked up in `paper_concepts`, and papers are ranked by
   the summed idf of the concepts they hold, under the same two-concept rule.
3. **Fuse:** reciprocal rank fusion adds `1 / (60 + rank)` from each ranking. It uses ranks
   only, so a cosine similarity and a sum of idf never need one scale.
4. **graph:** the five best fused papers are seeds. The papers linked to them in `paper_edges`
   are ranked by link weight, with an earlier seed's links counting more.
5. **Fuse again** over all three rankings. Every result keeps its best chunk and its similarity,
   and says which `signals` found it, which query `concepts` it holds, and which hits it is
   `related_to`.

Year and category filters apply to all three signals. With an empty graph, `graph_search`
returns the vector ranking. Take the query "How is long-context retrieval in large language models
evaluated?": four of the graph index's top five are long-context papers that the vector top five
misses (see [docs/retrieval_example.md](docs/retrieval_example.md)).

**Why it is built this way:**

| Choice | Reason |
|---|---|
| A concept graph rather than a citation graph | Only 11 of the 15,824 citation edges have both ends in the library, too few to search by |
| A heuristic extractor by default, not full GraphRAG (LLM entities and community summaries) | It runs offline at no cost; the `openai` extractor is one setting away |
| Reciprocal rank fusion | No weights to tune between scores on different scales |
| Louvain rather than label propagation | Label propagation put all 500 papers into one community |
| Single words only when written as names | Plain single words ("designed", "sample") were most of the noise on real abstracts |
| The graph in the existing PostgreSQL | No new container; the graph is rebuilt from files, like Chroma |

### Running the review on DeepSeek

The review's LLM steps can run on DeepSeek instead of OpenAI: the planner, the re-planner, the
adjudicator, the cards of papers without a library card, the report sections, and the LLM
relevance baseline. Jev still judges relevance when its key is set.

**Turn it on** in `.env`, then run `make run` (or `docker compose up -d --build api-service`):

```bash
DEEPSEEK_API_KEY=sk-...     # your DeepSeek key
TYPESAFE_API_KEY=...        # optional: Jev judges relevance; without it, DeepSeek does
# LLM_PROVIDER=deepseek     # needed only when OPENAI_API_KEY is set too
# DEEPSEEK_MODEL=deepseek-chat              # the default
# DEEPSEEK_BASE_URL=https://api.deepseek.com  # the default
```

`curl http://localhost:9000/health` shows which providers the service picked:

| Keys in `.env` | LLM steps | Relevance |
|---|---|---|
| none | `offline`: the fallbacks | `offline`: the retrieval similarity |
| `DEEPSEEK_API_KEY` | `deepseek-chat` | `llm:deepseek-chat` |
| `DEEPSEEK_API_KEY`, `TYPESAFE_API_KEY` | `deepseek-chat` | `jev:jev-latest` |
| `OPENAI_API_KEY`, with or without the others | OpenAI, unless `LLM_PROVIDER=deepseek` | Jev when its key is set, else the LLM |

**How it works** (`DeepSeekLLM` in `src/api-service/api/harness/llm.py`). DeepSeek speaks the
OpenAI Chat Completions API, so the `openai` SDK reaches it through `base_url` and no new package
is needed. It has no Responses API, though, and its JSON mode only promises valid JSON, not a
given schema. Every harness step asks for a Pydantic schema, so the adapter:

1. turns on `response_format: json_object` and puts the step's JSON schema, with an example built
   from it, in the system message (DeepSeek's JSON mode asks for both);
2. validates the answer with Pydantic, accepting JSON wrapped in a Markdown code fence;
3. after an empty or invalid answer, sends back the validation error and asks once more. A second
   failure fails the step, and the run records the error.

The citation verifier, the budget and the stop rule do not change: they are code, whichever model
writes.

**Limits:**

- A retry is a paid call that the run's budget (`max_llm_calls`) does not count; it is logged as a
  warning.
- It is written for `deepseek-chat`. `DEEPSEEK_MODEL` can name another model, but whether
  `deepseek-reasoner` supports JSON mode is unverified.
- It covers the review only. Paper cards and graph concepts in the data-processor still use the
  heuristic or OpenAI.
- It is tested with a fake DeepSeek client, and a whole review runs through it
  (`src/api-service/tests/test_deepseek.py`). It has not yet run against the live API.

**Proving the pipeline works with Jev and DeepSeek.** With both keys set, start a review in the app
or with `POST /api/v1/reviews`. When it is done, save `GET /api/v1/reviews/<run_id>` as
`docs/evidence/review_run_jev_deepseek.json`, next to `review_run_offline.json`. A working run
shows `"llm": "deepseek-chat"` and `"relevance": "jev:jev-latest"` under `providers`, with
`llm_calls` and `relevance_calls` above zero, `"written_by": "model"` on the report, and
`"status": "done"`.

