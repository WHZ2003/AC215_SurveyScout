"""Recover audit outputs rejected ONLY for explanation length, without changing their scores."""

import asyncio
import json

from planner_scope_audit import RUBRIC, Audit, Claim, Coverage, Quote
from planner_scope_experiment import OUT, Meter, Settings, make_llm, save
from pydantic import Field


class LongQuote(Quote):
    """Retain full exact spans rather than truncating them for analysis."""

    text: str = Field(max_length=2000)


class LongCoverage(Coverage):
    """Same scores and dimensions, with a larger commentary field."""

    reason: str = Field(max_length=2000)
    quotes: list[LongQuote] = Field(max_length=2)


class LongClaim(Claim):
    """Same claim support labels; only explanation length restrictions differ."""

    reason: str = Field(max_length=2000)
    quotes: list[LongQuote] = Field(max_length=2)


class LongAudit(Audit):
    """Keep every semantic constraint of the audit, relaxing only text length."""

    reason: str = Field(max_length=3000)
    coverage: list[LongCoverage] = Field(min_length=3, max_length=3)
    claims: list[LongClaim] = Field(max_length=5)


async def main() -> None:
    """Use the first raw valid output per run; never choose by score or arm."""
    results = []
    for path in sorted(OUT.glob("audit-*/assessment.json")):
        old = json.loads(path.read_text(encoding="utf-8"))
        if old.get("status") == "no_report":
            results.append(old)
            continue
        calls = sorted(path.parent.glob("call-*.json"))
        payload = json.loads(json.loads(calls[0].read_text(encoding="utf-8"))["prompt"])
        audit, source = None, None
        for raw in sorted(path.parent.glob("response-*.json")):
            body = json.loads(raw.read_text(encoding="utf-8"))
            try:
                audit = LongAudit.model_validate_json(body["choices"][0]["message"]["content"])
                source = str(raw.relative_to(OUT))
                break
            except (ValueError, KeyError, TypeError):
                continue
        if audit is None:
            name = "audit-length-recheck-" + path.parent.name.removeprefix("audit-")
            saved = OUT / name / "parsed.json"
            if saved.exists():
                audit = LongAudit.model_validate(json.loads(saved.read_text(encoding="utf-8")))
            else:
                if (OUT / name / "telemetry.json").exists():
                    raise RuntimeError("Do not overwrite interrupted recheck telemetry")
                llm = make_llm(Settings.from_env())
                llm.max_attempts, llm.output_tokens = 2, 4096
                Meter(llm, name)
                audit = await llm.parse(RUBRIC, json.dumps(payload, ensure_ascii=False), LongAudit)
                save(saved, audit.model_dump())
            source = str(saved.relative_to(OUT))
        sources = payload["original_abstracts"]
        results.append(
            {
                "source_run": old["source_run"],
                "raw_source": source,
                "method": "First valid raw output after relaxing text-length caps only; "
                "one paid supplement where no raw response was captured",
                "assessment": audit.model_dump(),
                "claim_ids_valid": sorted(c.claim_id for c in audit.claims)
                == sorted(c["claim_id"] for c in payload["claims_to_check"]),
                "dimension_ids_valid": sorted(c.aspect_id for c in audit.coverage)
                == ["accuracy", "benchmarks", "length"],
                "quotes": [
                    {
                        "claim_id": c.claim_id,
                        "label": c.label,
                        "literal": bool(c.quotes)
                        and all(q.text in sources.get(q.paper_id, "") for q in c.quotes),
                    }
                    for c in audit.claims
                ],
                "coverage_quotes": [
                    {
                        "aspect": c.aspect_id,
                        "score": c.score,
                        "literal": bool(c.quotes)
                        and all(q.text in sources.get(q.paper_id, "") for q in c.quotes),
                    }
                    for c in audit.coverage
                ],
                "original_audit_cost": old.get("cost"),
            }
        )
    save(OUT / "audit-reprocessed.json", results)
    print(
        json.dumps(
            [
                {
                    "run": r["source_run"],
                    "relevance": r.get("assessment", {}).get("relevance"),
                    "coverage": sum(
                        c["score"] for c in r.get("assessment", {}).get("coverage", [])
                    ),
                }
                for r in results
            ]
        ),
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
