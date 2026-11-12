# Evidence grounding and gap retrieval: implementation and negative result

**Archived after rollback:** the user requested restoration of the pre-implementation
workspace. Runtime changes were reverted; these experiment artifacts are retained.
Read [ROLLBACK.md](ROLLBACK.md) for the current status. The text below describes the
historical implementation, not the active workspace.

Read [analysis.md](analysis.md) and [final-checklist.md](final-checklist.md) first.

The actual starting workspace, including uncommitted changes, is preserved in `baseline/`,
`source-manifest.json` and `git-status.txt`. Nothing was reset to HEAD or pushed.

- `inventory/`: 1,000-paper availability audit, manifests, input hashes and exact local additions.
- `fixtures/frozen.json`: 36 real evidence cases / 18 papers; five separately marked synthetic controls.
- `diagnostics/`: 251 historical candidate lifecycles and exact source-map replay.
- `grounding/`: 54 matched screening cells and six isolated question-anchor cells, with empty
  SQLite/project isolation, raw request/response artifacts, source maps, usage and decisions.
- `supplementation/`, `plan-revision/`, `gap-search/`, `full/`: explicit stopped-stage records.
  Local availability and prospective eligibility remain saved; E1/E2 were not paid after gate failure.
- `recovery/`: four separate mocked processes; request counts 1/1/0/0, no external HTTP.
- `audit/`: provisional semantic audit and limitations, not independent human gold.
- `budget.sqlite`, `budget-ledger.json`, `cost-details.*`, `cost-by-arm.json`, `cost-total.json`:
  durable reservations and all 61 actual paid attempts, including one failed output.
- `validation-final.txt`, `coverage.json`, `quality-checks.txt`, `final-verification.json`:
  validation and final reconciliation.

The current runtime includes additional offline guard fixes made after the paid cells:
optional empty negative references no longer count as mechanical failures; rebatching and
unregistered action names cannot replenish allowances; coverage invalidation and gap card
delivery were hardened. Paid prompts, candidate text and scope semantics were not retuned.
Use each cell's saved source hashes and artifacts to distinguish its executed snapshot from
the final source. Original provider outputs were not rewritten.

No full-flow report or E2-versus-E1 quality gain is claimed. A failed prerequisite is a valid
stopping result, not evidence that downstream ideas are ineffective or already validated.
