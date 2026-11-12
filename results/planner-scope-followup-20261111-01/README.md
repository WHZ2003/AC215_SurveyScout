# Planner/scope follow-up experiment

See `analysis.md` for final conclusions and `experiment-matrix.json` for staged changes made before each affected experiment. Historical experiments were not overwritten. Baseline is the starting working tree, including prior user edits, not Git HEAD.

## Reproduction

From repository root, using the existing `.local/venv/Scripts/python.exe` and existing environment credentials:

```powershell
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py freeze
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py fixed --arms R0,R1 --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py fixed --arms R1b --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py planner --arms C0,R2 --cases long,multimodal,rag,narrow,chinese,nearby,year,ambiguous --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py planner --arms R2b --cases long,multimodal,rag,narrow,chinese,nearby,year,ambiguous --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py plannedfixed --arms C0,R2b --cases long --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup_replay.py
& .local/venv/Scripts/python.exe scripts/planner_scope_followup_replay.py --resume
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py planner --arms R3b --cases long,multimodal,rag,narrow,chinese,nearby,year,ambiguous --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py full --arms R0,R2b,R3b --cases long,chinese,multimodal --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup_resume.py
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py yearfixed --arms R0 --cases year --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py renamedfixed --arms R0 --cases long --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup_audit.py
& .local/venv/Scripts/python.exe scripts/planner_scope_followup.py cjkfixed --arms R0,U --cases long --repeats 3
& .local/venv/Scripts/python.exe scripts/planner_scope_followup_summary.py
& .local/venv/Scripts/python.exe scripts/planner_scope_followup_quality.py
& .local/venv/Scripts/python.exe results/planner-scope-followup-20261111-01/summarize_controls.py
& .local/venv/Scripts/python.exe results/planner-scope-followup-20261111-01/verify_final.py
```

Finished cells are reused; interrupted folders are refused, never silently overwritten. To conduct a new paid experiment, create a new output root and a new frozen matrix/ledger explicitly. Run API experiments sequentially: the ledger is designed for one worker, not concurrent writers. Offline summaries can run while a worker is active, but intermediate totals can include one unresolved reservation and are not final costs.

The hard limits are 1000 actual request reservations and US$3 at conservative peak tariffs. Stage allocations were amended before scope retest to fixed 240, planner 120, full 600, reliability/audit 40. The global cap is unchanged. Every retry and audit shares the ledger; missing usage retains its worst-case reservation. `cost-total.json` contains usage-based estimates, not account invoices.

## Evidence and controls

- Existing `index-20261111-29f430b3`, 1000 papers and 2287 chunks; no corpus download or library reencoding. Full-flow loaders force offline Hugging Face/Transformers mode.
- Model: existing direct `deepseek-flash`, non-thinking; provider defaults otherwise unchanged. Actual returned model identity and usage are in telemetry. Prices were checked against the official pricing page on 2026-11-11.
- Main comparisons: 4096 output cap, 24000 mandatory-input budget, 1 search round, k=3, maximum 4 cards, batch 3, 20 logical calls and 20 actual attempts per full run. Memory is off, separate empty SQLite/project for every cell. No memory maintenance or corpus writes from synthetic controls.
- `fixtures/candidates.json` has 24 question–paper pairs, not 24 independent papers. Long question is development; Chinese/multimodal questions share paper templates. Labels are assistant provisional, not independent human gold.
- `baseline/` freezes starting source; `final-source/` freezes runtime source before primary full-flow experiments. Later release-only changes expose explicit planning modes and activate bounded recovery for new API tasks; they do not change the evaluated model prompts. Per-cell source hashes and actual contexts are retained.
- Early fixed-worker per-cell hashes reflect files on disk while unrelated later code was being prepared. The worker imported scope/workflow/provider code once at startup: use the first fixed cell's hashes, saved schemas/instructions, baseline and scope snapshots to identify its executed behavior. Subsequent workers freeze hashes once at process startup. No experimental result was relabeled after later edits.
- Failed semantic scope candidates R1/R1b were not promoted into full flow. R0/R2b/R3b share current scope v1.2 and bounded-v2 recovery. Removing failed candidates was a recorded stage-gate decision, not dropping unfavorable primary repeats.
- Final release additionally selects scope v1.3 for new tasks: identical v1.2 prompt/schema with a CJK literal-evidence verifier fix. Its separate controlled test improved the same Chinese-only positive from 0/3 to 3/3; it is not credited with full-flow quality gains. `release-source-manifest.json` identifies the final release separately from `final-source/` used for the main experiments.
- Report audit IDs hide arm labels. It remains model-assisted abstract-level assessment. Empty evidence reports and failed deliveries receive zero coverage without a paid judge. Fixed-candidate outcomes never establish retrieval recall.

## Main files

`stage-1-analysis.md`, `stage-2-analysis.md`, `stage-3-analysis.md`, `planner-metrics.json`, `fixed-comparison.json`, `full-lifecycle.json`, `full-quality.json`, `metrics.json`, `api-stages.json`, `cost-details.csv/json`, `cost-total.json`, `budget-ledger.json`, validation logs and final checklist.

Per-cell artifacts include settings, raw responses, prompts/schemas, validated output, usage, state, selected contexts, attempts and isolated checkpoint databases. Raw malformed JSON and all failures remain available. No credential headers, keys or reasoning traces are saved.

Final recorded use: 625 requests, 625 usage records, US$0.240683274 at recorded-time tariffs and US$0.481366548 conservative peak accounting. All paid experiments ended. The last two reproduction commands are offline only. See `final-checklist.md` for unmet quality targets, compatibility limits and verification.
