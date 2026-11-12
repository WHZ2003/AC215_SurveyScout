"""Paired memory ablation on merged production code, with common seed reviews.

No corpus mutation, model training or deployment. Each arm gets the SAME seed cards and
sources; the production memory policy determines how those findings are stored and recalled.
All other review policies are held at the API defaults. Raw reports/contexts stay local.
"""
# ruff: noqa: E402

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from api_cost_quality import CASES, configure, save

REMOTE_MCP = os.environ.get("SURVEYSCOUT_BENCHMARK_MCP_URL", "")
if not REMOTE_MCP:
    configure("improved")
from api.harness.contracts import RunConfig
from api.harness.llm import DeepSeekLLM, attempt_observer, schema_instructions
from api.harness.relevance import LLMDecider
from api.harness.workflow import Harness
from api.library_client import MCPLibraryClient
from api.runs import RunStore, make_llm
from api.settings import Settings
from api.storage import Storage

if not REMOTE_MCP:
    from mcp_server.library import Library
    from mcp_server.settings import Settings as LibrarySettings

CONFIG = dict(
    max_rounds=2,
    k_per_query=3,
    max_cards=6,
    max_llm_calls=24,
    max_api_attempts=36,
    input_token_budget=24000,
    screen_batch=3,
    distillation_enabled=False,
)
MODES = ["off", "legacy", "improved"]


def totals(events: list[dict]) -> dict:
    """Actual provider usage, without assuming a current price or an account charge."""
    usage = [e.get("usage", {}) for e in events if e["event"] == "finished"]
    return {
        "attempts": sum(e["event"] == "started" for e in events),
        "usage_records": sum(bool(u) for u in usage),
        "input_tokens": sum(u.get("prompt_tokens", 0) for u in usage),
        "output_tokens": sum(u.get("completion_tokens", 0) for u in usage),
        "cache_hit_tokens": sum(u.get("prompt_cache_hit_tokens", 0) for u in usage),
        "cache_miss_tokens": sum(
            u.get("prompt_cache_miss_tokens", u.get("prompt_tokens", 0)) for u in usage
        ),
    }


class Meter:
    """Persistent pre-dispatch attempt/token reservation, including unknown failed usage."""

    def __init__(self, llm: DeepSeekLLM, output: Path) -> None:
        """Bind one sequential experiment ledger and the current sample."""
        self.output = output
        self.path = output / "budget.json"
        self.ledger = (
            json.loads(self.path.read_text())
            if self.path.exists()
            else {
                "attempts": 0,
                "input_reserved_or_used": 0,
                "output_reserved_or_used": 0,
                "max_attempts": 600,
                "max_input_tokens": 4_000_000,
                "max_output_tokens": 500_000,
            }
        )
        self.events = []
        self.sample = "preflight"
        self.llm, self.original = llm, llm.parse
        llm.parse = self.parse

    async def parse(self, instructions: str, prompt: str, schema: type) -> object:
        """Wrap the real model without bypassing the workflow's own attempt observer."""
        parent = attempt_observer.get()
        # UTF-8 bytes conservatively bound tokens; allow bounded corrective feedback too.
        bound = len((instructions + prompt + schema_instructions(schema)).encode()) + 2048
        output_bound = self.llm.output_tokens
        pending = False

        def observe(event: dict) -> None:
            nonlocal pending
            if event["event"] == "started" and (
                self.ledger["attempts"] >= self.ledger["max_attempts"]
                or self.ledger["input_reserved_or_used"] + bound > self.ledger["max_input_tokens"]
                or self.ledger["output_reserved_or_used"] + output_bound
                > self.ledger["max_output_tokens"]
            ):
                raise RuntimeError("Experiment budget exhausted before dispatch")
            if parent:
                parent(event)
            if event["event"] == "started":
                self.ledger["attempts"] += 1
                self.ledger["input_reserved_or_used"] += bound
                self.ledger["output_reserved_or_used"] += output_bound
                pending = True
            elif pending and event.get("usage"):
                self.ledger["input_reserved_or_used"] += (
                    event["usage"].get("prompt_tokens", bound) - bound
                )
                self.ledger["output_reserved_or_used"] += (
                    event["usage"].get("completion_tokens", output_bound) - output_bound
                )
                pending = False
            self.events.append(
                {**event, "schema": schema.__name__, "at": datetime.now(UTC).isoformat()}
            )
            save(self.path, self.ledger)
            save(self.output / self.sample / "telemetry.json", self.events)

        token = attempt_observer.set(observe)
        try:
            return await self.original(instructions, prompt, schema)
        finally:
            attempt_observer.reset(token)


async def main(args: argparse.Namespace) -> None:
    """Run balanced follow-up comparisons after identical, separately charged seed reviews."""
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    llm = make_llm(Settings.from_env())
    if not isinstance(llm, DeepSeekLLM):
        raise ValueError("This experiment requires the existing configured DeepSeek provider")
    if llm.name != "deepseek-flash" or llm.base_url.rstrip("/") not in {
        "https://api.deepseek.com",
        "https://api.deepseek.com/v1",
    }:
        raise ValueError("This experiment requires direct DeepSeek deepseek-flash")
    library = None
    if REMOTE_MCP:
        async with MCPLibraryClient(REMOTE_MCP) as client:
            stats = await client.call("library_stats", {})
    else:
        library = Library.from_settings(LibrarySettings.from_env())
        stats = library.stats()
    hashes = {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for folder in [
            ROOT / "src/api-service/api",
            ROOT / "src/mcp-service/mcp_server",
            ROOT / "src/common/surveyscout_common",
        ]
        for p in folder.rglob("*.py")
    }
    protocol = {
        "questions": CASES,
        "repeats": args.repeats,
        "config": CONFIG,
        "model": llm.name,
        "provider": llm.provider,
        "modes": args.modes,
        "transport": "production MCP HTTP" if REMOTE_MCP else "in-process library",
        "model_endpoint": llm.base_url,
        "output_token_cap": llm.output_tokens,
        "commit": os.environ.get("SURVEYSCOUT_BENCHMARK_COMMIT", "unrecorded"),
        "library": stats,
        "source_hashes": hashes,
        "policies": {
            "research_policy": "expansion-v1",
            "scope_revision": "v1.3",
            "output_policy": "bounded-v2",
        },
        "design": (
            "Common real seed review per topic/repeat; identical cards/sources copied to each arm. "
            "Production record_finding creates each mode's memories. No maintenance "
            "calls. Follow-up order rotates; all samples retained, including failures."
        ),
        "limits": (
            "Small paired observational model experiment, abstract evidence only; not independent "
            "human quality labels. Legacy is the merged legacy memory policy, not all of MS3. "
            "Same-machine latency includes provider variance/cache effects."
        ),
    }
    previous = output / "protocol.json"
    if previous.exists() and json.loads(previous.read_text()) != protocol:
        raise ValueError("Protocol/source changed; choose a new output directory")
    save(previous, protocol)
    meter = Meter(llm, output)

    class LocalTools:
        """Production library reads, excluding transport variability."""

        async def __aenter__(self) -> "LocalTools":
            return self

        async def __aexit__(self, *args: object) -> None:
            pass

        async def call(self, name: str, arguments: dict) -> object:
            if library is None:
                raise RuntimeError("Local library is not configured")
            return {
                "library_stats": library.stats,
                "search_papers": library.retrieve,
                "read_paper": library.read_paper,
                "grep_papers": library.grep,
                "get_neighbors": library.neighbors,
                "filter_papers": library.filter_papers,
                "list_communities": library.list_communities,
            }[name](**arguments)

    def library_factory() -> MCPLibraryClient | LocalTools:
        return MCPLibraryClient(REMOTE_MCP) if REMOTE_MCP else LocalTools()

    async def run(sample: str, db: Path, question: str, mode: str, project: str) -> dict:
        target = output / sample / "metrics.json"
        if target.exists():
            return json.loads(target.read_text())
        if (output / sample / "telemetry.json").exists():
            raise RuntimeError(f"Interrupted sample {sample}; inspect before rerunning")
        meter.sample, meter.events = sample, []
        store = RunStore("sqlite:///" + str(db))
        started = time.perf_counter()
        state = store.start(
            RunConfig(question=question, project_id=project, memory_mode=mode, **CONFIG),
            {"llm": llm.name, "relevance": "llm:" + llm.name},
            library_factory,
            llm,
            LLMDecider(llm),
        )
        await asyncio.gather(*list(store._tasks))
        elapsed = time.perf_counter() - started
        state = store.get(state.run_id)
        contexts = [store.storage.artifact(i) for i in state.context_ids]
        save(output / sample / "run.json", state.model_dump(mode="json"))
        save(output / sample / "contexts.json", contexts)
        current_memories = {m.memory_id: m for m in store.storage.list_memories(project)}
        selections = [i for c in contexts for i in c.get("memory_ids", [])]
        history = [
            i
            for i in selections
            if i in current_memories and current_memories[i].origin_run_id != state.run_id
        ]
        citations = {
            i for s in (state.report.sections if state.report else []) for i in s.citations
        }
        record = {
            "sample": sample,
            "mode": mode,
            "run_id": state.run_id,
            "status": state.status,
            "error": state.error,
            "elapsed_seconds": elapsed,
            "budget": state.budget.model_dump(),
            "cards": len(state.cards),
            "citations": len(citations),
            "invalid_citation_ids": sorted(citations - {c.arxiv_id for c in state.cards}),
            "sections": len(state.report.sections) if state.report else 0,
            "history_selections": len(history),
            "all_memory_selections": len(selections),
            "scope_pass": sum(s.get("status") == "pass" for s in state.scope_results.values()),
            "usage": totals(meter.events),
        }
        save(target, record)
        await store.close()
        print(json.dumps(record), flush=True)
        return record

    records = []
    for repeat in range(args.repeats):
        for topic_index, (topic, questions) in enumerate(CASES.items()):
            project = f"memory-{topic}-{repeat}"
            prefix = f"r{repeat + 1}-{topic}"
            seed_dir = output / prefix / "seed"
            seed_dir.mkdir(parents=True, exist_ok=True)
            seed_db = seed_dir / "memory.sqlite"
            seed = await run(prefix + "/seed", seed_db, questions[0], "off", project)
            if seed["status"] != "done":
                save(output / prefix / "seed-failure.json", seed)
                continue
            offset = (repeat + topic_index) % len(args.modes)
            order = args.modes[offset:] + args.modes[:offset]
            for mode in order:
                folder = output / prefix / mode
                folder.mkdir(parents=True, exist_ok=True)
                db = folder / "memory.sqlite"
                if not db.exists():
                    shutil.copy2(seed_db, db)
                    storage = Storage("sqlite:///" + str(db))
                    seed_state = storage.get(seed["run_id"])
                    seed_state.memory_policy = mode
                    seed_state.config.memory_mode = mode
                    harness = Harness(seed_state, library_factory(), llm, LLMDecider(llm), storage)
                    for card in seed_state.cards:
                        harness.record_finding(card)
                    save(
                        folder / "seed-memories.json",
                        [m.model_dump(mode="json") for m in storage.list_memories(project)],
                    )
                    storage.engine.dispose()
                records.append(await run(prefix + "/" + mode, db, questions[1], mode, project))
                save(output / "metrics.json", records)
    if library is not None:
        library.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT.parent / f"{ROOT.name}_private/results/merge-memory-20261112",
    )
    parser.add_argument("--repeats", type=int, default=2, choices=[1, 2, 3])
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    asyncio.run(main(parser.parse_args()))
