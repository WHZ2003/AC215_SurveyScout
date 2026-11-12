"""Replay the actual failed adjudicator context in new runs, then resume in a new process."""
# ruff: noqa: ANN001, ANN201, ANN202, D103

import argparse
import asyncio
import json

from planner_scope_followup import (
    OUT,
    ROOT,
    Harness,
    LLMDecider,
    Meter,
    NoTools,
    RunConfig,
    RunState,
    Settings,
    Storage,
    make_llm,
    save,
    usage,
)

from api.harness.context import ContextBundle
from api.harness.scope import ScopedBatchAdjudication


async def run(cap, resume=False):
    folder = OUT / "reliability" / f"replay-{cap}"
    result_path = folder / ("resume.json" if resume else "result.json")
    if result_path.exists():
        return
    if not resume and folder.exists():
        raise RuntimeError("Interrupted diagnostic exists; inspect rather than overwrite")
    folder.mkdir(parents=True, exist_ok=True)
    old = ROOT.parent / f"{ROOT.name}_private/results/planner-scope-skills-20261111/full-long-D-4"
    calls = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(old.glob("call-*.json"))]
    original = next(c for c in calls if c["schema"] == "ScopedBatchAdjudication")
    store = Storage("sqlite:///" + str(folder / "memory.sqlite"))
    state = (
        store.get(f"replay-{cap}")
        if resume
        else RunState(
            run_id=f"replay-{cap}",
            config=RunConfig(
                question="Which benchmarks measure retrieval accuracy as "
                "language-model context length grows?",
                max_api_attempts=2,
                input_token_budget=24000,
                memory_mode="off",
            ),
            output_policy="bounded-v2",
        )
    )
    llm = make_llm(Settings.from_env())
    llm.max_attempts, llm.output_tokens = 2, cap
    meter_folder = folder / "resume-telemetry" if resume else folder
    meter_folder.mkdir(exist_ok=True)
    meter = Meter(llm, meter_folder, "reliability")
    h = Harness(state, NoTools(), llm, LLMDecider(llm), store)
    operation = "original-failed-adjudicator"
    if not resume:
        context_id = f"replay-context-{cap}"
        messages = [
            {"role": "system", "content": original["instructions"]},
            {"role": "user", "content": original["prompt"]},
        ]
        bundle = ContextBundle(
            role="relevance",
            messages=messages,
            state_version=0,
            estimated_tokens=sum(len(m["content"].encode()) + 32 for m in messages),
            input_token_budget=24000,
        )
        store.put_artifact(context_id, bundle.model_dump())
        state.operation_attempts[h.key(operation + ":0")] = {"context_id": context_id}
        h.save()
    before = state.budget.api_attempts
    try:
        answer = await h.ask_for("relevance", operation)(
            original["instructions"], original["prompt"], ScopedBatchAdjudication
        )
        state.status = "done"
        save(folder / "answer.json", answer.model_dump())
    except Exception as error:
        state.status = "failed"
        state.error = str(error)[:500]
    h.save()
    save(
        result_path,
        {
            "state": state.model_dump(mode="json"),
            "attempts_before": before,
            "attempts_after": state.budget.api_attempts,
            "requests_this_process": len([e for e in meter.events if e["event"] == "started"]),
            "source": str(old.relative_to(ROOT)),
            "output_cap": cap,
            "cost": usage(meter.events),
        },
    )
    save(
        folder / ("resume-artifacts.json" if resume else "artifacts.json"),
        {
            i: store.artifact(i)
            for op in state.operation_attempts.values()
            for i in op.get("artifacts", [])
        },
    )
    print(
        json.dumps(
            {
                "cap": cap,
                "resume": resume,
                "status": state.status,
                "new_attempts": state.budget.api_attempts - before,
            }
        ),
        flush=True,
    )
    store.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()

    async def main():
        for cap in [2048, 4096]:
            await run(cap, args.resume)

    asyncio.run(main())
