"""Sequential, bounded follow-up experiments; never overwrite historical experiment cells."""
# ruff: noqa: E402, ANN001, ANN201, ANN202, ANN204, D101, D102, D103, D107

import argparse
import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime

import httpx
import planner_scope_experiment as prior
from api_cost_quality import save, usage

from api.harness.contracts import Paper, RunConfig, RunState
from api.harness.llm import DeepSeekLLM, attempt_observer, schema_instructions
from api.harness.relevance import LLMDecider
from api.harness.workflow import Harness
from api.runs import make_llm
from api.settings import Settings
from api.storage import Storage

ROOT = prior.ROOT
OUT = ROOT.parent / f"{ROOT.name}_private/results/planner-scope-followup-20261111-01"
LIMITS = {"fixed": 240, "planner": 120, "full": 600, "reliability": 40}
SOURCE_HASHES = {
    str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in (ROOT / "src/api-service/api").rglob("*.py")
}


def freeze_fixtures():
    """Freeze labels before experiments; reused paper templates are not independent gold."""
    target = OUT / "fixtures/candidates.json"
    if target.exists():
        return json.loads(target.read_text(encoding="utf-8"))
    topics, cases = prior.fixtures()
    cases[1]["label"] = "ambiguous"
    cases[3]["label"] = "direct"
    cases[6]["label"] = "direct"
    cases.append(
        {
            "paper": Paper(
                arxiv_id="control-chinese",
                title="长上下文检索指标",
                snippet="本文研究语言模型在长文档中的证据检索，使用精确匹配率与词元召回率衡量检索准确性，未比较不同上下文长度。",
                subtopic_id="s1",
                found_by="fixed",
            ).model_dump(),
            "label": "partial",
            "synthetic": True,
        }
    )
    data = {
        "label_author": "assistant provisional; no independent human review",
        "split_note": "long is development; chinese/multimodal held out from prompt tuning; "
        "shared paper templates, not independent papers",
        "topics": [t.model_dump() for t in topics],
        "questions": {},
        "rubric": {
            "direct": "direct task/accuracy/length evidence",
            "partial": "one necessary aspect with relevant object/task",
            "irrelevant": "different research object/task",
            "insufficient": "available evidence cannot decide",
            "ambiguous": "disputed scope; excluded from binary denominators",
        },
    }
    for key in ["long", "chinese", "multimodal"]:
        entries = []
        for c in cases:
            entry = json.loads(json.dumps(c))
            p = entry["paper"]
            entry.update(
                evidence_hash=hashlib.sha256(p["snippet"].encode()).hexdigest(),
                evidence=p["snippet"],
                reason=data["rubric"].get(entry["label"], "necessary aspect"),
                necessary_aspect="retrieval task, accuracy metric or length protocol"
                if entry["label"] in {"partial", "direct"}
                else "",
            )
            entries.append(entry)
        data["questions"][key] = {
            "question": prior.QUESTIONS[key],
            "explicit_constraints": {},
            "cases": entries,
        }
    save(target, data)
    return data


class Meter:
    """Conservative per-dispatch reservations shared by all sequential experiment stages."""

    def __init__(self, llm, folder, stage):
        self.llm, self.folder, self.stage = llm, folder, stage
        self.path = OUT / "budget-ledger.json"
        self.ledger = (
            json.loads(self.path.read_text())
            if self.path.exists()
            else {
                "attempts": 0,
                "charged_or_reserved_usd": 0.0,
                "max_attempts": 1000,
                "limit_usd": 3.0,
                "stages": {k: 0 for k in LIMITS},
            }
        )
        self.events = []
        self.parse = llm.parse
        llm.parse = self.call

    async def call(self, instructions, prompt, schema):
        parent = attempt_observer.get()
        suffix = schema_instructions(schema)
        complete = instructions if instructions.endswith(suffix) else instructions + suffix
        # Reserve correction overhead too; input bytes conservatively bound ordinary token use.
        bound = (
            (len(complete.encode()) + len(prompt.encode()) + 4096) * 0.3
            + self.llm.output_tokens * 1.2
        ) / 1e6
        call_id = len(list(self.folder.glob("call-*.json")))
        path = self.folder / f"call-{call_id:03}.json"
        save(
            path,
            {
                "instructions": instructions,
                "prompt": prompt,
                "schema": schema.__name__,
                "json_schema": schema.model_json_schema(),
                "reservation_per_attempt": bound,
            },
        )

        def observe(event):
            if event["event"] == "started":
                if (
                    self.ledger["attempts"] >= 1000
                    or self.ledger["charged_or_reserved_usd"] + bound > 3
                    or self.ledger["stages"][self.stage] >= LIMITS[self.stage]
                ):
                    raise RuntimeError("Experiment hard budget exhausted before dispatch")
                if parent:
                    parent(event)
                self.ledger["attempts"] += 1
                self.ledger["stages"][self.stage] += 1
                self.ledger["charged_or_reserved_usd"] += bound
            else:
                if event.get("usage"):
                    u = event["usage"]
                    hit = u.get("prompt_cache_hit_tokens", 0)
                    miss = u.get(
                        "prompt_cache_miss_tokens", max(0, u.get("prompt_tokens", 0) - hit)
                    )
                    self.ledger["charged_or_reserved_usd"] += (
                        hit * 0.006 + miss * 0.3 + u.get("completion_tokens", 0) * 1.2
                    ) / 1e6 - bound
            self.events.append(
                {
                    **event,
                    "schema": schema.__name__,
                    "call_id": call_id,
                    "at": datetime.now(UTC).isoformat(),
                    "case": self.folder.name,
                    "stage": self.stage,
                }
            )
            save(self.path, self.ledger)
            save(self.folder / "telemetry.json", self.events)
            if event["event"] != "started" and parent:
                parent(event)

        token = attempt_observer.set(observe)
        try:
            result = await self.parse(instructions, prompt, schema)
            doc = json.loads(path.read_text(encoding="utf-8"))
            save(path, {**doc, "result": result.model_dump(mode="json")})
            return result
        finally:
            attempt_observer.reset(token)


class NoTools:
    async def call(self, name, arguments):
        raise AssertionError("Fixed/planner experiment cannot retrieve")


async def run(mode, arm, repeat, case):
    name = f"{mode}-{case}-{arm}-{repeat}"
    folder = OUT / mode / name
    if (folder / "result.json").exists():
        print("reuse " + name, flush=True)
        return
    if folder.exists():
        raise RuntimeError("Incomplete cell exists; inspect before creating a new named cell")
    folder.mkdir(parents=True)
    llm = make_llm(Settings.from_env())
    if (
        not isinstance(llm, DeepSeekLLM)
        or llm.name != "deepseek-flash"
        or llm.base_url != "https://api.deepseek.com"
    ):
        raise ValueError("Use existing direct deepseek-flash only")
    llm.max_attempts, llm.output_tokens = 2, 4096
    meter = Meter(
        llm,
        folder,
        "fixed" if mode in {"plannedfixed", "renamedfixed", "yearfixed", "cjkfixed"} else mode,
    )

    async def capture(response):
        await response.aread()
        try:
            body = response.json()
        except ValueError:
            body = {}
        save(
            folder / f"response-{len(list(folder.glob('response-*.json'))):03}.json",
            {
                "status": response.status_code,
                "choices": [
                    {
                        "message": {"content": c.get("message", {}).get("content")},
                        "finish_reason": c.get("finish_reason"),
                    }
                    for c in body.get("choices", [])
                ],
                "usage": body.get("usage"),
            },
        )

    llm._client = httpx.AsyncClient(event_hooks={"response": [capture]})
    store = Storage("sqlite:///" + str(folder / "memory.sqlite"))
    config = {**prior.CONFIG, "max_api_attempts": 20}
    if mode == "yearfixed":
        config["year_max"] = 2024
    state = RunState(
        run_id=name,
        project_id=name,
        config=RunConfig(question=prior.QUESTIONS[case], **config),
        research_policy="scope-v1"
        if mode == "fixed"
        else "constrained-v1"
        if arm in {"C0", "R2", "R2b"}
        else "expansion-v1",
        scope_revision="v1.3"
        if arm == "U"
        else "v2"
        if arm == "R1"
        else "v3"
        if arm == "R1b"
        else "v1",
        planning_revision="v2.1"
        if arm == "R2b"
        else "compact-v2.1"
        if arm == "R3b"
        else "v2"
        if arm == "R2"
        else "compact-v2"
        if arm == "R3"
        else "v1",
        output_policy="bounded-v2" if mode == "full" else "legacy",
        coverage_version=2,
        memory_policy="off",
    )
    fixture = freeze_fixtures()
    save(
        folder / "settings.json",
        {
            "config": state.config.model_dump(),
            "policy": state.research_policy,
            "scope_revision": state.scope_revision,
            "planning_revision": state.planning_revision,
            "output_policy": state.output_policy,
            "model": llm.name,
            "output_cap": llm.output_tokens,
            "source_hashes": SOURCE_HASHES,
        },
    )
    library = None
    try:
        if mode == "full":
            from mcp_server.library import Library
            from mcp_server.settings import Settings as LibrarySettings

            os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
            library = Library.from_settings(LibrarySettings.from_env())

            class LocalTools:
                async def call(self, name, arguments):
                    return {
                        "library_stats": library.stats,
                        "search_papers": library.retrieve,
                        "read_paper": library.read_paper,
                        "grep_papers": library.grep,
                        "get_neighbors": library.neighbors,
                    }[name](**arguments)

            state = await Harness(state, LocalTools(), llm, LLMDecider(llm), store).run()
        else:
            harness = Harness(state, NoTools(), llm, LLMDecider(llm), store)
            if mode in {"fixed", "plannedfixed", "renamedfixed", "yearfixed", "cjkfixed"}:
                from api.harness.contracts import Subtopic

                state.subtopics = [Subtopic.model_validate(t) for t in fixture["topics"]]
                if mode == "renamedfixed":
                    for topic in state.subtopics:
                        topic.name = "Broad domain evaluation"
                if mode == "plannedfixed":
                    frozen = json.loads(
                        (
                            OUT / "planner" / f"planner-{case}-{arm}-{repeat}" / "result.json"
                        ).read_text(encoding="utf-8")
                    )
                    if frozen["status"] != "done":
                        raise ValueError("Cannot reuse failed planner cell")
                    state.subtopics = [Subtopic.model_validate(t) for t in frozen["subtopics"]]
                    state.plan_result = frozen["plan_result"]
                    state.question_expansion = frozen["question_expansion"]
                papers = [
                    Paper.model_validate(c["paper"])
                    for c in fixture["questions"]["long" if mode == "yearfixed" else case]["cases"]
                ]
                if mode == "yearfixed":
                    direct = next(p for p in papers if p.arxiv_id == "control-direct")
                    papers = [
                        direct.model_copy(
                            update={
                                "arxiv_id": f"year-{year}",
                                "year": year,
                                "snippet": f"Published in {year}. " + direct.snippet,
                            }
                        )
                        for year in [2024, 2025]
                    ]
                    save(folder / "fixed-fixtures.json", [p.model_dump() for p in papers])
                if mode == "cjkfixed":
                    papers = [
                        Paper(
                            arxiv_id="cjk-direct",
                            title="长上下文语言模型检索基准",
                            snippet="我们提出语言模型长上下文检索基准，比较四千、一万六千和六万四千词元的上下文长度，使用精确匹配率衡量目标文本的检索准确性。",
                            found_by="synthetic",
                            subtopic_id="s1",
                        )
                    ]
                    save(folder / "fixed-fixtures.json", [p.model_dump() for p in papers])
                for start in range(0, len(papers), 3):
                    await harness.screen_batch(state.subtopics[0], papers[start : start + 3])
            else:
                from api.harness import planner

                state.subtopics = await planner.plan_state(
                    state, harness.ask_for("planner", "plan")
                )
            state.status = "done"
    except Exception as error:
        state.status = "failed"
        save(folder / "failure.json", {"type": type(error).__name__, "message": str(error)[:500]})
    finally:
        store.save(state)
        save(folder / "result.json", state.model_dump(mode="json"))
        save(folder / "contexts.json", [store.artifact(i) for i in state.context_ids])
        save(
            folder / "attempt-artifacts.json",
            {
                i: store.artifact(i)
                for op in state.operation_attempts.values()
                for i in op.get("artifacts", [])
            },
        )
        save(folder / "cost.json", usage(meter.events))
        print(
            json.dumps(
                {
                    "run": name,
                    "status": state.status,
                    "calls": state.budget.api_attempts,
                    "cost": usage(meter.events)["estimated_usd_at_recorded_time"],
                }
            ),
            flush=True,
        )
        await llm._client.aclose()
        store.engine.dispose()
        if library:
            library.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode",
        choices=[
            "freeze",
            "fixed",
            "plannedfixed",
            "renamedfixed",
            "yearfixed",
            "cjkfixed",
            "planner",
            "full",
        ],
    )
    parser.add_argument("--arms", default="R0,R1")
    parser.add_argument("--cases", default="long,chinese,multimodal")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    freeze_fixtures()
    if args.mode != "freeze":

        async def main():
            for repeat in range(1, args.repeats + 1):
                arms = args.arms.split(",")
                for case in args.cases.split(","):
                    for arm in arms if repeat % 2 else arms[::-1]:
                        await run(args.mode, arm, repeat, case)

        asyncio.run(main())
