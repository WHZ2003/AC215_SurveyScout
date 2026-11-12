"""Final live maintenance smoke test on persisted original evidence; no research replay."""

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/api-service"))


async def main() -> None:
    """Verify application and idempotent reuse with the configured model API."""
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    from api.harness.contracts import RunState
    from api.memory_maintenance import maintain
    from api.runs import make_llm
    from api.settings import Settings
    from api.storage import Storage

    folder = ROOT.parent / f"{ROOT.name}_private/results/issue4/live/improved-final"
    store = Storage("sqlite:///" + str(folder / "memory.sqlite"))
    state = RunState.model_validate_json((folder / "run-1.json").read_text(encoding="utf-8"))
    state.run_id = "maintenance-final-smoke"
    state.project_id = "maintenance-final-smoke"
    state.config.project_id = state.project_id
    state.config.maintenance_token_budget = 16000
    state.cards = state.cards[:1]
    state.events = [e for e in state.events if e.kind in {"search", "round", "stop", "lead"}][:2]
    if not store.get(state.run_id):
        store.create(state)
    model = make_llm(Settings.from_env())
    first = await maintain(state, store, model)
    second = await maintain(state, store, model)
    report = {
        "job": first,
        "repeated_status": second["status"],
        "idempotent": first.get("attempts") == second.get("attempts")
        and first.get("applied") == second.get("applied"),
        "memories": [m.model_dump(mode="json") for m in store.list_memories(state.project_id)],
        "report_status_unchanged": store.get(state.run_id).status == "done",
    }
    (ROOT.parent / f"{ROOT.name}_private/results/issue4/maintenance-final-live.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "status": first["status"],
                "error": first.get("error"),
                "attempts": first["attempts"],
                "applied": len(first.get("applied", [])),
                "idempotent": report["idempotent"],
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
