# Rollback status

At the user's request, this iteration's runtime, test, script and documentation changes
were removed from the active workspace. Six existing files were restored byte-for-byte
from the implementation-start snapshot, and nine newly added files were removed.
All 125 files in the starting source manifest match their original hashes. Pre-existing
uncommitted work was preserved; Git HEAD was not used as the restoration source.

The main plan was restored to its original design. Experiment outputs, raw responses,
cost records, baseline and final-source snapshots remain archived in this directory.
The analysis and implementation checklists describe the historical experiment, not the
currently installed runtime. Reproduction of that implementation requires its archived
`final-source/` snapshot; its experimental entry points are no longer installed.

See `rollback-verification.json`, `rollback-tests.txt` and `rollback-coverage.json` for
restoration verification. No paid API calls or GitHub pushes were made during rollback.
