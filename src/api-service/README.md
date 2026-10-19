# api-service

FastAPI at `http://localhost:9000` (interactive docs at `/docs`), with the review workflow and its
memory inside. It reaches the library only through the mcp-service, like any other agent.

| Endpoint | What it does |
|---|---|
| `GET /health` | liveness, and which providers are in use |
| `GET /api/v1/status` | providers plus the library's size and versions |
| `POST /api/v1/search` | one retrieval (`mode`: hybrid, semantic or keyword): results and the prompt-ready context |
| `GET /api/v1/papers/{arxiv_id}` | one paper's library entry |
| `POST /api/v1/reviews` | start a review in the background; returns a run id |
| `GET /api/v1/reviews`, `GET /api/v1/reviews/{run_id}` | the runs, and one run: subtopics, cards, budget, events, report |
| `POST /api/v1/reviews/{run_id}/resume` | continue a failed, interrupted, oversized or partial run from its checkpoint; a partial run may get a larger `max_llm_calls` or `max_api_attempts` |
| `GET /api/v1/reviews/{run_id}/contexts` | the exact messages of each model call, and what was left out |
| `GET`, `POST /api/v1/projects/{project_id}/memories`, `PATCH .../memories/{id}` | a project's memories: constraints, findings, decisions; revise or revoke one |
| `GET /api/v1/evidence/{evidence_id}` | the stored source a card or a context points to |

## The workflow (`api/harness/`)

| Module | Role | Decided by |
|---|---|---|
| `planner.py` | subtopics and queries; re-planning from the coverage table only | LLM |
| `relevance.py` | probability that a paper supports each subtopic (Jev: one request per paper; LLM: one call per batch of papers); an LLM's accept needs a quote that code finds in the paper; accept, reject, adjudicate | Jev or LLM, then code |
| `carder.py` | the card kept for an accepted paper; reuses the library card | library, else LLM |
| `synthesizer.py` | one section per subtopic from its cards and their abstracts; citation verifier | LLM, then code |
| `context.py` | the role views, and the context builder every model call goes through | code |
| `workflow.py` | the checkpointed state machine: rounds, budgets, stop rule, partial reports, events | code |
| `llm.py` | DeepSeek, Gemini and OpenAI behind one structured-output interface | code |

`api/storage.py` keeps runs, step results, evidence and memories in PostgreSQL (SQLite in tests
and in the local stack); `api/memory.py` defines the memory records and their rules. The design,
the rules and the recorded verifications are in [docs/memory.md](../../docs/memory.md).

Every step has an offline implementation, so the workflow runs end to end without any key.
Providers:

```bash
LLM_PROVIDER=auto|deepseek|gemini|openai|offline   # auto: the first key set, in that order
RELEVANCE_PROVIDER=auto|jev|llm|offline            # auto: jev when TYPESAFE_API_KEY is set
```

DeepSeek uses `DEEPSEEK_API_KEY` and `DEEPSEEK_MODEL` (JSON output validated with Pydantic,
bounded retries, usage accounting). Gemini uses `GEMINI_API_KEY` and `GEMINI_MODEL` with JSON
Schema output. OpenAI uses the Responses API with a Pydantic text format.

Jev is called at `https://api.typesafe.ai/v1/systemone`. One request carries one `noul`
(yes-or-no) question per open subtopic of a paper; each probability is routed by
`accept_threshold` and `reject_threshold`, and only the uncertain middle goes to the LLM.

## Run

```bash
make run                              # everything, from the repository root
src/api-service/docker-shell.sh       # the dev image: uvicorn --reload with the code mounted
uv run pytest                         # hermetic: fake library, fake model, in-memory SQLite
```
