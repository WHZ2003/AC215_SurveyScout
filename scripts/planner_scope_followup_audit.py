"""Blinded, bounded, abstract-level report assessment; never used as human gold."""
# ruff: noqa: E402, ANN001, ANN201, ANN202, D103

import asyncio
import hashlib
import json
from typing import Literal

from api_cost_quality import sample_claims
from planner_scope_audit import DIMENSIONS, RUBRIC, abstracts
from planner_scope_followup import (
    OUT,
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
from pydantic import BaseModel, Field


class Quote(BaseModel):
    """An exact source span."""

    paper_id: str
    text: str = Field(max_length=1000)


class Coverage(BaseModel):
    """Coverage of original-question dimensions, independent of topic count."""

    aspect_id: Literal["benchmarks", "accuracy", "length"]
    score: int = Field(ge=0, le=2)
    reason: str = Field(max_length=1000)
    quotes: list[Quote] = Field(max_length=2)


class Claim(BaseModel):
    """Abstract-level support for a preselected claim."""

    claim_id: str
    label: Literal["supported", "partial", "unsupported", "insufficient"]
    reason: str = Field(max_length=1000)
    quotes: list[Quote] = Field(max_length=2)


class Assessment(BaseModel):
    """Compact assessment with locally checked source and item identities."""

    relevance: int = Field(ge=1, le=5)
    reason: str = Field(max_length=1000)
    coverage: list[Coverage] = Field(min_length=3, max_length=3)
    claims: list[Claim] = Field(max_length=3)


async def main():
    paths = sorted(
        (OUT / "full").glob("*/result.json"),
        key=lambda p: hashlib.sha256(p.parent.name.encode()).hexdigest(),
    )
    for path in paths:
        blind_id = hashlib.sha256(path.parent.name.encode()).hexdigest()[:12]
        folder = OUT / "audit" / blind_id
        if (folder / "assessment.json").exists():
            continue
        if folder.exists():
            raise RuntimeError("Interrupted audit exists; not overwritten")
        run = json.loads(path.read_text(encoding="utf-8"))
        if not run.get("report"):
            save(
                folder / "assessment.json",
                {"source_run": path.parent.name, "status": "no_report", "delivery_coverage": 0},
            )
            continue
        if not run.get("cards"):
            save(
                folder / "assessment.json",
                {
                    "source_run": path.parent.name,
                    "status": "empty_evidence",
                    "delivery_coverage": 0,
                    "reason": "Completed gap report has no accepted source evidence; "
                    "no paid scoring needed",
                },
            )
            continue
        sources = abstracts(run)
        claims = sample_claims(run)[:3]
        payload = {
            "original_question": run["config"]["question"],
            "fixed_dimensions": DIMENSIONS,
            "report": run["report"]["sections"],
            "claims_to_check": claims,
            "original_abstracts": sources,
        }
        folder.mkdir(parents=True)
        llm = make_llm(Settings.from_env())
        llm.max_attempts, llm.output_tokens = 2, 4096
        meter = Meter(llm, folder, "reliability")
        store = Storage("sqlite:///" + str(folder / "memory.sqlite"))
        state = RunState(
            run_id=blind_id,
            config=RunConfig(
                question=run["config"]["question"],
                input_token_budget=24000,
                memory_mode="off",
                max_api_attempts=2,
            ),
            output_policy="bounded-v2",
        )
        harness = Harness(state, NoTools(), llm, LLMDecider(llm), store)
        result = {"source_run": path.parent.name, "input": payload}
        try:
            answer = await harness.ask_for("synthesizer", "audit")(
                RUBRIC + "\nUse short reasons and quotes. For multimodal questions, "
                "assess both text and image evidence.",
                json.dumps(payload, ensure_ascii=False),
                Assessment,
            )
            ids_ok = sorted(c.claim_id for c in answer.claims) == sorted(
                c["claim_id"] for c in claims
            )
            dims_ok = sorted(c.aspect_id for c in answer.coverage) == sorted(DIMENSIONS)
            result.update(
                status="done" if ids_ok and dims_ok else "invalid_ids",
                assessment=answer.model_dump(),
                quote_checks=[
                    {
                        "claim_id": c.claim_id,
                        "label": c.label,
                        "quotes_literal": bool(c.quotes)
                        and all(q.text in sources.get(q.paper_id, "") for q in c.quotes),
                    }
                    for c in answer.claims
                ],
                dimension_quote_checks=[
                    {
                        "aspect_id": c.aspect_id,
                        "score": c.score,
                        "quotes_literal": bool(c.quotes)
                        and all(q.text in sources.get(q.paper_id, "") for q in c.quotes),
                    }
                    for c in answer.coverage
                ],
            )
        except Exception as error:
            result.update(
                status="audit_failed", error_type=type(error).__name__, error=str(error)[:500]
            )
        result["cost"] = usage(meter.events)
        save(folder / "assessment.json", result)
        save(
            folder / "attempt-artifacts.json",
            {
                i: store.artifact(i)
                for op in state.operation_attempts.values()
                for i in op.get("artifacts", [])
            },
        )
        print(
            json.dumps(
                {"audit": blind_id, "status": result["status"], "calls": state.budget.api_attempts}
            ),
            flush=True,
        )
        store.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
