"""Resume copies of failed primary checkpoints; preserve original results and databases."""
# ruff: noqa: ANN001, ANN201, ANN202, D103

import asyncio
import json
import os
import sqlite3

from planner_scope_followup import (
    OUT,
    Harness,
    LLMDecider,
    Meter,
    Settings,
    Storage,
    make_llm,
    save,
    usage,
)


async def main():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    from mcp_server.library import Library
    from mcp_server.settings import Settings as LibrarySettings

    for path in sorted((OUT / "full").glob("*/result.json")):
        original = json.loads(path.read_text(encoding="utf-8"))
        if original["status"] != "failed":
            continue
        folder = OUT / "recovery" / path.parent.name
        if (folder / "recovery.json").exists():
            continue
        if folder.exists():
            raise RuntimeError("Interrupted recovery exists; inspect before rerunning")
        folder.mkdir(parents=True)
        source = sqlite3.connect(
            "file:" + str((path.parent / "memory.sqlite").resolve()) + "?mode=ro", uri=True
        )
        destination = sqlite3.connect(folder / "memory.sqlite")
        source.backup(destination)
        source.close()
        destination.close()
        store = Storage("sqlite:///" + str(folder / "memory.sqlite"))
        state = store.get(original["run_id"])
        before = state.model_dump(mode="json")
        llm = make_llm(Settings.from_env())
        llm.max_attempts, llm.output_tokens = 2, 4096
        meter = Meter(llm, folder, "reliability")
        library = Library.from_settings(LibrarySettings.from_env())

        class Tools:
            async def call(self, name, arguments, saved_library=library):
                return {
                    "library_stats": saved_library.stats,
                    "search_papers": saved_library.retrieve,
                    "read_paper": saved_library.read_paper,
                    "grep_papers": saved_library.grep,
                    "get_neighbors": saved_library.neighbors,
                }[name](**arguments)

        state = await Harness(state, Tools(), llm, LLMDecider(llm), store).run()
        save(
            folder / "recovery.json",
            {
                "status": state.status,
                "error": state.error,
                "plan_unchanged": state.plan_result == before["plan_result"],
                "skill_unchanged": state.skill_snapshot == before["skill_snapshot"],
                "completed_operations_retained": set(before["completed_steps"])
                <= set(state.completed_steps),
                "attempts_before": before["budget"]["api_attempts"],
                "attempts_after": state.budget.api_attempts,
                "new_requests": sum(e["event"] == "started" for e in meter.events),
                "cost": usage(meter.events),
            },
        )
        save(folder / "resumed-state.json", state.model_dump(mode="json"))
        print(
            json.dumps(
                {
                    "run": state.run_id,
                    "status": state.status,
                    "new_requests": state.budget.api_attempts - before["budget"]["api_attempts"],
                }
            ),
            flush=True,
        )
        store.engine.dispose()
        library.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
