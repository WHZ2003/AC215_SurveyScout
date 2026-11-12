"""Summarize matched on/off runs, retaining failures and separate seed/judge costs."""

import argparse
import json
from pathlib import Path

from summarize_merge_memory import aggregate, quality_stats, read


def main(output: Path) -> None:
    """Keep performance and quality comparisons restricted to matching complete pairs."""
    protocol = read(output / "protocol.json")
    metrics = [read(p) for p in sorted(output.glob("r*/*/metrics.json"))]
    seeds = [r for r in metrics if r["sample"].endswith("/seed")]
    rows = [r for r in metrics if not r["sample"].endswith("/seed")]
    audits = {
        a["sample"]: a for p in sorted(output.glob("quality/r*/*/audit.json")) for a in [read(p)]
    }
    blocks: dict[str, dict] = {}
    for row in rows:
        blocks.setdefault(row["sample"].split("/")[0], {})[row["mode"]] = row
    complete = {
        name: arms
        for name, arms in blocks.items()
        if set(arms) == {"off", "improved"} and all(r["status"] == "done" for r in arms.values())
    }
    quality_pairs = {
        name: arms
        for name, arms in complete.items()
        if all(audits.get(r["sample"], {}).get("status") == "done" for r in arms.values())
    }
    paired = {
        mode: aggregate([arms[mode] for arms in complete.values()]) for mode in ("off", "improved")
    }
    quality = {
        mode: quality_stats([audits[arms[mode]["sample"]] for arms in quality_pairs.values()])
        for mode in paired
    }
    changes = {}
    for key in ("elapsed_seconds", "input_tokens", "output_tokens", "attempts"):
        off = paired["off"][key]
        changes[key] = 100 * (paired["improved"][key] / off - 1) if off else None
    pairs = []
    for name, arms in complete.items():
        entry = {"block": name}
        for mode, row in arms.items():
            audit = audits.get(row["sample"], {})
            entry[mode] = {
                **{k: row[k] for k in ("elapsed_seconds", "cards", "history_selections")},
                **row["usage"],
                "quality": {
                    k: audit.get("assessment", {}).get(k)
                    for k in ("relevance", "evidence_discipline", "coverage")
                }
                if audit.get("assessment")
                else None,
            }
        pairs.append(entry)
    totals = {"attempts": 0, "input_tokens": 0, "output_tokens": 0}
    for path in output.rglob("telemetry.json"):
        for event in read(path):
            totals["attempts"] += event["event"] == "started"
            if event["event"] == "finished":
                totals["input_tokens"] += event.get("usage", {}).get("prompt_tokens", 0)
                totals["output_tokens"] += event.get("usage", {}).get("completion_tokens", 0)
    result = {
        "commit": protocol["commit"],
        "model": protocol["model"],
        "library": protocol["library"],
        "transport": protocol["transport"],
        "seed_totals": aggregate(seeds),
        "all_followups": {
            mode: aggregate([r for r in rows if r["mode"] == mode]) for mode in paired
        },
        "complete_pairs": len(complete),
        "paired_totals": paired,
        "improved_vs_off_percent": changes,
        "quality_complete_pairs": len(quality_pairs),
        "paired_quality": quality,
        "pairs": pairs,
        "failures": [r for r in metrics if r["status"] != "done"],
        "usage_including_seeds_and_judges": totals,
        "budget": read(output / "budget.json"),
        "limitations": [
            "Small sample; stochastic plans and provider cache/latency vary.",
            "Same-model blinded abstract-only assessment, not independent human ratings.",
            "Runs use the deployed image and production MCP, with isolated SQLite checkpoints.",
            "Memory toggle affects retrieval, context representation and compaction together.",
            "Failed seeds skip both arms; all failures and consumed tokens remain recorded.",
            "Token counts measure usage, not billed currency; cache hits are separate.",
        ],
    }
    if protocol.get("manifest_hash"):
        result["manifest_hash"] = protocol["manifest_hash"]
        result["all_candidates_screened"] = all(r.get("all_candidates_screened") for r in rows)
        result["limitations"] = [
            "Fixed candidates, order, abstracts and subtopics; planning/retrieval excluded.",
            "Production screening/carding/synthesis with a full-batch experiment scheduler.",
            "Same-model blinded abstract-only assessment against identical candidate evidence.",
            "Small sample; model outputs and provider cache/latency vary.",
            "Historical selection counts must be checked before attributing differences to memory.",
            "Shared budget includes the separately archived pilot; paired metrics exclude it.",
            "Token counts measure usage, not billed currency.",
        ]
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    main(parser.parse_args().output)
