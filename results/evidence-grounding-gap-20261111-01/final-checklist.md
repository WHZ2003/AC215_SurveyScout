# Final reconciliation

This is a completed local implementation/validation iteration with a failed quality gate,
not a claim that all proposed experiments ran or all semantic problems were solved.

| Requirement | Result and evidence |
|---|---|
| Preserve starting edits | `baseline/`, `source-manifest.json`, `git-status.txt`, `changes-from-start.json`; only five existing harness files and the main plan differ from captured starting files. New modules/tests/scripts/docs are separate. No reset or push. |
| Read actual implementation first | Existing scope v1.3, bounded-v2 recovery, full/default planning, operation/checkpoint/artifact paths were reused. No duplicate scope policy rewrite. No applicable AGENTS.md was found in the workspace/ancestor search. |
| Original question + valid topic + source gate | Preserved for single/batch/multitopic, adjudication, cache, final decision and cards; new tests cover corrupt contribution IDs, unknown topics, explicit fail and missing output. Provenance is not semantic truth. |
| Failure taxonomy | Raw scope/topic judgments, source failures, uncertainty, operation errors and delivery recorded separately; multiple causes and first blocking stage retained. 251 historical candidate lifecycles replayed. |
| Stable source references | Namespaced owner/version/offset/hash IDs; exact program extraction; invalid/cross-paper/stale/duplicate references rejected. Adjacent context and bounded overlap retained. No duplicate full paper text in ID input. |
| Contribution limits | Grounded card payload and structured synthesis preserve limits; direct relationships need an explicitly mapped direct contribution. Arbitrary semantic overclaim detection remains incomplete. |
| Local corpus audit | 1,000 papers/2,287 chunks all title/abstract; no full text. Exact local additions and no-addition/cap cases saved. No download/re-encoding/new dependency. |
| Bounded review | One per paper, four per task, two intervals, 1,200 added bytes; durable reservation, parent linkage, no paid review without new text. E1 is explicit control only. |
| E0/E1/E2 | E0 saved from fixed comparison; E1/E2 paid arms stopped by the failed prerequisite. Mechanics tested offline. No evidence-addition superiority claim. |
| Plan revision | One frozen omitted-dimension revision, 1–6 topics, old/new/reason/affected decisions saved; every affected paper must be rechecked. No auto-accept or new broad fallback. Offline only. |
| Requirement matrix | Anchored frozen dimensions; validated contributions; partial/direct/conflicting/missing states; no summing unrelated papers into relation support; stale coverage invalidated. |
| Gap queries | Existing follow-up opportunity only; at most three queries/two screening calls, fixed object/question and metadata filters, duplicate avoidance and explicit budget/no-evidence stop. Offline delivery/restart tested. No paid coverage result. |
| Split and controls | 36 real evidence cases/18 papers, disjoint paper/question-family split; English/Chinese equivalents share development family. Five synthetic controls separate. Medical and multimodal controls paid; year/CJK/invalid-ID/restart controls also offline. All labels provisional. |
| Fixed comparison | 54 cells, both arms same fixed plan/candidate/text/scope/model/budgets, three repeats, interleaved order; both disabled adjudication. Six anchor cells separate. All completed cells and the failed/repaired raw output retained. |
| Stage gates | Source-ID positive reference failures 1 versus quote 0; relevant acceptance 9/21 versus 12/21; IDs cost +44.8%. Stage failed; later paid stages explicitly stopped. No difficult cells removed. |
| Full-flow allocation | Conditional 3 question versions × 2 arms × 3 repeats = 18 tasks × 20 requests = 360, within 24 tasks/480 requests. Actual full-flow tasks zero. |
| Hard request/cost budget | SQLite reservation before dispatch, shared caps 900/USD 3 and stage limits; incomplete usage stays reserved. 61 actual requests, 61 usage records, USD 0.046615500 estimated, no unknown reservations. |
| Recovery | Real saved malformed-output fixtures plus four separate mocked processes; new simulated requests 1/1/0/0, total attempts 1/2/2/2. Rebatching/reordering/version changes cannot replenish action allowance. No exactly-once external billing claim. |
| Default release | Current scope/planning/retrieval/model defaults retained. Source IDs, supplementation, revision, matrix and gap helpers remain internal experiments. No new public experiment switches or frontend edits. |
| Versions and history | source-spans-v1, source-screen-v1, lifecycle-v1, local-review-v1, question-gaps-v1, grounded-report-v1 and existing bounded-v2; saved prompts/maps/schema identities/artifacts, old legacy defaults preserved. |
| Tests and coverage | 234 passed, four skipped; 91.41% API coverage above the 85% floor. `validation-final.txt`, `coverage.json`. |
| Ruff/format/diff | Final checks in `quality-checks.txt`; Git diff also includes pre-existing user changes, so attribution uses the starting snapshot. |
| Skipped checks | Four PostgreSQL environment tests; no new frontend build because no frontend modification; no paid E1/E2/full-flow/report audit after failed gate; no independent human gold or other-provider live testing. |
| Sensitive data | Existing credentials only; no .env copies, authentication headers or reasoning traces in raw artifacts. Final verification scans for configured secret bytes without printing them. |

Run `python results/evidence-grounding-gap-20261111-01/verify_final.py` to reconcile stored
attempts, costs, source maps, disjoint splits, preserved work and recovery results. This does
not call any provider. The implementation notes describe internal entry points and limits.
