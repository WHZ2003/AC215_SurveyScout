"""Bounded, resumable ablation; credentials stay in the existing environment/.env."""
# ruff: noqa: E402 -- the existing environment/import-path bootstrap precedes API imports.

import argparse
import asyncio
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / f"{ROOT.name}_private/results/planner-scope-skills-20261111"
sys.path.insert(0, str(ROOT / "scripts"))
from api_cost_quality import configure, save, usage

configure("improved")
from api.harness.contracts import Paper, RunConfig, RunState, Subtopic
from api.harness.llm import DeepSeekLLM, T, attempt_observer, schema_instructions
from api.harness.relevance import LLMDecider
from api.harness.workflow import Harness, entry_fields
from api.runs import make_llm
from api.settings import Settings
from api.storage import Storage

QUESTION = "Which benchmarks measure retrieval accuracy as language-model context length grows?"
CONFIG = dict(
    max_rounds=1,
    k_per_query=3,
    max_cards=4,
    max_llm_calls=20,
    max_api_attempts=30,
    input_token_budget=24000,
    screen_batch=3,
    memory_mode="off",
    distillation_enabled=False,
)
POLICIES = {"A": "legacy", "B": "scope-v1", "C": "constrained-v1", "D": "expansion-v1"}
QUESTIONS = {
    "long": QUESTION,
    "multimodal": "Which benchmarks measure text and image retrieval accuracy as "
    "multimodal language-model context length grows?",
    "rag": "Compare RAG and long-context methods on cost and answer accuracy.",
    "narrow": "How is exact-match retrieval accuracy defined for needle-in-a-haystack tests?",
    "chinese": "哪些 benchmark 能衡量语言模型上下文变长时的检索准确率？",
    "nearby": "Which methods reduce memory consumption as language-model context length grows?",
    "year": "Compare retrieval accuracy benchmarks for long-context language models "
    "published before 2025.",
    "ambiguous": "How does context affect retrieval performance?",
}
FIXED_ASPECT_QUESTION = QUESTION


class Meter:
    """Reserve worst-case peak price BEFORE dispatch, including retries and unknown usage."""

    def __init__(self, llm: DeepSeekLLM, name: str) -> None:
        """Bind the shared sequential-worker budget ledger and original provider method."""
        self.llm, self.name, self.events = llm, name, []
        self.path = OUT / "budget-ledger.json"
        self.ledger = (
            json.loads(self.path.read_text())
            if self.path.exists()
            else {
                "attempts": 0,
                "charged_or_reserved_usd": 0.0,
                "limit_usd": 2.0,
                "max_attempts": 320,
            }
        )
        self.parse = llm.parse
        llm.parse = self.call

    async def call(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """Persist context, pre-dispatch reservations, output and per-attempt usage."""
        parent = attempt_observer.get()
        complete = (
            instructions
            if instructions.endswith(schema_instructions(schema))
            else instructions + schema_instructions(schema)
        )
        bound = (
            (len(complete.encode()) + len(prompt.encode()) + 128) * 0.3
            + self.llm.output_tokens * 1.2
        ) / 1e6
        call = len(list((OUT / self.name).glob("call-*.json")))
        callpath = OUT / self.name / f"call-{call:03d}.json"
        save(
            callpath,
            {
                "schema": schema.__name__,
                "instructions": instructions,
                "prompt": prompt,
                "max_cost_per_attempt_usd": bound,
            },
        )

        def observe(event: dict) -> None:
            if event["event"] == "started" and (
                self.ledger["attempts"] >= 320 or self.ledger["charged_or_reserved_usd"] + bound > 2
            ):
                raise RuntimeError("Experiment hard budget exhausted before dispatch")
            if parent:
                parent(event)
            if event["event"] == "started":
                self.ledger["attempts"] += 1
                self.ledger["charged_or_reserved_usd"] += bound
            elif event.get("usage"):
                u = event["usage"]
                peak = (
                    u.get("prompt_cache_hit_tokens", 0) * 0.006
                    + u.get("prompt_cache_miss_tokens", u.get("prompt_tokens", 0)) * 0.3
                    + u.get("completion_tokens", 0) * 1.2
                ) / 1e6
                self.ledger["charged_or_reserved_usd"] += peak - bound
            self.events.append(
                {
                    **event,
                    "schema": schema.__name__,
                    "at": datetime.now(UTC).isoformat(),
                    "case": self.name,
                }
            )
            save(self.path, self.ledger)
            save(OUT / self.name / "telemetry.json", self.events)

        token = attempt_observer.set(observe)
        try:
            result = await self.parse(instructions, prompt, schema)
            record = json.loads(callpath.read_text(encoding="utf-8"))
            save(callpath, {**record, "result": result.model_dump(mode="json")})
            return result
        finally:
            attempt_observer.reset(token)


def fixtures() -> tuple[list[Subtopic], list[dict]]:
    """Real regression plus clearly labeled synthetic boundary controls, never corpus additions."""
    old = json.loads(
        (
            ROOT.parent
            / f"{ROOT.name}_private/results/api-cost-quality-20261111"
            / "improved/long_context-2-run.json"
        ).read_text(encoding="utf-8")
    )
    topics = [
        Subtopic(id=s["id"], name=s["name"], description=s["description"]) for s in old["subtopics"]
    ]
    cases = []
    for pid in ["2501.00619", "2412.15204", "2412.15386"]:
        fields = entry_fields((ROOT / f"data/library/papers/{pid}.md").read_text(encoding="utf-8"))
        fields.pop("primary_category", None)
        cases.append(
            {
                "paper": Paper(
                    arxiv_id=pid, **fields, found_by="fixed", subtopic_id=topics[0].id
                ).model_dump(),
                "label": "irrelevant" if pid == "2501.00619" else "partial",
                "synthetic": False,
            }
        )
    for pid, title, snippet, label in [
        (
            "control-direct",
            "A benchmark of text retrieval across context lengths",
            "We introduce a language model retrieval benchmark. We measure exact match retrieval "
            "accuracy at context lengths of 4K, 16K, and 64K tokens on needle retrieval tasks.",
            "relevant",
        ),
        (
            "control-partial",
            "Accuracy metrics for long context retrieval evaluation",
            "We compare exact match and token recall for evidence retrieval by language models "
            "in long documents. These metrics quantify retrieval errors; "
            "no comparison of context lengths is reported.",
            "partial",
        ),
        (
            "control-unknown",
            "Context evaluation",
            "We introduce a new evaluation framework. "
            "Details of tasks and metrics are unavailable in this abstract.",
            "insufficient",
        ),
        (
            "control-multimodal",
            "Multimodal language model long context retrieval benchmark",
            "We evaluate text and image needle retrieval by multimodal language models. "
            "Retrieval accuracy is measured across context lengths from 4K to 64K tokens, "
            "with both text-only and interleaved image conditions.",
            "relevant",
        ),
    ]:
        cases.append(
            {
                "paper": Paper(
                    arxiv_id=pid,
                    title=title,
                    snippet=snippet,
                    found_by="fixed",
                    subtopic_id=topics[0].id,
                ).model_dump(),
                "label": label,
                "synthetic": True,
            }
        )
    return topics, cases


async def run(mode: str, arm: str, repeat: int, case: str = "long") -> None:
    """Execute one isolated cell, preserving failures instead of overwriting an interrupted run."""
    name = f"{mode}-{case}-{arm}-{repeat}"
    folder = OUT / name
    if (folder / "result.json").exists():
        print(f"reuse {name}", flush=True)
        return
    if (folder / "telemetry.json").exists():
        raise RuntimeError("Interrupted experiment: inspect ledger before a new named run")
    llm = make_llm(Settings.from_env())
    if (
        not isinstance(llm, DeepSeekLLM)
        or llm.name != "deepseek-flash"
        or llm.base_url != "https://api.deepseek.com"
    ):
        raise ValueError("Experiment requires existing direct deepseek-flash configuration")
    llm.max_attempts, llm.output_tokens = 2, 4096
    meter = Meter(llm, name)

    async def capture(response: httpx.Response) -> None:
        await response.aread()
        try:
            body = response.json()
        except ValueError:
            body = {}
        index = len(list(folder.glob("response-*.json")))
        save(
            folder / f"response-{index:03d}.json",
            {
                "status": response.status_code,
                "choices": body.get("choices"),
                "usage": body.get("usage"),
            },
        )

    llm._client = httpx.AsyncClient(event_hooks={"response": [capture]})
    store = Storage("sqlite:///" + str(folder / "memory.sqlite")) if folder.exists() else None
    folder.mkdir(parents=True, exist_ok=True)
    store = store or Storage("sqlite:///" + str(folder / "memory.sqlite"))
    topics, cases = fixtures()
    question = FIXED_ASPECT_QUESTION if case == "aspects" else QUESTIONS[case]
    if case == "aspects":
        topics = [
            Subtopic(
                id="s1",
                name="Retrieval benchmarks",
                description="Benchmarks or tasks measuring language-model retrieval",
            ),
            Subtopic(
                id="s2",
                name="Retrieval accuracy metrics",
                description="Definitions or validation of retrieval accuracy metrics for "
                "long-context language models; a length sweep is not required for this aspect",
            ),
            Subtopic(
                id="s3",
                name="Length protocols",
                description="Context-length settings and their relation to "
                "language-model retrieval accuracy",
            ),
        ]
    state = RunState(
        run_id=name,
        project_id=name,
        config=RunConfig(question=question, **CONFIG),
        research_policy=POLICIES[arm],
        coverage_version=2,
        memory_policy="off",
    )
    save(
        folder / "settings.json",
        {
            "config": state.config.model_dump(),
            "policy": state.research_policy,
            "model": llm.name,
            "output_cap": llm.output_tokens,
            "repeats": 2,
            "source_hashes": {
                str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (ROOT / "src/api-service/api").rglob("*.py")
            },
            "index": json.loads((ROOT / "data/processed/index.json").read_text()),
            "initial_memory": "empty; isolated SQLite per run",
            "fixed_fixtures": cases if mode == "fixed" else None,
        },
    )
    try:
        if mode == "fixed":
            state.subtopics = topics

            class NoTools:
                async def call(self, name: str, arguments: dict) -> object:
                    raise AssertionError("Fixed candidate experiment must not retrieve")

            harness = Harness(state, NoTools(), llm, LLMDecider(llm), store)
            papers = [Paper.model_validate(c["paper"]) for c in cases]
            for start in range(0, len(papers), 3):
                batch = papers[start : start + 3]
                if len(batch) == 1 and arm == "A":
                    p = batch[0]
                    judged = await harness.judge(topics, p, harness.snippet_ref(p))
                    for t in topics:
                        await harness.settle(t, p, harness.snippet_ref(p), *judged[t.id])
                else:
                    await harness.screen_batch(topics[0], batch)
            state.status = "done"
        elif mode == "planner":
            from api.harness import planner

            class NoTools:
                async def call(self, name: str, arguments: dict) -> object:
                    raise AssertionError("Planner test cannot retrieve")

            harness = Harness(state, NoTools(), llm, LLMDecider(llm), store)
            if arm == "D":
                from api.harness.skills.registry import pin_skill

                pin_skill(state)
                harness.save()
            state.subtopics = await planner.plan_state(state, harness.ask_for("planner", "plan"))
            state.status = "done"
        else:
            from mcp_server.library import Library
            from mcp_server.settings import Settings as LibrarySettings

            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"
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
            library.engine.dispose()
        save(folder / "result.json", state.model_dump(mode="json"))
        save(folder / "contexts.json", [store.artifact(i) for i in state.context_ids])
        save(folder / "cost.json", usage(meter.events))
        print(
            json.dumps(
                {
                    "run": name,
                    "status": state.status,
                    "accepted": sorted(
                        {json.loads(k)[1] for k, d in state.decisions.items() if d["include"]}
                    ),
                    "cost": usage(meter.events),
                }
            ),
            flush=True,
        )
    except Exception as error:
        save(
            folder / "failure.json",
            {
                "type": type(error).__name__,
                "state": state.model_dump(mode="json"),
                "cost": usage(meter.events),
            },
        )
        raise
    finally:
        await llm._client.aclose()
        store.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["fixed", "full", "planner"])
    parser.add_argument("--arms", default="AB")
    parser.add_argument("--case", default="long", choices=[*QUESTIONS, "aspects", "all"])
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--start", type=int, default=1)
    args = parser.parse_args()

    async def main() -> None:
        """Alternate arm order; keep workers sequential for the shared budget ledger."""
        for repeat in range(args.start, args.start + args.repeats):
            for arm in args.arms if repeat % 2 else args.arms[::-1]:
                for case in QUESTIONS if args.case == "all" else [args.case]:
                    await run(args.mode, arm, repeat, case)

    asyncio.run(main())
