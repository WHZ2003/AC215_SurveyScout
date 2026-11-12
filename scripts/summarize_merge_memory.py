"""Summarize measured memory ablations without dropping failed runs or estimating dollars."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import fmean

ROOT = Path(__file__).resolve().parents[1]
MODES = ("off", "legacy", "improved")


def read(path: Path) -> dict:
    """Load one UTF-8 result."""
    return json.loads(path.read_text(encoding="utf-8"))


def aggregate(rows: list[dict]) -> dict:
    """Count all attempted runs, with completed runs separately identified."""
    done = [r for r in rows if r["status"] == "done"]
    result = {
        "runs": len(rows),
        "completed": len(done),
        "completed_with_evidence": sum(r["cards"] > 0 for r in done),
        "evidence_gap_reports": sum(r["cards"] == 0 for r in done),
        "statuses": dict(Counter(r["status"] for r in rows)),
        "elapsed_seconds": sum(r["elapsed_seconds"] for r in rows),
        "mean_completed_seconds": fmean(r["elapsed_seconds"] for r in done) if done else None,
        "cards": sum(r["cards"] for r in rows),
        "citations": sum(r["citations"] for r in rows),
        "history_selections": sum(r["history_selections"] for r in rows),
        "invalid_citations": sum(len(r["invalid_citation_ids"]) for r in rows),
    }
    for key in (
        "attempts",
        "input_tokens",
        "output_tokens",
        "cache_hit_tokens",
        "cache_miss_tokens",
    ):
        result[key] = sum(r["usage"][key] for r in rows)
    return result


def quality_stats(audits: list[dict]) -> dict:
    """Keep missing/invalid audits visible, and label subjective scores separately."""
    valid = [a for a in audits if a["status"] == "done"]
    claims = [c for a in valid for c in a["quote_validation"]]
    return {
        "audits": len(audits),
        "valid_audits": len(valid),
        "claim_labels": dict(Counter(c["label"] for c in claims)),
        "sampled_claims": len(claims),
        "supported_with_literal_quote": sum(c["support_with_valid_quote"] for c in claims),
        "mean_scores": {
            k: fmean(a["assessment"][k] for a in valid) if valid else None
            for k in ("relevance", "evidence_discipline", "coverage")
        },
    }


def main(output: Path) -> None:
    """Publish compact measurements; keep raw prompts, outputs and databases local."""
    metrics = [read(p) for p in sorted(output.glob("r*/*/metrics.json"))]
    seed = [r for r in metrics if r["sample"].endswith("/seed")]
    rows = [r for r in metrics if not r["sample"].endswith("/seed")]
    quality = [read(p) for p in sorted(output.glob("quality/r*/*/audit.json"))]
    per_mode = {mode: aggregate([r for r in rows if r["mode"] == mode]) for mode in MODES}
    for mode, values in per_mode.items():
        history_roles = Counter()
        for row in [r for r in rows if r["mode"] == mode]:
            folder = output / row["sample"]
            seed_ids = {m["memory_id"] for m in read(folder / "seed-memories.json")}
            for context in read(folder / "contexts.json"):
                history_roles[context["role"]] += sum(
                    i in seed_ids for i in context.get("memory_ids", [])
                )
        values["history_selections_by_role"] = dict(history_roles)
        values["quality"] = quality_stats([a for a in quality if a["sample"].endswith("/" + mode)])
    blocks = {}
    for row in rows:
        blocks.setdefault(row["sample"].split("/")[0], {})[row["mode"]] = row
    paired = []
    for block, arms in blocks.items():
        if set(arms) == set(MODES) and all(r["status"] == "done" for r in arms.values()):
            entry = {"block": block}
            for key in ("input_tokens", "output_tokens", "attempts"):
                entry[key] = {mode: r["usage"][key] for mode, r in arms.items()}
            for key in ("elapsed_seconds", "cards", "citations", "history_selections"):
                entry[key] = {mode: r[key] for mode, r in arms.items()}
            paired.append(entry)
    paired_totals = {
        mode: aggregate(
            [arms[mode] for block, arms in blocks.items() if block in {p["block"] for p in paired}]
        )
        for mode in MODES
    }
    for mode, values in paired_totals.items():
        values["quality"] = quality_stats(
            [
                a
                for a in quality
                if a["sample"].endswith("/" + mode)
                and a["sample"].split("/")[0] in {p["block"] for p in paired}
            ]
        )
    pairwise = {}
    for comparator in ("off", "legacy"):
        common = [
            name
            for name, arms in blocks.items()
            if comparator in arms
            and "improved" in arms
            and arms[comparator]["status"] == arms["improved"]["status"] == "done"
        ]
        pairwise[comparator] = {
            "blocks": common,
            comparator: aggregate([blocks[name][comparator] for name in common]),
            "improved": aggregate([blocks[name]["improved"] for name in common]),
        }
    failures = Counter()
    total_usage = Counter()
    for path in output.rglob("telemetry.json"):
        for event in read(path):
            if event["event"] == "started":
                total_usage["attempts"] += 1
            if event["event"] == "finished":
                for key, value in event.get("usage", {}).items():
                    total_usage[key] += value
                if event["status"] != "ok":
                    failures[
                        (event["schema"], event["status"], event.get("validation_error", ""))
                    ] += 1
    protocol = read(output / "protocol.json")
    source_matches = all(
        hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == sha
        for p, sha in protocol["source_hashes"].items()
    )
    golden = {
        mode: {
            k: v
            for k, v in read(output / "golden" / f"{mode}.json").items()
            if k not in {"cases", "limitations"}
        }
        for mode in ("baseline", "off", "improved")
    }
    report = {
        "merge_commit": "d9153f0",
        "milestone3_commit": "75bdedc678bc30c29f98b3745fe4561695477c0e",
        "local_parent": "bc790ba36e6cdd60bec6b7c84df96d4072b3ff6f",
        "source_hashes_still_match": source_matches,
        "golden": golden,
        "seed_runs": seed,
        "seed_totals": aggregate(seed),
        "followup_per_mode": per_mode,
        "complete_triplets": paired,
        "complete_triplet_totals": paired_totals,
        "completed_pairwise_totals": pairwise,
        "all_provider_usage_including_seeds_and_audits": dict(total_usage),
        "provider_failures": [
            {"schema": schema, "status": status, "detail": detail, "count": count}
            for (schema, status, detail), count in failures.items()
        ],
        "budget": read(output / "budget.json"),
        "limitations": [
            "Synthetic golden cases are known regressions, not an independent benchmark.",
            "Live arms use the same merged code; legacy is not an end-to-end MS3 checkout.",
            "Small sample, independent stochastic plans and provider cache/latency variance.",
            "Failed seeds skip all three follow-ups in that block; they remain in seed accounting.",
            "A valid citation id does not establish factual support.",
            "Same-model blind audit uses abstracts only; it is not independent human assessment.",
            "Library tools run locally without MCP transport; no cloud deployment was measured.",
            "Golden prompt size is a byte-based upper estimate, not billed tokens.",
        ],
    }
    (output / "summary.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    fields = [
        "sample",
        "mode",
        "status",
        "elapsed_seconds",
        "cards",
        "citations",
        "history_selections",
        "attempts",
        "input_tokens",
        "output_tokens",
        "cache_hit_tokens",
        "cache_miss_tokens",
        "error",
    ]
    with (output / "per-run.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({**r, **r["usage"]} for r in metrics)
    print(
        json.dumps(
            {
                "seeds": aggregate(seed),
                "modes": per_mode,
                "complete_triplets": len(paired),
                "usage": dict(total_usage),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT.parent / f"{ROOT.name}_private/results/merge-memory-20261112",
    )
    main(parser.parse_args().output.resolve())
