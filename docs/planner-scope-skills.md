# Original-question screening and versioned planning

New API-created reviews retain `research_policy="expansion-v1"` by default. Checkpoints without this field
load as `legacy`, retaining the previous planner, screening and completed operations. The
policy is a run-state field, not a request option for disabling admission. `scope-v1` and
`constrained-v1` are internal ablation policies. Never relabel an old task as a new-policy task.

## Follow-up release (2026-11-11)

New reviews use `scope_revision="v1.3"` and `output_policy="bounded-v2"`. Scope v1.3 keeps
the v1.2 prompts and output schema unchanged, adding literal CJK source spans of at least
eight CJK characters after Unicode/whitespace normalization. English evidence retains the
existing verifier. Old snapshots without the Unicode policy retain their original behavior.
The proposed semantic scope v2/v2.1 variants failed quality gates and remain internal
experimental versions, never selected by the reviews API.

`POST /api/v1/reviews` accepts `planning_mode`: `default` (existing full expansion),
`minimal` (experimental answer dimensions plus separate `filter_quotes`), or `compact`
(the same plan plus compact expansion skill 2.1.0). For example:

```json
{"question":"Which benchmarks measure retrieval accuracy as language-model context length grows?","planning_mode":"minimal"}
```

Minimal/compact modes are explicitly selected experiments, not default promotions. They
retain mandatory original-question admission. Filter quotes must occur in user-owned text;
they are advisory extraction and never mutate `RunConfig` or constraint memory. Original
question and explicit configuration remain authoritative even if extraction omits a filter.
Only exact duplicate aspect/name/goal triples merge automatically; raw output and the merge
mapping are saved. Semantic near-duplicates can remain.

The skill endpoint also exposes implemented experimental version metadata/fingerprints.
Plans pin schema identity, prompt content, and skill snapshots before their operation. A
saved compact or minimal plan continues using its saved version after registry changes.

Bounded recovery persists each harness operation's attempts and actual context. The DeepSeek
adapter distinguishes JSON syntax, schema validation, output truncation and transport errors,
rejects duplicate JSON keys, and can remove only an enclosing Markdown fence. The second and
last attempt adds concise validation feedback within the original input budget. It never
supplies missing evidence, invents a pass, or changes user constraints. Actual attempt inputs
and raw outputs are stored as artifacts, without headers, credentials or reasoning traces.
Completed operations are reused; restarting does not reset the two-attempt total. Increasing
a task-wide budget does not replenish an exhausted operation. An invalid semantic source
anchor remains an explicit failure; cached invalid planner output is not silently rewritten.
Other providers retain their response parsing; the harness attempt gate still applies to
their observed requests. Maintenance outside the harness keeps its separate existing budgets.

Older runs with no `output_policy` load as `legacy`; no existing checkpoint is migrated.
Scope diagnosis distinguishes a passed scope with no supported topic from unverifiable topic
quotes. A scope pass is a model judgment with source provenance, not proof of semantic truth.

See [follow-up results](../results/planner-scope-followup-20261111-01/analysis.md). The complete
flow comparison uses scope v1.2 identically in every arm; the final v1.3 CJK-only fix has a
separate controlled test and is not credited with full-flow quality improvements.

## Admission

`harness/scope.py` uses the same structured response for one paper, multiple papers and
multiple topics. It adds original-question `pass / fail / uncertain`, an answer aspect,
reason and source quote. It accepts a paper only if scope passes and a known topic has
supported membership. Partial support of one necessary question aspect is sufficient;
images, video and medical terms are not lexical exclusion rules.

Missing or duplicate results and unverifiable positive scope quotes become uncertain.
One final adjudication per pending batch may resolve scope and uncertain topic memberships;
it uses boolean topic decisions, preserving the existing adjudication semantics. Both
scope and topic evidence must be literal source spans. This verifies provenance, not semantic
truth. A first-screen scope failure cannot be overridden by a topic match.

`max_scope_adjudications` (default 8 per run), `max_llm_calls`, `max_api_attempts` and the
mandatory context budget all apply. A scope adjudication reservation is checkpointed, so a
retry does not obtain another reservation. Completed screens and adjudications are reused
through the existing operation store. A final unresolved scope result is not admitted.
No missing output defaults to inclusion. Final decision recording and card creation also
enforce the gate, including cached decisions.

The structured model supplies the scope evidence even when the configured probability
decider is Jev. Probabilities from Jev or retrieval similarity alone cannot certify scope.
Without an LLM, offline planning is retained, no model expansion is claimed, and unverified
papers remain unadmitted. Empty-evidence reports state that the question remains unanswered.

Scope results bind question hash, explicit constraint hash, source version, paper text hash
and policy version. The screening prompt/schema version is also pinned in the checkpoint.
Original question and explicit constraints remain authoritative throughout planning,
screening, replanning and synthesis.

## Planning and skill list

`GET /api/v1/skills` lists the one implemented local skill:
`research_question_expansion` version `1.0.0`. Registry loading accepts only known IDs and
roles. The registry records allowed roles, enabled status, input/output schema versions,
content path, SHA-256 fingerprint and prompt budget. No external plugins or new dependencies
are used. Future proposed skills are not advertised as implemented capabilities.

The program pins the skill before the existing planner operation. One model call returns
the question brief, research object, tasks, comparison axes, expected answer, quoted explicit
constraints, advisory interpretations, ambiguities, query variants and linked subtopics.
There is no skill-selection call or separate default expansion call.

Plans allow 1–6 subtopics with 1–3 short queries each. Every topic has an `answers_aspect`
reference, `answer_goal` and `priority`. Aspect IDs must be unique, every dimension must be
referenced, and each dimension needs an exact anchor in the original question or frozen
constraint. Anchors and schema checks cannot prove semantic relevance. Historical paper
titles and summaries are excluded from initial constrained/expanded planning; frozen user
constraints retain their attribution. Later roles may use the existing scoped memory rules.

`question_expansion` and `plan_result` are advisory artifacts, never writes to user constraint
memory. The run page displays the brief, ambiguities, provenance, topic answer goals and scope
checks. Per-topic queries drive retrieval; the whole brief is not used as a retrieval query.
Priority is recorded for inspection; scheduling/priority experiments (plan arm E) are not
silently bundled into the C/D comparison.

## Persistence and errors

The full skill snapshot is saved in run state and as a skill artifact before the paid call.
Actual model inputs remain ordinary context artifacts; completed planner output remains an
operation artifact. The validated interpretation and plan are checkpointed. Resume uses the
saved skill content, including when the installed skill changes or disappears. Unknown or
disabled skills, missing content, unsupported snapshot schemas and corrupt hashes fail
explicitly before a paid planning request. There is no implicit legacy fallback.

Required material is never silently truncated to fit a context budget. Invalid model outputs
use existing bounded provider retries; source-anchor validation failures are explicit and do
not mutate the user's config. Completed external requests interrupted before durable result
commit can still repeat and incur another charge; exactly-once billing is not guaranteed.

## Evaluation

Reproduction scripts and staged data live in `results/planner-scope-skills-20261111/`.
Read its `analysis.md` before inferring effectiveness. Fixed-candidate checks establish
admission behavior, not retrieval coverage. The full comparison uses the existing 1000-paper
corpus/index, identical model/budgets and isolated empty memories. Broader retrieval recall,
full-text evidence verification and production-scale reliability remain outside this sample.

The pre-existing report-budget rule can still discard pending accepted candidates before
card creation. This separate issue was preserved for comparability and must not be mistaken
for a scope rejection. Decisions, final cards and report citations are measured separately.
