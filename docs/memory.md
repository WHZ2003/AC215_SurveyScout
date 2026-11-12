# SurveyScout memory and recovery

The application stores versioned evidence, task checkpoints and scoped project memory,
and assembles bounded context for each model call. Memory persistence is separate from
model training and from the paper retrieval index.

## Storage and boundaries

All four layers reuse SQLAlchemy Core. Compose uses the existing PostgreSQL database
via `MEMORY_DATABASE_URL`. Tables are created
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
paper from another. A multi-topic decider (Jev, or the LLM) judges a new paper against every
subtopic that has no decision for it yet in one call: one Jev request with a noul question per
subtopic, or one structured LLM call with a judgement per subtopic id. Each pair still gets its
own decision, decision memory and, in the uncertain band, its own adjudication; a subtopic the
model leaves out counts as not supported and is logged as `screen_gap`. The paper then counts as
a candidate of every judged subtopic, so their queries do not screen it again. The offline
decider keeps judging the retrieving subtopic only. Relevance and adjudication require direct
support for the target topic, not merely the overall research question. Other-topic or
other-run decision memories are excluded from relevance context. The offline similarity
fallback is still a baseline, not a semantic topic classifier.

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
their omissions recorded, plus the ids and titles (never the text) of up to three accepted
papers per subtopic, from which it may choose a citation lead. Relevance/carder only use the current paper's applicable memory.
Synthesis includes cards, unverified/derived labels, and each card's original abstract (the
mixed library entry only when a paper has no abstract section). A source whose text the task
material already quotes, such as the snippet of a relevance call or the entry of a carder call,
keeps its reference in the context but not a second copy of its text.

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

OpenRouter serves the same models through its OpenAI-compatible endpoint: set
`DEEPSEEK_BASE_URL=https://openrouter.ai/api/v1`, an OpenRouter key as `DEEPSEEK_API_KEY` and a
model id such as `deepseek/deepseek-v4.1-flash`; the client then sends OpenRouter's
`reasoning: {"enabled": false}` instead of DeepSeek's `thinking` switch. No other endpoint
receives the key.

Root `.env` (injected by Compose, not copied into images): `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL=deepseek-flash`, `LLM_PROVIDER=deepseek`,
`RELEVANCE_PROVIDER=llm`. No credential alias was needed. Existing Gemini/OpenAI keys remain
unchanged. Default base URL is `https://api.deepseek.com`; only the official URL, its `/v1`
variant and OpenRouter are accepted. The payload uses `response_format={"type":"json_object"}`
and the provider's switch to disable reasoning, not OpenAI-specific structured-output parameters.

Official `/models` verified the configured model and 1,048,576-token total window on 2026-10-17.
Application output defaults to 2,048 (`DEEPSEEK_MAX_OUTPUT_TOKENS`, bounded 256–8,192);
`DEEPSEEK_CONTEXT_WINDOW` defaults to the verified window. Invalid JSON/schema, timeouts,
429 and selected 5xx receive at most two retries with 1/2-second backoff; auth, invalid
parameters and insufficient balance stop immediately. There is no cloud-provider fallback.

- [DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/)
- [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/)
- [Model metadata endpoint](https://api-docs.deepseek.com/api/list-models/)
- [Model details](https://api-docs.deepseek.com/quick_start/pricing/)

## New review versus search the library

**Search the library** performs one retrieval operation: hybrid search over the library (BM25 and
embeddings fused) returning nearby papers. It does not execute planning, screening, or report generation.

**New review** starts a persisted research task: plan topics and queries, retrieve candidates,
screen topic-paper pairs, create cards, revisit gaps, and produce a report. This uses paid
LLM calls with DeepSeek. Search rounds, logical model calls, actual API attempts, unique cards,
and input tokens have separate limits.

The run page displays saved progress, topic coverage, cards, events, errors, and reports.
A run whose budget runs out ends as `partial`, not `done`: its report so far is shown with
`report.partial=true`, its phase is kept, and **Continue with more calls** (or a resume with a
larger `max_llm_calls`) finishes it from the saved step. A `done` run has a complete report.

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

Resume retains saved state for eligible failed/interrupted/needs-split/partial tasks; a partial
run resumes with `{"max_llm_calls": 120}` (budgets may only grow). Creating a new
run is a separate operation. Memory schemas, lifecycle, provider retries, and further examples
are above.

## Validation and limitations

Run `make check` for offline regression checks or `make test-images` for checks inside
service development images. Production deployment and access are documented in
[Cloud Run operations](../src/deployment/CLOUD_RUN.md).

- Source text is abstract-level. Citation IDs and literal evidence spans do not prove
  semantic entailment or full-text verification.
- Memory selection depends on project scope, source freshness, question and role. A saved
  memory is not guaranteed to be selected for a later request.
- Context sizes are conservative estimates. Required material that exceeds the budget must
  be split or resumed with an explicitly increased budget; evidence is not silently cut.
- Interrupted external calls may repeat before their result is durably checkpointed and can
  incur another charge. Hard-kill recovery waits for lease expiry.
- Project IDs scope memory; they are not authentication or per-user access controls.
- Successful persistence and recovery checks do not establish a memory quality or latency gain.
