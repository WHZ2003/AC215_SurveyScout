# Staged planner/scope/skill experiments

Read [analysis.md](analysis.md) for conclusions, limitations and the implementation checklist.

- `baseline-source/api/`: snapshot of the user's current API code before this task's edits.
- `fixed-long-A-1/2`, `fixed-long-B-5/6`: final fixed old-plan comparison. Earlier B repeats are preserved development diagnostics.
- `fixed-multimodal-*`: same candidate pool, explicit multimodal question, two repeats per arm.
- `fixed-aspects-B-1/2`: separate diagnostic with a fixed plan containing the accuracy-metric aspect; not a retrieval experiment.
- `full-long-A-1/2`, `full-long-B/C/D-3/4`: primary full-workflow comparison. Earlier B/C runs are development diagnostics, not pooled into primary results.
- `planner-*-C/D-4/5`: eight questions, two repeats each, incremental expansion measurement.
- `full-long-D-4-resume/`: separate restart observation; the primary failure is retained.
- Each worker saves settings, source hashes, contexts, model inputs/results, attempt telemetry, usage and isolated memory DB. Raw HTTP outputs were additionally captured from the C-3 planner calibration onward; earlier invalid provider bodies were not retained.
- `cost-details.csv/json`, `cost-total.json`, `budget-ledger.json`: all charges including diagnostics and unsuccessful attempts. The ledger uses worst-case peak reservations before dispatch.
- `audit-*/`: blinded report audits including failures. `audit-reprocessed.json` retains the first saved raw response under relaxed explanation-length limits, without changing scoring/support rules.
- `provisional-abstract-labels.json`: post-hoc assistant labels, explicitly not independent human gold or a full-corpus relevance set.
- `validation-api.txt`, `validation-lint.txt`: local verification results.

Use the existing `.local/venv/Scripts/python.exe`. Run API workers **sequentially** because
the shared experiment ledger is intentionally single-worker. Credentials are loaded by the
existing configuration helper, never copied into output. The scripts refuse to overwrite
completed results or interrupted telemetry. They enforce 320 attempts and USD 2 in aggregate.

```powershell
# Original sequence used additional preserved development repeats; see analysis.md.
.local/venv/Scripts/python.exe scripts/planner_scope_experiment.py fixed --arms AB --repeats 2
.local/venv/Scripts/python.exe scripts/planner_scope_experiment.py full --arms BCD --start 3 --repeats 2
.local/venv/Scripts/python.exe scripts/planner_scope_experiment.py planner --arms CD --case all --start 4 --repeats 2
# Safe offline recomputation of the saved result set:
.local/venv/Scripts/python.exe scripts/planner_scope_summary.py
```

The original corpus and index remain in place. HF/Transformers downloads are disabled in full
workflow workers. Fixed-candidate results must not be cited as retrieval-recall improvements.
