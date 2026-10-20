"""Compare existing SQLite rows against a pre-integration backup without dumping their contents.

Run inside Docker with the backup and current data mounted read-only; new rows/tables are
allowed. The output records counts and preservation checks, never raw memory or credentials.
"""

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path


def snapshot(path: Path) -> dict[str, Counter]:
    """Read a consistent SQLite snapshot, retaining duplicates for multiset comparisons."""
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as connection:
        connection.execute("BEGIN")
        names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {
            name: Counter(
                # Only sqlite_master names; quote identifiers, never interpolate row values.
                connection.execute(
                    'SELECT * FROM "' + name.replace('"', '""') + '"'  # noqa: S608
                ).fetchall()
            )
            for (name,) in names
        }


def main() -> None:
    """Fail if any pre-existing row was removed or changed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    before, after = snapshot(args.before), snapshot(args.after)
    checks = {
        name: {
            "before_rows": sum(rows.values()),
            "after_rows": sum(after.get(name, {}).values()),
            "original_rows_preserved": not bool(rows - after.get(name, Counter())),
        }
        for name, rows in before.items()
    }
    result = {
        "result": "passed"
        if all(c["original_rows_preserved"] for c in checks.values())
        else "failed",
        "tables": checks,
        "added_tables": sorted(set(after) - set(before)),
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if result["result"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
