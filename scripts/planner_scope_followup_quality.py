"""Offline lifecycle and quality summaries; separate fixed labels from exploratory evidence."""
# ruff: noqa: ANN001, ANN201, ANN202, D103

import json
import sqlite3
from collections import defaultdict

from planner_scope_followup import OUT, ROOT, save


def main():
    previous = json.loads(
        (
            ROOT.parent
            / f"{ROOT.name}_private/results/planner-scope-skills-20261111"
            / "provisional-abstract-labels.json"
        ).read_text(encoding="utf-8")
    )
    audits = {
        a["source_run"]: a
        for p in (OUT / "audit").glob("*/assessment.json")
        if (a := json.loads(p.read_text(encoding="utf-8")))
    }
    rows, evidence = [], {}
    totals = defaultdict(
        lambda: {
            "runs": 0,
            "done": 0,
            "nonempty": 0,
            "cards": 0,
            "screened": 0,
            "known_partial_screened": 0,
            "known_partial_not_accepted": 0,
            "known_irrelevant_screened": 0,
            "known_irrelevant_accepted": 0,
            "unlabelled_or_ambiguous": 0,
            "accepted_without_card": 0,
            "audit_relevance": [],
            "audit_coverage": [],
            "supported_literal_claims": 0,
            "claims": 0,
        }
    )
    for p in sorted((OUT / "full").glob("*/result.json")):
        run = json.loads(p.read_text(encoding="utf-8"))
        _, case, arm, repeat = p.parent.name.split("-")
        group = totals[arm]
        group["runs"] += 1
        group["done"] += run["status"] == "done"
        group["nonempty"] += bool(run["cards"])
        cards = {c["arxiv_id"] for c in run["cards"]}
        accepted = {json.loads(k)[1] for k, d in run["decisions"].items() if d["include"]}
        screened = {json.loads(k)[1] for k in run["decisions"]}
        cited = {c for s in (run.get("report") or {}).get("sections", []) for c in s["citations"]}
        db = sqlite3.connect(
            "file:" + str((p.parent / "memory.sqlite").resolve()) + "?mode=ro", uri=True
        )
        retrieved = set()
        for _, value in db.execute("select id,value from review_artifacts"):
            value = json.loads(value)
            if isinstance(value, list):
                retrieved.update(
                    v["arxiv_id"] for v in value if isinstance(v, dict) and "arxiv_id" in v
                )
        sources = {}
        for _, pid, value in db.execute("select id,paper,value from review_sources"):
            value = json.loads(value)
            if value.get("ref", {}).get("source_type") == "snippet":
                sources.setdefault(pid, []).append(value)
                evidence.setdefault(pid, {})[value["ref"]["content_hash"]] = value["text"]
        db.close()
        labels = {}
        for pid in screened:
            label = previous["labels"].get(pid, {}).get("label", "unlabelled")
            # Multi-modal question changes applicability: do not reuse negative labels beyond
            # the verified medical object/task counterexample without a fresh review.
            if case == "multimodal" and label == "irrelevant" and pid != "2501.00619":
                label = "unlabelled"
            labels[pid] = label
            group["known_partial_screened"] += label == "partial"
            group["known_partial_not_accepted"] += label == "partial" and pid not in accepted
            group["known_irrelevant_screened"] += label == "irrelevant"
            group["known_irrelevant_accepted"] += label == "irrelevant" and pid in accepted
            group["unlabelled_or_ambiguous"] += label not in {"partial", "irrelevant"}
        group["cards"] += len(cards)
        group["screened"] += len(screened)
        group["accepted_without_card"] += len(accepted - cards)
        audit = audits.get(p.parent.name, {})
        if audit.get("status") == "done":
            group["audit_relevance"].append(audit["assessment"]["relevance"])
            group["audit_coverage"].append(sum(c["score"] for c in audit["assessment"]["coverage"]))
            group["claims"] += len(audit["quote_checks"])
            group["supported_literal_claims"] += sum(
                c["label"] == "supported" and c["quotes_literal"] for c in audit["quote_checks"]
            )
        elif audit.get("status") in {"empty_evidence", "no_report"}:
            group["audit_coverage"].append(0)
        rows.append(
            {
                "run": p.parent.name,
                "status": run["status"],
                "error": run["error"],
                "retrieved": sorted(retrieved),
                "screened": sorted(screened),
                "accepted": sorted(accepted),
                "cards": sorted(cards),
                "cited": sorted(cited),
                "accepted_without_card": sorted(accepted - cards),
                "citations_within_cards": cited <= cards,
                "labels": labels,
                "scope_statuses": {pid: s["status"] for pid, s in run["scope_results"].items()},
                "diagnostics": run["screening_diagnostics"],
                "sources": sources,
                "audit_status": audit.get("status"),
                "audit": audit.get("assessment"),
            }
        )
    save(OUT / "full-lifecycle.json", rows)
    save(
        OUT / "full-quality.json",
        {
            "method": "Report assessments are blinded model-assisted abstract checks. "
            "Candidate labels reused from previous nonblind assistant abstract review, "
            "not human gold or exact-snippet gold. Unknowns excluded from binary denominators; "
            "multimodal negative labels not reused except medical control. "
            "No full-corpus recall claim.",
            "groups": dict(totals),
        },
    )
    save(OUT / "screened-evidence.json", evidence)
    print(json.dumps(dict(totals), indent=2))


if __name__ == "__main__":
    main()
