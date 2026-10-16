# api-service

FastAPI at `http://localhost:9000` (interactive docs at `/docs`), with the review harness inside.
It reaches the library only through the mcp-service, like any other agent.

| Endpoint | What it does |
|---|---|
| `GET /health` | liveness, and which providers are in use |
| `GET /api/v1/status` | providers plus the library's size and versions |
| `POST /api/v1/search` | one retrieval: results and the prompt-ready context (MS2 example) |
| `GET /api/v1/papers/{arxiv_id}` | one paper's library entry |
| `POST /api/v1/reviews` | start a review in the background; returns a run id |
| `GET /api/v1/reviews/{run_id}` | the run: subtopics, cards, budget, events, and the report when done |

## The harness (`api/harness/`)

| Module | Role | Decided by |
|---|---|---|
| `planner.py` | subtopics and queries; re-planning from the coverage table only | LLM |
| `relevance.py` | probability that a paper belongs; routes accept, reject, adjudicate | Jev (or LLM) |
| `carder.py` | the card kept for an accepted paper; reuses the library card | library, else LLM |
| `synthesizer.py` | one section per subtopic from cards only; citation verifier | LLM, then code |
| `context.py` | what each step may see (context engineering) | code |
| `loop.py` | rounds, budget, stop rule, partial reports, events | code |

Every step has an offline fallback, so the workflow runs end to end without any key. Providers:

```bash
LLM_PROVIDER=auto|gemini|openai|offline   # auto: Gemini key, then OpenAI key, else offline
RELEVANCE_PROVIDER=auto|jev|llm|offline   # auto: jev when TYPESAFE_API_KEY is set
```

Gemini uses `GEMINI_API_KEY` and `GEMINI_MODEL` (default `gemini-3.5-flash`), with JSON
Schema output and Pydantic validation. No GCP project or service account is needed for this
Developer API integration. See `docs/local_run.md` at the repository root.

Jev is called at `https://api.typesafe.ai/v1/systemone` with one `noul` (yes-or-no) question per
paper; the probability it returns is routed by `accept_threshold` and `reject_threshold`.

## Run

```bash
make run                                  # everything, from the repository root
cd src/api-service && sh docker-shell.sh  # uvicorn --reload with the code mounted
uv run pytest                             # hermetic: fake library and fake model
```
