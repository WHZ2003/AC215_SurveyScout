"""GCP memory ablation with frozen candidates, original abstracts and subtopics.

Reuses prior common seed reviews; never writes to production memory or the corpus.
Candidate sets are the union of papers seen by BOTH arms in ALL prior repeats,
without relevance-label selection. Planning and retrieval are controlled away.
"""
# ruff: noqa: E402

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from api_cost_quality import CASES, save
from merge_memory_benchmark import Meter, totals

from api.harness.contracts import Paper, RunConfig, RunState, Subtopic
from api.harness.relevance import LLMDecider
from api.harness.workflow import Harness, entry_fields
from api.library_client import MCPLibraryClient
from api.memory import canonical, digest
from api.runs import make_llm
from api.settings import Settings
from api.storage import Storage

CONFIG = dict(
    max_rounds=1,
    k_per_query=50,
    max_cards=100,
    max_llm_calls=30,
    max_api_attempts=40,
    input_token_budget=24000,
    screen_batch=6,
    distillation_enabled=False,
)


class FixedCandidateHarness(Harness):
    """Feed full unseen batches from the frozen queue; retain production screen/card logic."""

    async def screen_batch(self, sub: Subtopic, papers: list[Paper]) -> None:
        """Avoid sliding a mostly already-decided window across a large fixed pool."""
        queue = [Paper.model_validate(p) for p in self.state.pending.get("papers", [])]
        fresh = [
            p
            for p in (queue or papers)
            if any(
                canonical([t.id, p.arxiv_id]) not in self.state.decisions
                for t in self.state.subtopics
            )
        ]
        if fresh:
            await super().screen_batch(sub, fresh[: self.config.screen_batch])


class FrozenLibrary:
    """Identical ordered candidates and source text for every paired arm."""

    def __init__(self, manifest: dict, topic: str) -> None:
        """Bind the immutable snapshot and topic."""
        self.manifest, self.topic = manifest, topic

    async def call(self, name: str, arguments: dict) -> object:
        """Serve only frozen read operations."""
        if name == "library_stats":
            return self.manifest["library"]
        if name == "read_paper":
            return self.manifest["entries"][arguments["arxiv_id"]]
        if name == "search_papers":
            return [
                {"arxiv_id": pid, **entry_fields(self.manifest["entries"][pid])}
                for pid in self.manifest["candidates"][self.topic]
            ]
        raise ValueError(f"Unplanned tool in fixed experiment: {name}")


async def prepare(previous: Path, output: Path) -> dict:
    """Freeze before any paid requests; snapshot original library entries via MCP."""
    path = output / "manifest.json"
    if path.exists():
        return json.loads(path.read_text())
    manifest = {"candidates": {}, "plans": {}, "entries": {}, "seed_hashes": {}}
    for topic in CASES:
        runs = [
            json.loads(p.read_text())
            for p in previous.glob(f"r*-{topic}/*/run.json")
            if p.parent.name in {"off", "improved"}
        ]
        ids = {pid for run in runs for pid in run["seen"]}
        manifest["candidates"][topic] = sorted(ids, key=lambda pid: digest(topic + pid))
        if not ids or len(ids) > 50:
            raise ValueError(f"Candidate pool outside supported bounds: {topic}: {len(ids)}")
        original = json.loads((previous / f"r1-{topic}/off/run.json").read_text())
        manifest["plans"][topic] = {
            "subtopics": [
                {
                    key: sub[key]
                    for key in (
                        "id",
                        "name",
                        "description",
                        "answers_aspect",
                        "answer_goal",
                        "priority",
                    )
                }
                for sub in original["subtopics"]
            ],
            "question_expansion": original["question_expansion"],
        }
    async with MCPLibraryClient(os.environ["SURVEYSCOUT_BENCHMARK_MCP_URL"]) as client:
        manifest["library"] = await client.call("library_stats", {})
        ids = {pid for pool in manifest["candidates"].values() for pid in pool}
        # Memory validation may read seed sources outside the follow-up candidate pool.
        for seed_path in previous.glob("r*-*/seed/run.json"):
            seed = json.loads(seed_path.read_text())
            ids.update(c["arxiv_id"] for c in seed["cards"])
            db = seed_path.parent / "memory.sqlite"
            manifest["seed_hashes"][seed_path.parent.parent.name] = hashlib.sha256(
                db.read_bytes()
            ).hexdigest()
        for pid in sorted(ids):
            manifest["entries"][pid] = await client.call("read_paper", {"arxiv_id": pid})
    manifest["content_hash"] = digest(canonical(manifest))
    save(path, manifest)
    return manifest


async def main(args: argparse.Namespace) -> None:
    """Run the paired controlled experiment with an independent usage ledger."""
    output, previous = args.output.resolve(), args.previous.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = await prepare(previous, output)
    print("FROZEN_POOLS", {t: len(p) for t, p in manifest["candidates"].items()}, flush=True)
    if args.prepare_only:
        return
    llm = make_llm(Settings.from_env())
    if llm.provider != "deepseek" or llm.name != "deepseek-flash":
        raise ValueError("Expected deployed deepseek-flash provider")
    protocol = {
        "commit": os.environ.get("SURVEYSCOUT_BENCHMARK_COMMIT", "unrecorded"),
        "model": llm.name,
        "library": manifest["library"],
        "config": CONFIG,
        "transport": "frozen production MCP snapshot on GCP",
        "manifest_hash": manifest["content_hash"],
        "repeats": 2,
        "design": (
            "Fixed union candidates, order, complete abstracts and subtopics; reused common seeds; "
            "balanced arm order; full unseen screening batches. "
            "Planning/retrieval quality excluded."
        ),
    }
    old = output / "protocol.json"
    if old.exists() and json.loads(old.read_text()) != protocol:
        raise ValueError("Protocol changed; use a new directory")
    save(old, protocol)
    meter = Meter(llm, output)
    # A smaller hard cap than the previously approved experiment ceiling.
    meter.ledger.update(max_attempts=280, max_input_tokens=1_500_000, max_output_tokens=180_000)
    save(meter.path, meter.ledger)
    for repeat in range(1, 3):
        for ti, (topic, questions) in enumerate(CASES.items()):
            block = f"r{repeat}-{topic}"
            seed_folder = previous / block / "seed"
            seed_record = json.loads((seed_folder / "metrics.json").read_text())
            if seed_record["status"] != "done":
                raise ValueError("Incomplete seed")
            modes = ["off", "improved"] if (repeat + ti) % 2 else ["improved", "off"]
            for mode in modes:
                folder = output / block / mode
                if (folder / "metrics.json").exists():
                    continue
                if (folder / "memory.sqlite").exists():
                    raise RuntimeError(f"Interrupted sample; inspect before retry: {folder}")
                folder.mkdir(parents=True, exist_ok=True)
                shutil.copy2(seed_folder / "memory.sqlite", folder / "memory.sqlite")
                storage = Storage("sqlite:///" + str(folder / "memory.sqlite"))
                seed = storage.get(seed_record["run_id"])
                seed.memory_policy = mode
                seed.config.memory_mode = mode
                library = FrozenLibrary(manifest, topic)
                harness = Harness(seed, library, llm, LLMDecider(llm), storage)
                for card in seed.cards:
                    harness.record_finding(card)
                plan = manifest["plans"][topic]
                subs = [Subtopic(**s) for s in plan["subtopics"]]
                subs[0].queries = ["frozen-candidate-pool"]
                state = RunState(
                    run_id=digest(block + mode + manifest["content_hash"])[:12],
                    project_id=seed.project_id,
                    memory_policy=mode,
                    coverage_version=2,
                    config_version="memory-v2" if mode == "improved" else "memory-v1",
                    research_policy="expansion-v1",
                    scope_revision="v1.3",
                    output_policy="bounded-v2",
                    phase="search",
                    subtopics=subs,
                    question_expansion=plan["question_expansion"],
                    config=RunConfig(
                        question=questions[1],
                        project_id=seed.project_id,
                        memory_mode=mode,
                        **CONFIG,
                    ),
                    providers={"llm": llm.name, "llm_provider": llm.provider},
                )
                storage.create(state)
                meter.sample, meter.events = block + "/" + mode, []
                started = time.perf_counter()
                await FixedCandidateHarness(state, library, llm, LLMDecider(llm), storage).run()
                elapsed = time.perf_counter() - started
                contexts = [storage.artifact(i) for i in state.context_ids]
                memories = {m.memory_id: m for m in storage.list_memories(seed.project_id)}
                selections = [i for c in contexts for i in c.get("memory_ids", [])]
                history = [
                    i
                    for i in selections
                    if i in memories and memories[i].origin_run_id != state.run_id
                ]
                seen = set(state.scope_results)
                expected = set(manifest["candidates"][topic])
                record = {
                    "sample": meter.sample,
                    "mode": mode,
                    "run_id": state.run_id,
                    "status": state.status,
                    "error": state.error,
                    "elapsed_seconds": elapsed,
                    "budget": state.budget.model_dump(),
                    "cards": len(state.cards),
                    "history_selections": len(history),
                    "all_memory_selections": len(selections),
                    "usage": totals(meter.events),
                    "citations": len({p for s in state.sections for p in s.citations}),
                    "invalid_citation_ids": sorted(
                        {p for s in state.sections for p in s.citations}
                        - {c.arxiv_id for c in state.cards}
                    ),
                    "sections": len(state.sections),
                    "fixed_candidates": len(expected),
                    "screened_candidates": len(seen),
                    "all_candidates_screened": seen == expected,
                    "accepted_ids": sorted(c.arxiv_id for c in state.cards),
                }
                save(folder / "run.json", state.model_dump(mode="json"))
                save(folder / "contexts.json", contexts)
                save(folder / "metrics.json", record)
                storage.engine.dispose()
                print(json.dumps(record), flush=True)
                if state.status != "done" or seen != expected:
                    raise RuntimeError("Incomplete controlled sample; inspect before continuing")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    asyncio.run(main(parser.parse_args()))
