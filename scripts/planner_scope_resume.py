"""Resume the bounded real-provider failure without replacing its primary experiment result."""

import asyncio
import os

from planner_scope_experiment import (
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


async def main() -> None:
    """Reuse the persisted plan, skill snapshot, completed searches and screening outputs."""
    from mcp_server.library import Library
    from mcp_server.settings import Settings as LibrarySettings

    name = "full-long-D-4-resume"
    output = OUT / name
    if (output / "result.json").exists():
        return
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    store = Storage("sqlite:///" + str(OUT / "full-long-D-4/memory.sqlite"))
    state = store.get("full-long-D-4")
    before = state.model_dump(mode="json")
    llm = make_llm(Settings.from_env())
    llm.max_attempts, llm.output_tokens = 2, 4096
    meter = Meter(llm, name)
    library = Library.from_settings(LibrarySettings.from_env())

    class LocalTools:
        async def call(self, name: str, arguments: dict) -> object:
            return {
                "library_stats": library.stats,
                "search_papers": library.retrieve,
                "read_paper": library.read_paper,
                "grep_papers": library.grep,
                "get_neighbors": library.neighbors,
            }[name](**arguments)

    state = await Harness(state, LocalTools(), llm, LLMDecider(llm), store).run()
    save(output / "result.json", state.model_dump(mode="json"))
    save(output / "cost.json", usage(meter.events))
    save(
        output / "recovery.json",
        {
            "status": state.status,
            "error": state.error,
            "plan_unchanged": state.plan_result == before["plan_result"],
            "skill_unchanged": state.skill_snapshot == before["skill_snapshot"],
            "planner_calls_on_resume": sum(
                e["event"] == "started" and "PlanDraft" in e["schema"] for e in meter.events
            ),
            "completed_operations_retained": set(before["completed_steps"]).issubset(
                state.completed_steps
            ),
            "attempts_before": before["budget"]["api_attempts"],
            "attempts_after": state.budget.api_attempts,
        },
    )
    print(state.status, usage(meter.events), flush=True)
    store.engine.dispose()
    library.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
