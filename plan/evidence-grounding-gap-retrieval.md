# Evidence grounding, local evidence review, and question-gap retrieval

Date: 2026-11-11.

Status: Proposed; not implemented by this document. This change adds only this plan. It does not call paid APIs, change runtime defaults, modify previous experiments, rebuild the corpus/index, or push to GitHub. Future implementation and paid experiments require their own execution scope and declared budget; previous experiment authorization is not extended by this document.

## 1. Baseline and purpose

This plan follows [the scope-quality follow-up](planner-scope-quality-followup.md), [its analysis](../results/planner-scope-followup-20261111-01/analysis.md), and [its final checklist](../results/planner-scope-followup-20261111-01/final-checklist.md). Runtime behavior is described in [the implementation notes](../docs/planner-scope-skills.md). Freeze the actual workspace again when implementation starts; do not substitute Git HEAD for the user's current work.

The preceding experiment established the following boundaries:

- The shared original-question admission gate remains necessary. New semantic scope prompts did not improve partial-support admission; one variant admitted the known medical-image counterexample again. Those variants were not promoted.
- Some non-admissions arise after scope passes: topic support or quote validation can fail. Others arise from insufficient visible evidence, budgets, or output failures. They must not all be called semantic false rejections.
- Minimal planning reduced cost in a small experiment but retained planning failures and low coverage. Compact expansion did not establish stable incremental quality gains.
- New tasks use the CJK quote-verification repair and bounded output attempts. Planning still defaults to the existing full expansion; minimal and compact remain explicit experiments.
- The CJK repair was tested using a synthetic Chinese source. It is not evidence of better retrieval or screening of real English papers.
- Prior labels were provisional and often abstract-level. The fixed set reused paper templates, and English/Chinese equivalent questions were not independent question families.

The next objective is to identify where useful evidence is lost, reduce avoidable source-reference failures, and then test whether additional local evidence and targeted retrieval answer more of the original question. More accepted papers, more topics, and longer reports are not success criteria.

The intended sequence is:

1. Diagnose non-admission by stage and introduce source-span references.
2. Review a bounded subset of candidates using genuinely additional local evidence.
3. Retrieve against unmet original-question requirements, including relational requirements.

## 2. Invariants and exclusions

Admission still requires original-question scope `pass`, support for at least one valid topic, and verifiable source evidence. Apply it at single/batch/multitopic screening, adjudication, cached-result reuse, final decision recording, and card creation. No experiment exposes a public switch to bypass scope.

A paper may support one necessary aspect without answering the whole question. Vocabulary overlap is insufficient; image, video, and medical terms are neither automatic exclusions nor grounds for inclusion. Explicit user constraints retain authority. Model interpretations, historical papers, and newly encountered terminology cannot create binding user constraints or broaden the research object.

Missing output, invalid source references, insufficient evidence, exhausted budgets, and final uncertainty never default to acceptance. Preserve their distinct causes. A source-reference check proves provenance, not semantic support.

Use the existing model, provider, corpus, index, and memory controls for matched comparisons. Do not add dependencies, external plugins, DSH, DuckDB, a new retriever, automatic full-text downloads, or corpus-wide re-encoding. Do not simultaneously tune scope semantics, expansion verbosity, ranking algorithms, or long-term memory.

Keep the current two-attempt limit per logical operation across restarts. A new evidence review is a separately budgeted action, not a way to reset an exhausted operation. Old tasks retain their frozen prompt/schema/skill/recovery behavior.

## 3. Stage 0: Freeze inputs and audit the failure paths

### 3.1 Baseline capture and local evidence inventory

Save relevant source files or patches, hashes, Git status, model/provider settings, corpus manifest, index ID, retrieval parameters, truncation rules, planner mode, prompt/schema/skill versions, budget configuration, and initial memory state. Preserve all existing edits.

Before designing evidence supplementation, inspect the actual local storage capabilities:

- Which papers have only titles/abstracts, and which have additional chunks?
- Can chunks be obtained by a verified paper ID, with stable source/version identity?
- Are chunks genuinely different text or overlapping copies of the same abstract?
- Can local lookup work without fetching remote content or creating embeddings?
- How are offsets, page/section information, and truncation boundaries represented?

Produce an availability table. Do not infer full-text availability from the number of indexed chunks. If there is no unseen relevant local material, mark supplementation unavailable; do not manufacture an information-gain claim by repeating the same abstract.

### 3.2 Candidate lifecycle and diagnostic taxonomy

Record each candidate's path: retrieved, submitted for screening, scope judged, topic judged, evidence verified, adjudicated, admitted, card created, and cited. Preserve provisional model judgments separately from validated final decisions.

| Diagnostic | Meaning | Appropriate next investigation |
|---|---|---|
| Scope fail | Model explicitly rejects the original-question relationship | Inspect whether partial contribution was incorrectly treated as insufficient |
| Scope uncertain | Visible evidence cannot resolve the relationship | Determine whether useful unseen local evidence exists |
| Scope pass without topic | Scope passes but no valid topic is supported | Inspect the plan and topic-match judgment separately |
| Invalid evidence reference | Unknown ID, wrong paper/version, or invalid span | Inspect source mapping and model reference output |
| Semantic evidence mismatch | Referenced text exists but does not support the contribution | Evaluate model judgment; do not classify as a copying defect |
| Operational non-admission | Budget, provider, parsing, or validation prevents completion | Diagnose reliability independently of paper relevance |
| Accepted but undelivered | Admission succeeded but no card/report use followed | Inspect downstream delivery; do not count as a scope false rejection |

Allow multiple causes and record the first blocking stage. Do not force every failure into a single category. Separately report the model's raw positive judgment, provenance validity, and final admission.

### 3.3 Evaluation labels

Construct a development set and a held-out set before prompt changes. Target at least 30 question-paper-visible-evidence cases drawn from at least 15 distinct real papers, subject to verified local availability. If the corpus cannot support this, reduce the claim rather than filling the real-paper denominator with synthetic examples.

Split by paper/source family and related question family to prevent overlapping chunks, translated questions, and synthetic variants from leaking across sets. Label the exact visible text, not facts from an unseen full paper. Keep real and synthetic cases separate.

Each case records question, explicit constraints, paper/source identity, evidence hash, direct/partial/irrelevant/insufficient/ambiguous label, supported requirement, literal source spans, rationale, and reviewer status. Supplemented evidence receives a separate evidence-level label; do not silently relabel the original view.

Mandatory controls include the medical-image paper `2501.00619`, direct retrieval evaluation, applicable metric-only contributions, wrong-task accuracy metrics, genuine multimodal retrieval, ambiguous/truncated evidence, year boundaries, and equivalent English/Chinese questions. Use synthetic Chinese-source material only for language-handling controls and label it as synthetic. An English source must not be translated and presented as a literal quotation merely because the question is Chinese.

Assistant annotations remain provisional unless independently reviewed. Freeze disputed cases separately; do not force ambiguous or insufficient cases into the irrelevant class. Save development decisions and keep held-out labels fixed.

## 4. Stage 1: Source-span references and grounded contributions

### 4.1 Deterministic evidence preparation

Prepare stable, numbered source units before the model call. Prefer sentence-sized units where boundaries are reliable; use bounded text spans when sentences are too long or segmentation is ambiguous. Do not add a sentence-tokenizer dependency solely for this feature.

Each unit records paper ID, source/chunk identity, source version, character offsets, original text, and content hash. A reference is namespaced by source identity, never a reusable bare `S1` across papers. Preserve adjacent context and any overlap mapping so fragmentation does not hide negation or qualifiers.

The model returns source IDs and a concise contribution statement. The program resolves the IDs and extracts exact original text for evidence fields, cards, and artifacts. Unknown IDs, cross-paper IDs, stale versions, and out-of-range spans fail validation. Do not accept an ID from metadata or a topic description as paper evidence.

Avoid duplicating every source as both a full snippet and a second numbered copy. Measure the additional ID/schema tokens and any context loss. Required user constraints must never be truncated to make room for numbering.

### 4.2 Original-question anchors

Prepare equivalent identifiers for exact spans in the original question and explicitly attributed user constraints. Planner output references these identifiers; the application resolves the original text. Model paraphrases remain interpretations rather than replacements for original wording.

Span selection can be structurally valid and semantically wrong. Continue to review whether the selected user span actually supports the proposed answer requirement. Separately test planner-anchor references and paper-evidence references so improvements in one are not credited to the other.

### 4.3 Contribution record

Extend or reuse existing fields conservatively. A candidate contribution contains:

- The original-question requirement or exact question span it supports.
- The valid topic mapping used for admission.
- A short contribution description and one or more bounded source references.
- Evidence strength and the limitations of the visible material.
- The paper/source/schema/policy identities needed for replay.

For example: "Supports the retrieval metric definition; the supplied material does not provide a context-length comparison." This is a statement about the visible evidence, not proof that the full paper contains no such experiment.

Propagate validated contributions to cards and synthesis. Do not allow a metric-definition contribution to become evidence of an accuracy-versus-length trend. A source ID's existence is never sufficient to approve the claim.

### 4.4 Isolated evaluation

First use offline fixtures to test extraction, offsets, Unicode, punctuation, overlapping chunks, duplicate IDs, wrong-paper references, source changes, and restart behavior. Include real saved quote/anchor failures.

Then compare free-form quotes with source IDs using identical candidate text, fixed plans, scope semantics, model, and budgets. Do not provide extra surrounding text only to the ID arm. Run at least three repetitions per frozen setting, subject to the declared cap.

Measure reference validity, mechanical non-admission, semantic evidence support, direct/partial retention, known-negative admission, token cost, and output failures. Separately compare planner anchors using the same questions and requirements.

Continue only if reference failures decrease without a new admission bypass or a clear regression on direct/multimodal controls. If reference output is reliable but semantic selection is not, report that boundary; do not call the change a general relevance improvement.

## 5. Stage 2: Bounded review with additional local evidence

### 5.1 Eligibility and selection

Freeze eligibility and ranking before seeing evaluation outcomes. Eligible cases are unresolved evidence, a plausible partial contribution blocked by missing context, or an explicitly logged scope-versus-contribution inconsistency. Eligibility is a reason to investigate, not a positive relevance label.

Record every eligible candidate, which ones receive the limited review slots, and why others do not. Do not use gold labels, manual knowledge of the desired outcome, or words such as "accuracy" alone to select candidates. Clear explicit-constraint conflicts do not become review candidates merely because local chunks exist.

An explicit scope failure remains authoritative for its original evidence bundle. A review may replace it only through a newly versioned judgment with genuinely additional, relevant evidence. Preserve both judgments and their linkage; never relabel an earlier failure as if it had originally passed.

### 5.2 Retrieval and information gain

Fetch only from the same paper's existing local material using verified identity. Reuse existing lookup/search capabilities where possible. Deduplicate overlapping text and record exactly which characters/spans were not visible in the initial bundle.

Proposed initial limits are one supplemental review per paper, at most four reviewed papers per task, at most two additional chunks per paper, and at most 1,200 additional input tokens per paper. Freeze or lower these values after the availability audit and before paid runs; all material still must fit the existing context budget. Do not truncate away conditions or negation to satisfy a cap.

If no distinct useful text is found, save `no_additional_local_evidence` and make no paid review request. Material from another paper cannot be used to certify this paper's contribution.

### 5.3 Judgment and budgets

Evaluate the original question, explicit constraints, fixed valid topics, initial evidence, and added evidence together. Both scope and topic support still require validated sources. An eventual pass must identify the added evidence that changed or clarified the judgment, or explicitly report that the outcome changed without new supporting evidence.

The evidence-review action has a separate persisted allowance, but its requests consume the same task and experiment totals. Its logical operation has at most two actual attempts across restarts. A new bundle hash alone does not authorize another review: the parent candidate's review allowance must also be available. Reordering identical spans does not create a new bundle.

Retain final uncertainty when evidence remains insufficient. Do not download a paper, weaken provenance rules, or silently fall back to legacy admission.

### 5.4 Three-arm fixed-candidate experiment

Use a frozen initial candidate pool and plan:

| Arm | Treatment | Purpose |
|---|---|---|
| E0 | No supplemental review | Baseline admission and cost |
| E1 | One explicit review action with the same evidence | Estimate stochastic reconsideration alone |
| E2 | One review action with distinct local evidence | Measure the increment associated with new material |

E1 is an experimental control, not a proposed production retry loop. E1/E2 have equal review opportunities and per-action attempt limits. Do not force equal actual token usage by padding; record different input costs and use common maximum budgets.

Report rescued direct/partial cases, new irrelevant admissions, final uncertainty, marginal cost per supported rescue, and the availability of additional local evidence. A rescue requires a previously unadmitted relevant candidate to pass the full gate with valid evidence, not merely a scope status change.

Keep unavailable and unselected candidates in end-to-end denominators; also report the eligible/available subset. If same-evidence review performs similarly, do not attribute all E2 changes to better evidence.

## 6. Stage 3: Original-question gaps and controlled plan revision

### 6.1 Requirement and evidence matrix

Create a frozen initial set of answer requirements grounded in user text. For the long-context question, examples are benchmark/task identification, retrieval-accuracy measurement, and evaluation across context lengths. Preserve the relationship among object, task, metric, and varying length rather than treating them as unrelated keywords.

For each requirement record user-text anchors, validated contributions, evidence strength, limitations, missing evidence type, and next action. Operational states may include missing, partial, directly supported, unresolved, and conflicting. Keep the evaluation rubric independently frozen; the model cannot improve its score by changing the requirement list.

Count only validated evidence toward support. Topic counts, card counts, model explanations, and statements that evidence is missing do not fill a requirement. Compatible direct evidence may support a relationship; unrelated papers separately mentioning length and accuracy do not establish a length-accuracy trend.

### 6.2 Scope pass without a suitable topic

Distinguish an absent answer dimension from a topic-match mistake and from invalid evidence. If the original question genuinely requires a missing dimension, propose an explicit plan revision grounded in the original user text, not in a desire to admit the candidate.

Initially allow at most one revision round per task, within the existing 1-6 topic limit. Prefer refining or merging topics when appropriate. Save the old plan, proposed change, reason, requirement references, new version, and affected decisions. If no legitimate revision fits, retain the diagnostic instead of inventing a broad catch-all topic.

After revision, re-evaluate affected topic memberships under the versioned plan before admission. Reuse compatible independent scope results only after identity checks; do not reuse old topic membership as if the plan were unchanged. Already admitted cards remain auditable under their original decision and must be mapped or revalidated before contributing to revised coverage.

Measure this revision mechanism separately on fixed candidates before combining it with new searches.

### 6.3 Gap-driven searches

Use the existing bounded replanning opportunity to select the most consequential unmet original-question requirement. Produce queries that preserve the research object and explicit constraints and target the missing evidence type. Avoid repeated queries and already reviewed papers unless new evidence is available.

Initially cap this at one gap-search round and at most three queries per task. Charge query generation, retrieval operations, screening, adjudication, and reporting to their appropriate existing budgets. Local retrieval may have no provider fee but still needs operation counting and elapsed-time measurement.

Store the requirement, prior evidence status, rationale, queries, returned candidates, and resulting contribution changes. The search decision cannot create a new binding user constraint. Do not let a broad query redefine what qualifies as relevant.

Stop when no actionable gap remains, no new evidence is found, or the search/task budget is exhausted. Report unresolved requirements explicitly rather than repeatedly searching to fill a paper quota.

### 6.4 Search-scheduling comparison

Compare the current topic-count-driven selection with gap-driven selection under the same allowed follow-up rounds, query count, retriever, ranking parameters, and total task budget. Also retain a no-follow-up reference when affordable to distinguish the value of an extra round from the value of its scheduling.

Unlike fixed-candidate tests, these arms may retrieve different papers. Measure original-question evidence discovered, duplicated evidence, supported relationships, delivery, and marginal cost. Without corpus-wide relevance labels, call the result candidate-pool discovery or requirement coverage, not full-corpus recall.

## 7. Persistence, operations, and compatibility

Snapshot the segmentation algorithm/version, source identity and text hashes, question-anchor map, evidence bundle, contribution schema, prompt/schema/skill identity, plan revisions, requirement matrix, review allowances, and search allowances. Persist actual model context and source resolution artifacts.

Operation identities must distinguish different question/constraint/evidence/plan versions while preserving the parent allowance that prevents repeated reviews. Reserve task attempts and costs before dispatch. Completed operations are not resent; exhausted operations stay exhausted after process restart or a larger task budget.

An interrupted dispatch with unknown provider receipt conservatively consumes the reserved allowance. Do not promise exactly-once billing. Missing usage retains the applicable conservative reservation.

Old checkpoints use their recorded policy. Do not reinterpret legacy free-text evidence as validated span references or regenerate source IDs from changed text. New defaults, if justified later, require a new-task policy version and compatibility tests; this plan changes no default.

## 8. Full-flow comparison and evaluation

Advance only stages with acceptable local and fixed-candidate evidence. Freeze the exact arm definitions before full runs. A proposed cumulative comparison is:

| Arm | Behavior |
|---|---|
| F0 | Current released baseline |
| F1 | F0 plus validated source/anchor references and contribution propagation |
| F2 | F1 plus bounded local evidence review |
| F3 | F2 plus validated plan-revision and gap-search mechanisms |

Do not claim F3 isolates scheduling if it also adds plan revision or a follow-up round. The separate revision and scheduling experiments above provide that attribution. If a stage fails, omit its dependent arms before running the affected matrix and retain its negative results.

Use at least two substantively different question families, plus an equivalent-language check, with three repeats per selected arm when the budget permits. English and translated Chinese questions count as one family. Freeze the question list and complete balanced comparison blocks; do not choose easy questions after inspecting results.

Keep planner mode fixed across each comparison; current default is the reference unless a separately declared experiment specifies otherwise. All arms share the current CJK verification and bounded recovery policy, provider/model, corpus/index, output limit, candidate truncation rules, isolated empty memory, and total budgets. Interleave arms and record cache hits and pricing windows. Do not infer algorithmic savings solely from a lower-price window.

Report:

- Direct/partial non-admission, with semantic rejection, uncertainty, reference failure, and operational failure separated.
- Clearly irrelevant admissions among actually screened labeled negatives, plus mandatory medical/multimodal controls.
- Mechanical-reference validity separately from semantic claim support.
- Requirement coverage using predeclared 0/1/2 criteria; missing evidence statements score zero.
- Relational support, contribution overstatement, contradictions, and citation provenance.
- Eligible, selected, supplemented, rescued, and still-unresolved candidate counts.
- Plan omissions, invalid revisions, duplicate evidence, and unsupported scope expansion.
- Task completion, evidence-bearing reports, accepted-to-card gaps, and restart requests.
- Logical operations, actual attempts, review/repair calls, input/output/cache tokens, elapsed time, estimated fees, and unresolved reservations.
- Cost per initiated task, per completed task, and per supported rescue; zero-rescue cases have no finite cost-per-rescue estimate.

Include failures and empty reports. Report paired per-question results and variation, not only pooled means. Review sampled claims with hidden arm labels; model audits remain auxiliary. Source matching is not an independent scientific validation. Report provisional labels and small denominators explicitly.

## 9. Decision gates and proposed paid budget

All admission, identity, constraint, and restart invariants must pass offline before paid expansion. Any new medical-counterexample admission or clear degradation of direct/multimodal controls triggers diagnosis rather than being averaged away.

Source references should reduce mechanical failures without weakening semantic checks. Local supplementation should show supported rescues beyond the same-evidence control without new known-negative admissions. Gap retrieval should repeatedly add evidence for missing original requirements rather than merely adding cards. Zero available supplemental text is a valid reason to stop that stage.

Before full paid evaluation, freeze the minimum useful improvement and acceptable cost increment using the diagnosed baseline denominators. Do not select numerical acceptance thresholds after seeing held-out results. Default promotion requires repeated gains across at least two distinct question families and no unresolved critical regressions; three repeats remain preliminary evidence.

The following is a proposed ceiling, not current authorization or a live price quote:

| Stage | Maximum actual provider requests, including retries and audits |
|---|---:|
| Span/anchor comparisons and fixed diagnostics | 120 |
| Local supplementation and same-evidence controls | 160 |
| Plan-revision and gap-search diagnostics | 100 |
| Balanced full-flow runs | 480 |
| Reliability probes and necessary independent audit calls | 40 |
| Total | 900 |

Proposed full-flow capacity is at most 24 runs, each capped at 20 actual attempts; the final question/arm matrix must fit that capacity. If three question versions and four arms with three repeats are required, either reduce arms using the stage gates or explicitly revise the declared matrix and budget before dispatch; do not silently squeeze 36 runs into a 24-run allocation.

The provisional monetary ceiling is USD 3.00, with an initial planning estimate of USD 0.20-1.20 based only on prior experiment scale. Added evidence may materially change token usage. At implementation time, verify the existing provider's official rates, calculate worst-case reservations from the frozen settings, and announce the expected range and both hard limits before any paid run. No credential values are saved or printed.

Stop when either request or cost cap is reached. All calibration, unsuccessful calls, control arms, restarts, and audit requests share the ledger. Reallocation must be recorded prospectively without raising the global cap. Prefer fewer complete matched blocks over many unmatched arms; preserve incomplete units and explain budget stops.

## 10. Likely implementation locations

Confirm the current APIs before edits; these are responsibilities rather than mandated new files.

| Area | Intended responsibility |
|---|---|
| `api/harness/scope.py` | Source references, validated contribution fields, existing shared admission checks |
| `api/harness/planner.py` | Question-anchor references and auditable requirement/plan revisions |
| `api/harness/contracts.py` | Versioned evidence maps, diagnostics, contribution and allowance state |
| `api/harness/context.py` | Bounded evidence packaging without duplication or loss of user constraints |
| `api/harness/workflow.py` | Candidate lifecycle, supplemental reviews, revision/search operations, persistence and budgets |
| Existing local retrieval/storage adapter | Verified same-paper chunk lookup using the current corpus; identify the real implementation before changing it |
| `api/harness/carder.py`, `synthesizer.py` | Preserve contribution limits and prevent unsupported relational conclusions |
| Existing provider adapter | Reuse bounded recovery; no unrelated prompt/retry changes |
| Run routes and frontend | Explicit experimental controls and explanations for non-admission; no scope bypass |
| Existing scope/planning/recovery tests | Fixtures, source identity, gates, budget and restart regressions |
| Existing experiment scripts | New staged matrix, source-level labels, lifecycle and cost accounting |

Use the existing operation/checkpoint/artifact infrastructure. No skill-selection API call or new independent expansion call is needed for this work. If a skill or schema changes, give it a new version and preserve old snapshots.

## 11. Validation and delivery

The implementation sequence is:

1. Freeze the workspace and actual evidence inventory; classify prior non-admissions and split the diagnostic cases.
2. Implement lifecycle diagnostics and deterministic source resolution; run offline fixtures.
3. Test paper references and question anchors separately on fixed inputs; retain negative results.
4. Implement bounded local supplementation and compare E0/E1/E2.
5. Test contribution propagation and explicit plan revision independently.
6. Add requirement-gap retrieval only after the preceding gates; compare equal-opportunity search policies.
7. Run the frozen full-flow matrix for surviving variants and make an explicit release decision.
8. Run relevant API tests, required coverage, Ruff/format/diff checks, and a frontend build if changed. Identify skipped PostgreSQL or provider tests.
9. Reconcile the final code, plan, raw artifacts, attempt counts, and fee ledger; report all deviations and unresolved issues.

Offline coverage must include malformed/unknown/cross-paper references, Unicode and English source fidelity, offsets and overlaps, source-version changes, missing local chunks, duplicate supplemental bundles, wrong-task metrics, explicit constraints, simultaneous scope/topic failures, plan revisions at topic limits, invalid relational synthesis, budget exhaustion, interrupted dispatch, repeated recovery, and old checkpoints after registry/schema updates.

Create a new directory such as `results/evidence-grounding-gap-<date>-<unique-id>/` containing:

```text
README.md / analysis.md / final-checklist.md
settings.json / source-manifest.json / experiment-matrix.json
baseline/                  # source snapshot or patch, preserving existing work
inventory/                 # actual locally available evidence and lookup capability
fixtures/                  # split labels, exact visible text, original failures
diagnostics/               # lifecycle and layered non-admission reasons
grounding/                 # paper-reference and question-anchor comparisons
supplementation/           # E0/E1/E2 and information-gain records
plan-revision/             # fixed-candidate revision diagnostics
gap-search/                # equal-opportunity scheduling comparisons
full/                      # complete and failed paired runs
recovery/                  # cross-process fixtures and actual restart records
audit/                     # rubric, blinded assessments, limitations
budget-ledger.json / cost-details.csv / cost-details.json
metrics.json / validation.txt
```

Each unit saves exact model inputs, model outputs, resolved source references, usage, operation identities, evidence/plan versions, and recovery records. Exclude credentials, authentication headers, and hidden reasoning. Do not overwrite earlier results or rewrite development cases as held-out successes.

Final reporting must answer separately: which failures were mechanical; which remained semantic; whether local material supplied new evidence; whether that evidence rescued valid partial contributions; whether gap searches supported previously missing relationships; whether the medical counterexample remained excluded; whether reports respected contribution limits; how much each gain cost; and which conclusions remain limited by source availability, provisional labels, repeated templates, and small samples.
