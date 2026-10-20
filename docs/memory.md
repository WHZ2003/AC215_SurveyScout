# SurveyScout memory and recovery

Implemented locally on 2026-10-17. This is an application-level memory system, not model
fine-tuning, hybrid search, GraphRAG, PDF parsing, or a new multi-agent framework.

## Summary of the October 17 update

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

Later changes (2026-10-18 and 19): with an LLM decider, screening judges up to six queued papers
against their open subtopics in one call (`RunConfig.screen_batch`, at most 40 pairs per call)
and adjudicates a batch's uncertain pairs in one more call; searching stops when the calls left
are only enough for the report's sections; DeepSeek can be reached through OpenRouter
(`DEEPSEEK_BASE_URL=https://openrouter.ai/api/v1`, model `deepseek/deepseek-v4.1-flash`). A real
rerun of the same question on the 500-paper library went from 80 calls without finishing round
one to two rounds and a model-written report in 42 calls (evidence/deepseek_batch_screening.json).
Before that, screening judged a paper against every open subtopic in one call
(see the coverage rules below), the synthesizer receives each card's original abstract instead
of the abstract plus the mixed library entry, a source whose text the prompt already quotes is
not repeated as evidence, and the library's search tool became hybrid (BM25 and vectors fused;
src/mcp-service/README.md).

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
Verification runs in that same image with the scripts mounted read-only at `/checks`, and the
tests in its `dev` stage, all from the one lock; no host runtime fallback remains.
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
| API suite after coverage fixes | 72 passed; 90% coverage | [Test log](evidence/topic_coverage_tests.txt) |
| Repository checks at container verification | 11 passed | [Test log](evidence/container_repository_tests.txt) |
| Local Docker/uv | Serving stack, one-shot images, uv environments checked | [Stack](evidence/container_stack_verification.json), [uv](evidence/container_uv_runtime.json) |
| Real RAG/MCP smoke test | HTTP retrieval and six MCP tools passed on 15-paper corpus | [Results](evidence/container_retrieval_verification.json) |
| Real DeepSeek memory test | Three reviews, nine API attempts; reuse, isolation, resume, restart retention | [Results](evidence/container_memory_verification.json) |
| Synthesis overflow recovery | Two bounded synthesis calls; original six papers retained | [Results](evidence/synthesis_budget_recovery.json) |
| Same-question rerun | 28 consistency checks passed; partial report after 80 calls | [Comparison](evidence/review_coverage_comparison.json) |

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

Update (2026-10-19), items 1 and 2:

- **Precision**: an LLM decider may accept a (paper, subtopic) pair only with evidence, 5 to 25
  consecutive words of the paper's title or snippet, which code finds in them (case and
  punctuation ignored). A confident pair without such words drops to the uncertain band; the
  adjudicator includes it only under the same rule. Included pairs keep their quote (the
  "why included" of the MS1 report). In the real rerun, the off-topic memberships of the
  previous run (a planning dataset under RAG, a video model under needle-in-a-haystack tasks)
  were gone, and every one of the 7 included pairs carries a quote from its paper
  (`evidence/deepseek_batch_screening.json`). Jev gives no quotes; its probabilities stand.
- **Calls and partial runs**: screening runs in batches and keeps calls for the report, so a
  review of the 500-paper library finishes in about 40 of 80 calls. When a budget does run out
  the run is `partial` and resumable, not `done`.

Update (2026-10-18): item 2's per-topic cost is reduced by judging every open subtopic of a
paper in one call (the topic tests need 4 screening calls instead of 8 for the same coverage),
and item 5's synthesis splits are rarer now that a paper's abstract is no longer sent twice
(about 1.3 kB of evidence per paper instead of 3.8 kB on the 500-paper library).
