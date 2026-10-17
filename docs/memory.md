# SurveyScout memory and recovery

Implemented locally on 2026-10-17. This is an application-level memory system, not model
fine-tuning, hybrid search, GraphRAG, PDF parsing, or a new multi-agent framework.

## Storage and boundaries

All four layers reuse SQLAlchemy Core. The local Compose stack mounts `data/library.sqlite`;
Compose uses the existing PostgreSQL database via `MEMORY_DATABASE_URL`. Tables are created
additively on startup and are separate from the processor's replaceable library tables.
`MEMORY_DATABASE_URL` overrides `DATABASE_URL`. Direct non-launcher API startup defaults to
`sqlite:///surveyscout-memory.sqlite`; set a persistent path explicitly in production.

| Layer | Tables / representation | Write and read lifecycle |
| --- | --- | --- |
| L1 evidence | `review_sources`, immutable content hash and saved text | Capture when reading a paper or retrieved snippet; read during carding/synthesis and via evidence API |
| L2 task state | `review_runs`, `review_artifacts` step results | Checkpoint each external result and state-machine boundary; reload on inspection/resume |
| L3 project memory | `project_memories` | Validated candidate writes after explicit user constraints, screening decisions, cards; read for subsequent runs in the same project |
| L4 working context | `ContextBundle` in `review_artifacts`; IDs in run state | Build before each actual LLM invocation; retain selection/omission audit for inspection |

Evidence separates original abstract text from the mixed library entry containing derived
cards, and from retrieved snippets. Character ranges refer to the stored text object, not
PDF pages. No page/section locations are invented. `content_hash`, `paper_id`, `source_type`
and `evidence_id` identify a version. Observing changed text marks dependent active memories
stale while preserving the old source. A source reference does NOT establish factual support.
Cards and model findings remain `unverified`; semantic entailment verification is not implemented.
Rule-extracted cards use `derived_summary`; model-generated cards use `model_summary`.
Neither label means that the derived card has been checked against the original source.

Run state includes project, frozen config, model/provider, source fingerprint, phase, pending
papers, completed steps, decisions/reasons, cards, budget, sections, errors and events.

New runs use `coverage_version=2`: `seen` is a unique paper inventory, while
`seen_by_subtopic` deduplicates candidates separately for each topic. Screening decisions and
their checkpoint IDs use `(subtopic_id, paper_id)`; rejection in one topic cannot exclude the
paper from another. Relevance and adjudication require direct support for the target topic,
not merely the overall research question. Other-topic or other-run decision memories are
excluded from relevance context. The offline similarity fallback is still a baseline, not
a semantic topic classifier.

Each paper has one card and a `subtopic_ids` membership list. The legacy `subtopic_id` records
its first accepted topic. Topic counts and report sections use all accepted memberships;
their sum can exceed the number of unique cards. `max_cards` limits unique papers, while
existing cards can still be assessed under additional topics. Per-topic candidate counts and
acceptance rates drive re-planning. A stopped search is not evidence of complete coverage.
Historical records default to coverage version 1 and the UI labels their first-retrieval
assignment limitation. Completed reports are not silently reclassified or rewritten; start
a new review for corrected coverage. Legacy decisions on resumed runs retain only the topic
they actually assessed, and those runs retain their historical coverage-version label.

Large tool results are stored as artifacts, not copied into event messages. Source fingerprint
is derived from the library's MCP stats, including snapshot/index versions where available.
Resume checks the current fingerprint and refuses to mix changed snapshots; create a new run.

## Checkpoints and leases

Stable operation IDs address plan/replan, query, screening/adjudication, read, card and section
results. The completed-step marker and result are saved in one transaction. A crash between
result persistence and its application reuses the saved result. Cards and section lists are
updated at safe boundaries; idempotent memory writes repair interrupted promotion.

A database lease fences concurrent workers: 90 seconds, renewed every 15 seconds, with
conditional acquisition using state version. Checkpoint writes require the current lease.
Graceful shutdown cancels tasks, saves interruption and releases the lease. After a hard kill,
inspection/startup recovers expired `running`/`queued` leases as `interrupted`. A second resume
returns HTTP 409. Recovery uses the same model/relevance provider and frozen question.

An HTTP request can succeed remotely before its result reaches the checkpoint. Such an active
step is marked uncertain and may be retried on explicit resume; duplicate charges remain
possible. Attempts are persisted before dispatch. Missing API usage after interruption is
unknown, not zero actual consumption. Budget counters survive restart. No hidden reasoning
content is retained. Provider errors store categories/status only, not raw response bodies.

## Project memory semantics

- Omitting `project_id` creates `run:<run_id>` isolation. Nothing joins a global memory pool.
- `constraint`: explicit user `constraints` key/value pairs. New runs inherit active pairs;
  current explicit values win. Updating the same key supersedes the old version. Current
  run configuration is frozen; update a constraint before creating the next run.
- `finding`: derived card content with evidence references, exact question and paper scope.
  Distinct content in the same scope is retained on both sides as `unresolved`, without
  pretending to automatically understand scientific disagreement.
- `decision`: accepted/rejected result, reason, subtopic and exact question hash. It is
  advisory context, never a cross-run automatic exclusion or a query-skipping rule.
- `procedure`: supported through the memory API, requiring a real event hash in its origin
  run. The workflow does not automatically invent lessons from every run.

Writes validate schema, project/origin, source existence, scope, deduplication and conflicts.
`active` and `verification_status` are independent. No API can automatically promote content
to `verified`. SQL project filtering precedes deterministic context filtering. Non-constraint
memory also requires the same source fingerprint; exact question scoping deliberately limits
recall in this first version. A changed query or corpus is allowed to search again.

## ContextBuilder

All actual review workflow calls pass through `Harness.ask_for`, including LLM relevance and
citation-ID rewrites. Original formatters are retained. Memory and retrieved text are JSON
reference data in a user message; application rules live in the system message. This separation
reduces instruction confusion but is not a formal guarantee against prompt injection.

Required material is never silently truncated: question, effective constraints, step goal,
current role material and required evidence. Planner/replanner exclude paper findings; the
replanner gets coverage and five recent queries per subtopic, with older queries counted and
their omissions recorded. Relevance/carder only use the current paper's applicable memory.
Synthesis includes cards, unverified/derived labels, and associated source text.

Candidate ordering is stable by type/ID. Duplicate evidence and memories are removed. Old tool
outputs are not replayed wholesale; process history is represented by state/coverage. Optional
memory is removed if it cannot fit. Each omitted item has a reason. Applicable frozen constraint
memory IDs are recorded even though the value is already present in effective constraints.

Token accounting uses UTF-8 byte length plus message framing as a conservative estimate, not
an exact DeepSeek tokenizer. DeepSeek JSON schema instructions are included in the estimate.
Input budget is the smaller of the run's application budget (default 24,000) and model window
minus output allocation and 1,024 safety tokens. No tool schema is sent to DeepSeek: MCP calls
are executed by the Python workflow. Other providers use a conservative application window.
No extra LLM call is made for context selection or summarization.

If required material cannot fit, the bundle becomes `needs_split` before calling the model.
During synthesis the caller now partitions an oversized section into stable whole-paper
batches, retaining each paper's complete evidence and the current constraints. Partitions and
completed model results are checkpointed, including across restarts or a later budget increase.
Batch paragraphs are joined without an additional model call; this does not synthesize
comparisons between papers in different batches. No semantic compression or evidence truncation
is performed. The original overflowing bundle remains available for inspection.

If one paper alone cannot fit (or another role overflows), the run remains `needs_split`.
The run page offers **Resume saved review** and an optional larger input budget, still bounded
by the application's 100,000 maximum and the provider's configured window. The default remains
24,000. Resume uses saved research steps rather than starting the search again.

## HTTP examples

Use the interactive API at `http://localhost:9000/docs`. Examples contain no credentials.

```http
POST /api/v1/reviews
Content-Type: application/json

{"question":"How do LongBench and RULER evaluate long-context models?",
 "project_id":"long-context-study",
 "constraints":{"evidence_policy":"Use abstract-level evidence only."},
 "max_rounds":1,"max_cards":1,"k_per_query":3,"max_llm_calls":5,"max_api_attempts":6}
```

```text
GET  /api/v1/reviews
GET  /api/v1/reviews/{run_id}
GET  /api/v1/reviews/{run_id}/contexts
POST /api/v1/reviews/{run_id}/resume                 body: {}
POST /api/v1/reviews/{run_id}/resume                 body: {"input_token_budget":48000}
GET  /api/v1/projects/{project_id}/memories
GET  /api/v1/evidence/{evidence_id}
PATCH /api/v1/projects/{project_id}/memories/{id}     body: {"status":"revoked"}
PATCH /api/v1/projects/{project_id}/memories/{id}     body: {"status":"stale"}
PATCH /api/v1/projects/{project_id}/memories/{id}     body: {"content":"Revised constraint"}
```

Create candidates with `POST /api/v1/projects/{project_id}/memories`, using the `Memory`
schema shown in OpenAPI. To add a procedure, use `origin_run_id` and an `event_id` equal to
SHA256 of `api.memory.canonical(event.model_dump(mode="json"))` for an actual saved event.
Content updates preserve history; conflicting findings remain unresolved rather than overwritten.
The frontend retains historical run links, displays stage/saved version/error, and provides
a resume button for failed/interrupted runs. Budget changes are available through the API.

## DeepSeek configuration and official references

Root `.env` (injected by Compose, not copied into images): `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL=deepseek-flash`, `LLM_PROVIDER=deepseek`,
`RELEVANCE_PROVIDER=llm`. No credential alias was needed. Existing Gemini/OpenAI keys remain
unchanged. Default base URL is `https://api.deepseek.com`; only the official URL and `/v1`
variant are accepted. The payload uses `response_format={"type":"json_object"}` and
`thinking={"type":"disabled"}`, not OpenAI-specific structured-output parameters.

Official `/models` verified the configured model and 1,048,576-token total window on 2026-10-17.
Application output defaults to 2,048 (`DEEPSEEK_MAX_OUTPUT_TOKENS`, bounded 256–8,192);
`DEEPSEEK_CONTEXT_WINDOW` defaults to the verified window. Invalid JSON/schema, timeouts,
429 and selected 5xx receive at most two retries with 1/2-second backoff; auth, invalid
parameters and insufficient balance stop immediately. There is no cloud-provider fallback.

- [DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/)
- [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/)
- [Model metadata endpoint](https://api-docs.deepseek.com/api/list-models/)
- [Model details](https://api-docs.deepseek.com/quick_start/pricing/)

## Verified behavior and remaining limits

The original native run of `scripts/verify_memory.py` used real DeepSeek and local MCP with explicit cost limits.
The script now runs only in the uv-based verification container; see `docs/local_run.md`.
The existing native evidence below does not certify the new container runtime.
It records a budget stop with zero API attempts, successful resume, concurrent-resume 409,
three generated reports, nine actual requests, process restart retention, same-project reuse,
and different-project isolation. Evidence: `docs/evidence/memory_deepseek_verification.json`.
Automated tests separately cover interruption during screening, durable result reuse, lease
fencing, invalidation, conflicts, schema errors, timeout/retry behavior and role selection.

Limits: abstract-level sources; no semantic claim verifier; conservative token estimates;
exact question/snapshot matching can miss useful memory; no automatic semantic conflict
resolution; no retention/compaction job for accumulated history. APIs are local
project tools without a new authentication layer. SQLite/native behavior is exercised;
PostgreSQL schema/SQL compatibility is implemented but container/PostgreSQL runtime is not
validated by the native verification. Hard-kill recovery waits for lease expiry.

## Changed-file inventory

The root `.env` provider selectors were updated locally; credentials were retained and this file remains ignored. Credentials and local databases are excluded from the source update.

- `.env.example`
- `docker-compose.yml`
- `docs/evidence/memory_deepseek_verification.json`
- `docs/evidence/memory_tests.txt`
- `docs/local_run.md`
- `docs/memory.md`
- `scripts/local_runtime.py`
- `scripts/start-local.ps1`
- `scripts/verify_memory.py`
- `src/api-service/api/harness/context.py`
- `src/api-service/api/harness/contracts.py`
- `src/api-service/api/harness/llm.py`
- `src/api-service/api/harness/loop.py`
- `src/api-service/api/harness/synthesizer.py`
- `src/api-service/api/harness/workflow.py`
- `src/api-service/api/memory.py`
- `src/api-service/api/routers/health.py`
- `src/api-service/api/routers/memory.py`
- `src/api-service/api/routers/reviews.py`
- `src/api-service/api/runs.py`
- `src/api-service/api/service.py`
- `src/api-service/api/settings.py`
- `src/api-service/api/storage.py`
- `src/api-service/pyproject.toml`
- `src/api-service/tests/test_api.py`
- `src/api-service/tests/test_deepseek.py`
- `src/api-service/tests/test_harness.py`
- `src/api-service/tests/test_memory_workflow.py`
- `src/api-service/uv.lock`
- `src/frontend-app/src/app/runs/[id]/page.jsx`
- `src/frontend-app/src/lib/api.js`

## Container-only runtime update

Use `scripts/start-local.ps1` / `docker-compose.local.yml` for the existing SQLite corpus;
all CPU computation runs in containers. The original Compose stack uses PostgreSQL.
API memory/ContextBuilder/DeepSeek ship in the API runtime image, with uv-locked dependencies.
Verification has a separate image target sharing that lock; no host runtime fallback remains.
See [local_run.md](local_run.md) for migration, uv policy, checks and the Docker prerequisite.

The subsequent 2026-10-17 container verification passed with three real DeepSeek reviews
(nine API attempts), including checkpoint resume, restart persistence and scoped memory reuse.
In run `3305c6f198d5`, the user constraint "Describe abstract-level evidence only; do not invent
full-text results." became project memory `fd8ff153837d49e2b1f3419760b7d428`. That memory ID
appears in the selected contexts for same-project run `c3f7d9c13056`, and does not appear in
different-project run `a03e0d3e5ccd`. The verification also restarted the actual serving API
and confirmed that all three original and three new reports remained available and unchanged.
See [container memory evidence](evidence/container_memory_verification.json) for selected
contexts, evidence references, budgets and persisted results, and
[stack verification](evidence/container_stack_verification.json) for the serving restart.
This verifies the abstract-level memory workflow, not semantic factual entailment or a full
corpus rebuild. The limitations described above still apply.
