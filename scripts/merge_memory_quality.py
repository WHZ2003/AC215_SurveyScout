"""Blind report audit for the merged memory experiment, sharing its hard usage ledger."""
# ruff: noqa: E402

import argparse
import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path

from api_cost_quality import RUBRIC, QualityAudit, sample_claims, save
from merge_memory_benchmark import ROOT, Meter, totals

from api.memory import evidence
from api.runs import make_llm
from api.settings import Settings


async def main(output: Path) -> None:
    """Audit each report once without showing the judge the mode or performance numbers."""
    llm = make_llm(Settings.from_env())
    meter = Meter(llm, output)
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    paths = [p for p in output.glob("r*/*/run.json") if p.parent.name != "seed"]
    paths.sort(key=lambda p: hashlib.sha256(str(p.relative_to(output)).encode()).hexdigest())
    for path in paths:
        sample = str(path.parent.relative_to(output)).replace("\\", "/")
        target = output / "quality" / sample / "audit.json"
        if target.exists():
            continue
        meter.sample, meter.events = "quality/" + sample, []
        if (output / meter.sample / "telemetry.json").exists():
            raise RuntimeError(f"Interrupted audit {sample}; inspect before retrying")
        run = json.loads(path.read_text(encoding="utf-8"))
        if not run.get("report"):
            save(target, {"sample": sample, "status": "no_report"})
            continue
        paper_ids = {c["arxiv_id"] for c in run["cards"]}
        with sqlite3.connect(path.parent / "memory.sqlite") as db:
            sources = [json.loads(row[0]) for row in db.execute("select value from review_sources")]
        abstracts = {
            s["ref"]["paper_id"]: s["text"]
            for s in sources
            if s["ref"]["source_type"] == "abstract" and s["ref"]["paper_id"] in paper_ids
        }
        if manifest:
            # Both arms' judges see the same candidate evidence, including rejected papers,
            # so omissions can affect coverage instead of disappearing from the rubric.
            topic = path.parent.parent.name.split("-", 1)[1]
            abstracts = {
                pid: evidence(pid, manifest["entries"][pid])[1]
                for pid in manifest["candidates"][topic]
            }
        claims = sample_claims(run)
        payload = {
            "question": run["config"]["question"],
            "report": run["report"]["sections"],
            "claims_to_assess": claims,
            "original_abstracts": abstracts,
        }
        audit, error = None, None
        try:
            audit = await llm.parse(RUBRIC, json.dumps(payload), QualityAudit)
        except Exception as exception:
            error = f"{type(exception).__name__}: {exception}"
        checked = []
        if audit:
            for claim in audit.claims:
                checks = [
                    {
                        "paper_id": q.paper_id,
                        "quote": q.quote,
                        "literal_match": q.quote in abstracts.get(q.paper_id, ""),
                    }
                    for q in claim.quotes
                ]
                checked.append(
                    {
                        "claim_id": claim.claim_id,
                        "label": claim.support,
                        "checks": checks,
                        "support_with_valid_quote": claim.support == "supported"
                        and bool(checks)
                        and all(q["literal_match"] for q in checks),
                    }
                )
        ids = [c.claim_id for c in audit.claims] if audit else []
        valid_ids = sorted(ids) == sorted(c["claim_id"] for c in claims)
        record = {
            "sample": sample,
            "status": "done" if audit and valid_ids else "invalid_judge_output",
            "error": error,
            "model": llm.name,
            "rubric": RUBRIC,
            "input": payload,
            "assessment": audit.model_dump() if audit else None,
            "claim_id_coverage_valid": valid_ids,
            "quote_validation": checked,
            "usage": totals(meter.events),
            "limitation": "Same-model abstract-only audit; not independent human quality labels.",
        }
        save(target, record)
        print(
            json.dumps(
                {"sample": sample, "status": record["status"], "assessment": record["assessment"]}
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT.parent / f"{ROOT.name}_private/results/merge-memory-20261112",
    )
    asyncio.run(main(parser.parse_args().output.resolve()))
