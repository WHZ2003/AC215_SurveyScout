"""Reproducible paid API comparison; source checkout is selected before any api import."""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    """Run two related questions on the identical current 1000-paper corpus."""
    parser = argparse.ArgumentParser()
    parser.add_argument("variant", choices=["baseline", "off", "improved"])
    parser.add_argument("--output-tag")
    args = parser.parse_args()
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    source = ROOT / ".local/issue4-baseline/source" if args.variant == "baseline" else ROOT
    for folder in [ROOT / "src/common", ROOT / "src/mcp-service", source / "src/api-service"]:
        sys.path.insert(0, str(folder))
    os.environ.update(
        DATA_DIR=str(ROOT / "data"),
        DATABASE_URL="sqlite:///" + str(ROOT / "data/library.sqlite"),
        CHROMA_HOST="",
        ANONYMIZED_TELEMETRY="False",
    )
    from api.harness.contracts import RunConfig, RunState
    from api.harness.relevance import LLMDecider
    from api.harness.workflow import Harness
    from api.runs import make_llm
    from api.settings import Settings
    from api.storage import Storage
    from mcp_server.library import Library
    from mcp_server.settings import Settings as LibrarySettings

    output = (
        ROOT.parent / f"{ROOT.name}_private/results/issue4/live" / (args.output_tag or args.variant)
    )
    output.mkdir(parents=True, exist_ok=True)
    store = Storage("sqlite:///" + str(output / "memory.sqlite"))
    library = Library.from_settings(LibrarySettings.from_env())
    llm = make_llm(Settings.from_env())
    if llm is None:
        raise ValueError("Live evaluation requires a configured provider")

    class LocalTools:
        """Exercise the production library functions without HTTP transport variability."""

        async def call(self, name: str, arguments: dict) -> object:
            methods = {
                "library_stats": library.stats,
                "search_papers": library.retrieve,
                "read_paper": library.read_paper,
                "grep_papers": library.grep,
                "filter_papers": library.filter_papers,
                "get_neighbors": library.neighbors,
                "list_communities": library.list_communities,
            }
            return methods[name](**arguments)

    async def evaluate() -> None:
        questions = [
            "How do long-context language models evaluate retrieval accuracy and context length?",
            "Which benchmarks measure retrieval accuracy as language-model context length grows?",
        ]
        records = []
        for number, question in enumerate(questions, 1):
            run_id = args.variant + "-" + str(number)
            saved = store.get(run_id)
            if saved and saved.status in {"done", "partial"}:
                state = saved
                seconds = None
            else:
                config = RunConfig(
                    question=question,
                    project_id="live-long-context",
                    max_rounds=1,
                    k_per_query=3,
                    max_cards=4,
                    max_llm_calls=20,
                    max_api_attempts=30,
                    input_token_budget=24000,
                    screen_batch=3,
                )
                values = dict(
                    run_id=run_id, project_id=config.project_id, config=config, coverage_version=2
                )
                if args.variant != "baseline":
                    config.memory_mode = args.variant
                    config.distillation_enabled = args.variant == "improved"
                    config.maintenance_token_budget = 24000
                    values["memory_policy"] = args.variant
                state = RunState(**values)
                if not saved:
                    store.create(state)
                start = time.monotonic()
                state = await Harness(state, LocalTools(), llm, LLMDecider(llm), store).run()
                seconds = time.monotonic() - start
            contexts = [store.artifact(i) for i in state.context_ids]
            (output / f"run-{number}.json").write_text(
                state.model_dump_json(indent=2), encoding="utf-8"
            )
            (output / f"contexts-{number}.json").write_text(
                json.dumps(contexts, indent=2), encoding="utf-8"
            )
            record = {
                "variant": args.variant,
                "question": question,
                "status": state.status,
                "error": state.error,
                "elapsed_seconds": seconds,
                "budget": state.budget.model_dump(),
                "cards": len(state.cards),
                "memory_selections": sum(len(c.get("memory_ids", [])) for c in contexts),
                "estimated_prompt_tokens": sum(c.get("estimated_tokens", 0) for c in contexts),
                "library": library.stats(),
                "provider": llm.provider,
                "model": llm.name,
            }
            if args.variant == "improved" and state.status == "done":
                from api.memory_maintenance import maintain

                record["maintenance"] = await maintain(state, store, llm)
            records.append(record)
            (output / "metrics.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
            print(
                json.dumps(
                    {
                        k: record[k]
                        for k in [
                            "variant",
                            "status",
                            "error",
                            "cards",
                            "budget",
                            "memory_selections",
                        ]
                    }
                ),
                flush=True,
            )
        store.engine.dispose()
        library.engine.dispose()

    asyncio.run(evaluate())


if __name__ == "__main__":
    main()
