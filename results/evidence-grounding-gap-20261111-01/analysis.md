# Implementation and staged evaluation

Execution date: 2026-11-11 in the client timezone. This implements the authorized local work
under [the main plan](../../plan/evidence-grounding-gap-retrieval.md). The first paid gate
failed; dependent paid experiments were stopped. Source IDs, local-review controls,
requirement matrices, explicit plan revision and bounded gap-search helpers remain internal
experiments. Production planning, scope semantics and retrieval defaults were not changed.

## Outcome

Source IDs did not improve admission in this fixed sample. Relevant acceptance declined
from 12/21 to 9/21 under provisional labels, while screening cost increased 44.8%. This is a
negative result. The representation change cannot be credited with broader relevance or
retrieval improvements. It also does not show that additional evidence or gap searches fail:
those paid treatments were not run after their prerequisite failed.

| Fixed screening measure | Free quotation | Source IDs |
|---|---:|---:|
| Completed screening cells | 27/27 | 27/27 |
| Candidate judgments, including repeats | 81 | 81 |
| Direct/partial accepted | 12/21 | 9/21 |
| Direct/partial not admitted | 9/21 (42.9%) | 12/21 (57.1%) |
| Partial accepted | 9/18 | 6/18 |
| Clearly irrelevant accepted | 0/18 | 0/18 |
| Medical 2501.00619 accepted | 0/6 | 0/6 |
| Real multimodal direct control 2501.00513 accepted | 3/3 | 3/3 |
| Required positive source-reference failures | 0 | 1 |
| Actual requests, including failed output/retry | 27 | 28 |
| Estimated screening cost, USD | 0.018541068 | 0.026842788 |

The extra source-reference failure was a scope-pass response for ambiguous LongBench v2
with a topic probability of 0.7 but no source reference for that topic. It was safely rejected.
Three other raw diagnostic errors were optional blank evidence on explicit negative scope
judgments. They are excluded from corrected mechanical-failure statistics; their raw records
remain unchanged. The program now treats those blanks correctly. The stopping conclusion
does not depend on this correction: no mechanical improvement was established, and relevant
retention regressed.

## Matched design and evidence boundaries

The paid fixed set used 18 real papers: nine development papers for the long-context family,
nine disjoint held-out papers for video-text retrieval. English/Chinese equivalent questions
used the same development papers and are one family, not independent evidence. Initial and
full views of each paper remained in the same split. Labels were frozen before paid calls
and before result-based tuning. The representation prototype had already been written;
there was no semantic prompt tuning against paid held-out outcomes. All labels are assistant
annotations, not independent human judgments. Some task-boundary labels, notably whether
frame retrieval is a necessary aspect of video-text retrieval, remain disputable.

`fixtures/frozen.json` contains 36 real paper-visible-evidence records, plus five separate
synthetic controls. The full-view labels are conservative provisional annotations and were
not used to claim supplemented rescues. Chinese synthetic source text tests literal language
handling only. It is never counted as real English-corpus benefit. Year-boundary and malformed
reference controls were exercised offline; no new paid year experiment was conducted.

The two arms shared fixed topics, papers, 900 visible snippet characters, title/year,
original question/constraints, scope v1.3 semantics, model, 4096 output cap, 24000 mandatory
input budget, empty isolated SQLite/project and memory off. Arms were interleaved and
repeated three times. The comparison isolates first screening, with adjudication disabled
for both arms. It therefore does not establish full production screening performance.
All admission/adjudication/cache/card boundaries were separately covered offline.

The ID schema adds compact contribution/strength/limitation metadata and source IDs, so its
token overhead is part of the treatment. Source text is not duplicated as a separate full
snippet. Context remains adjacent; long ambiguous units can overlap by 80 characters.
Provenance validation does not establish semantic support.

| Question version | Quote relevant accepted | ID relevant accepted |
|---|---:|---:|
| English long-context | 3/6 | 3/6 |
| Equivalent Chinese question, English papers | 3/6 | 0/6 |
| Video-text retrieval | 6/9 | 6/9 |

The decline is concentrated in Chinese-question partial-contribution decisions, not a
translation-based quote check. Original English source text remained English. Scope and
topic judgments still sometimes require more complete benchmark/length evidence from a
paper that could contribute one task aspect. There are also genuine uncertainties about
task applicability. These must not all be called confirmed semantic false rejections.

Specifically, CoLoR (`2412.18232`) passed original-question scope in all three Chinese ID
repeats, but topic probabilities were only 0.55–0.60 and 0.40–0.50. Reasons repeatedly demanded
a benchmark or length sweep, despite the fixed task topic permitting partial task evidence.
This is a topic-match/threshold nonadmission, not a scope rejection or an invalid source ID.
Both arms had adjudication disabled for the isolated comparison; production adjudication
could change the result, which was not tested here. No automatic plan revision is justified:
the applicable task dimension already exists in the fixed plan.

The isolated anchor comparison used one short English question, fixed dimensions and three
repeats. Both arms returned 9/9 structurally valid anchors; quote cost was USD 0.000437172,
ID cost USD 0.000794472. The ID source unit covers the whole short question, so this verifies
origin handling, not fine-grained semantic anchor selection or improved planning quality.

## What was implemented and verified

- Content-addressed source spans include paper/question namespace, owner, source version,
  offsets and hashes. Model IDs resolve to program-extracted original text. Unknown,
  cross-paper, stale, duplicate and corrupted references fail closed.
- Scope pass, valid topic support and verifiable evidence remain required through single,
  batch, multitopic, adjudication, final recording, cached reuse and card creation. No public
  scope bypass or new provider/model was introduced.
- Candidate lifecycle preserves provisional judgments, multiple causes, first blocking stage,
  provenance results, acceptance and delivery. A failed format/provider/budget operation
  is not relabeled as an irrelevant paper. Historical replay saved 251 candidate-run pairs.
- Contributions and visible-evidence limits reach cards and experimental structured synthesis.
  Unknown references and unsupported relationship declarations are removed. This is a
  mechanical boundary, not a complete semantic verifier.
- Local review has one durable allowance per paper, four per task, two local intervals and
  1,200 added bytes as a conservative token cap. It records exact additions, keeps parent/new
  decisions, uses the original question and fixed topics, and sends no paid call without
  additional local evidence. E1 is explicitly experimental.
- Requirements are frozen against question IDs. Partial metric/length contributions do not
  sum into relationship coverage. Changed decisions/sources invalidate coverage. One explicit
  omitted-dimension revision preserves old plans/decisions and requires rechecking affected
  papers. Gap searches use existing follow-up opportunities and budgets; they do not add
  a free round. These paths were tested offline, not promoted on semantic grounds.
- Prompt/schema snapshots, artifact storage, operations and task budgets are reused.
  Evidence reordering, rebatching, topic changes and invented action names do not provide
  a new allowance. Cross-process simulated dispatch/recovery counts are 1, 1, 0, 0.

## Actual local material

The existing index is `index-20261111-29f430b3`: 1,000 papers and 2,287 chunks. Every chunk
was found exactly inside its paper's title plus abstract; zero chunks provide full-text
evidence. Generated cards and graph metadata are not treated as new source evidence.
893 title/abstract sources exceed 1,000 characters. Thus a short retrieval hit may leave
an unseen abstract tail; multiple chunks are not proof of full text.

For the 251 historical source views, 211 have distinct local abstract material within the
frozen conservative cap, 14 have no additional text, and 26 exceed the cap. These are
candidate-run views, not 251 independent papers. For the current 81 ID-arm judgments,
27 qualify for investigation under the frozen eligibility rule and have available local
text. Their ranked selection records are saved; all remain unreviewed because stage 1 failed.
Availability proves potential information addition, not relevant or useful new support.

E0 is the saved no-review result. E1 and E2 have explicit `not run` records. Their mechanics
were exercised with mocks, including duplicate material, no-new-text skips, parent linkage,
year conflicts and restart allowances. There is no evidence that E2 outperforms E1, and no
cost-per-supported-rescue estimate can be calculated.

## Stopped stages and delivery

The frozen full-flow design was 3 question versions × 2 surviving arms × 3 repetitions =
18 tasks, at most 20 actual requests each (360), within the plan's 24-task/480-request ceiling.
It was conditional on prior gates and was not run. No difficult cell or failed output was
removed from the completed fixed matrix. Both gap/current schedulers would have had two
total rounds, three follow-up queries and identical task budgets.

No new research report was generated by the fixed-screen experiment; its `report=null` and
empty card lists are retained. These intentional stopping points are not evidence of a
production accepted-to-card failure. Offline tests cover actual card delivery. There is no
paid evidence of improved original-question coverage, relational support or report quality.
Plan revision was tested independently with fixtures before exercising the gap helper; no
paid plan-revision or retrieval experiment was justified after the prerequisite failed.

## Cost and release decision

All 61 actual requests have usage records: 147,933 input tokens, 28,862 output tokens,
110,200 input cache-hit tokens and 37,733 cache-miss tokens. There were 60 logical successful
cells and one first-attempt JSON syntax failure, repaired within its existing two-attempt
allowance. The failed output and retry are retained and charged.

Official DeepSeek Flash rates were checked before calls at
[the pricing page](https://api-docs.deepseek.com/quick_start/pricing/). Peak USD per million
hit/miss/output tokens: 0.006/0.30/1.20; off-peak rates are half. Recorded timestamps fall
in peak pricing. Estimated total and conservative settled ledger are both USD 0.046615500,
with zero unresolved reservations. This is a usage-based estimate, not an account invoice.
Requests and costs remain below the independent hard caps of 900 and USD 3.00.

Cost per initiated and per completed experimental cell is USD 0.000776925 (60/60 cells).
Per-screening-cell costs are USD 0.000686706 for quotes and USD 0.000994177 for IDs. There
are zero full research tasks, so full-task and successful-report cost denominators are
not available. Downstream paid cost is zero. A cost-per-rescue value is undefined because
no supported rescue experiment was completed. The higher cost and weaker retention are
reported directly; more scope passes are not interpreted as a benefit.

Only additive diagnostics and fail-closed mechanical safeguards accompany the code.
Source IDs, local review, plan revision, requirement matrices, grounded synthesis and gap
scheduling remain explicit internal experiments. No planning/retrieval/model default was
switched. Old task snapshots remain authoritative. No downloads, corpus re-encoding,
new dependency, external plugin, memory-policy change, frontend edit or GitHub push occurred.

## Limits

Labels are provisional, the held-out set is small, repeated and translated cases are not
independent observations, and the semantic rubric has disputed partial-task boundaries.
Only abstracts were available. Fixed candidates cannot establish corpus recall or search
coverage. Reference validity cannot establish a claim's truth. The remaining semantic
misclassification and relation-overclaim risk require independent review. Later-stage
helpers are mechanically tested prototypes, not quality-validated production strategies.
See the checklist and validation artifacts for exact tests and skips.
