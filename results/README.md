# Local experiment records

Git contains the compact analyses, frozen protocols, aggregate metrics and cost records
selected in `.gitignore`. These are historical records; a successful test run does not
establish a semantic quality improvement. Read each analysis and its limitations.

Databases, per-request raw inputs and outputs, logs, corpus/index artifacts, and duplicate
baseline/final-source snapshots remain in the original local directories and are not
included in this repository. References to those artifacts in historical reports require
the local archive; a fresh clone is not a complete experiment replay package.

The `evidence-grounding-gap-20261111-01` implementation was rolled back at the user's
request. Its analysis and checklists document the experiment, not the current runtime.
See its `ROLLBACK.md` and `rollback-verification.json`. Its archived `final-source/` is
local only; this commit does not reinstall the rolled-back source-ID experiment.
