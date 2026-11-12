"""Recompute staged costs, admission metrics and blinded audit summaries without API calls."""

import csv
import json
from collections import defaultdict
from pathlib import Path

from api_cost_quality import save, usage

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / f"{ROOT.name}_private/results/planner-scope-skills-20261111"
# Post-hoc, nonblind assistant abstract review. NOT independent human gold labels.
LABELS = {
    "2412.12075": (
        "ambiguous",
        "Video MLLM clue retrieval benchmark; original question does not specify modality",
    ),
    "2412.15204": (
        "ambiguous",
        "Long-context QA/reasoning benchmark and length settings; "
        "retrieval-specific measurement unclear",
    ),
    "2412.15386": (
        "partial",
        "Length and information-position protocols plus F1/recall in language-model evaluation",
    ),
    "2412.15605": (
        "insufficient",
        "CAG comparisons bypass retrieval; abstract does not establish accuracy-length benchmark",
    ),
    "2412.16926": ("irrelevant", "Many-shot ICL example selection, not retrieval evaluation"),
    "2412.17483": (
        "partial",
        "Long-context compression evaluated on synthetic recall; relevant task/failure evidence",
    ),
    "2412.17592": ("irrelevant", "Translation length effects, not retrieval accuracy"),
    "2412.18232": (
        "partial",
        "Language-model in-context retrieval with passage-length compression "
        "and measured retrieval success",
    ),
    "2412.18431": (
        "insufficient",
        "Multi-hop RAG retrieval benchmarks, but long-context LM connection not established",
    ),
    "2412.18537": (
        "irrelevant",
        "Knowledge-graph QA prompting, no long-context retrieval measurement",
    ),
    "2412.18811": (
        "insufficient",
        "Length extrapolation and general capability evaluation, retrieval task unspecified",
    ),
    "2412.18860": ("insufficient", "Context extension evaluated on unspecified benchmarks"),
    "2412.18914": ("irrelevant", "Long-range reasoning and token cost, no retrieval measurement"),
    "2412.19178": (
        "irrelevant",
        "Temporal video-text matching benchmark, no LM context growth evaluation",
    ),
    "2412.19482": ("irrelevant", "Legal dense QA ranking, no long-context LM evaluation"),
    "2412.20072": (
        "insufficient",
        "Hybrid-document extraction dataset, retrieval metric and context-length protocol unclear",
    ),
    "2412.20212": ("irrelevant", "Persian QA dataset, no long-context retrieval setting"),
    "2412.20657": ("irrelevant", "Whole-body grasping diffusion model"),
    "2412.20953": (
        "irrelevant",
        "Dense retriever SEO robustness, not language-model context growth",
    ),
    "2501.00073": ("irrelevant", "Positional representation hypothesis, no retrieval evaluation"),
    "2501.00332": (
        "insufficient",
        "RAG document filtering and answer accuracy, no context-growth benchmark",
    ),
    "2501.00513": (
        "ambiguous",
        "MLLM video retrieval metrics; possible partial modality interpretation, no context growth",
    ),
    "2501.00574": (
        "ambiguous",
        "Video MLLM long-context needle benchmark; must not be rejected merely for being video",
    ),
    "2501.00619": (
        "irrelevant",
        "Image segmentation, denoising and classification; no language-model retrieval evidence",
    ),
    "2501.00658": (
        "partial",
        "Associative recall accuracy of long-range tokens supports a necessary evaluation aspect",
    ),
    "2501.01880": (
        "partial",
        "LC versus retrieval strategies evaluated on QA benchmarks; partial evaluation evidence",
    ),
    "2501.05464": (
        "irrelevant",
        "Medical QA case generation; no long-context retrieval measurement",
    ),
}


def read(path: Path) -> dict:
    """Read an experiment artifact with its declared encoding."""
    return json.loads(path.read_text(encoding="utf-8"))


def ratio(numerator: int, denominator: int) -> float | None:
    """Undefined denominators remain null, never misleading zeros."""
    return numerator / denominator if denominator else None


def main() -> None:
    """Aggregate every charged attempt, including failed calibration and resume calls."""
    events, costs = [], []
    for path in sorted(OUT.glob("*/telemetry.json")):
        log = read(path)
        events.extend(log)
        groups = defaultdict(list)
        for event in log:
            groups[event.get("schema", "unknown")].append(event)
        for schema, records in groups.items():
            stage = (
                "planning"
                if "PlanDraft" in schema
                else "report"
                if schema == "SectionDraft"
                else "audit"
                if schema.endswith("Audit")
                else "adjudication"
                if "Adjudication" in schema
                else "screening"
            )
            costs.append(
                {"run": path.parent.name, "stage": stage, "schema": schema, **usage(records)}
            )
    save(OUT / "cost-details.json", costs)
    with (OUT / "cost-details.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(costs[0]))
        writer.writeheader()
        writer.writerows(costs)
    save(OUT / "cost-total.json", usage(events))
    save(
        OUT / "provisional-abstract-labels.json",
        {
            "method": "Post-hoc nonblind assistant review of local original abstracts; "
            "not human gold",
            "scope": "Partial means one necessary question aspect, not a complete answer. "
            "Ambiguous modality cases are not negatives.",
            "labels": {
                pid: {"label": label, "reason": reason} for pid, (label, reason) in LABELS.items()
            },
        },
    )
    positive_pool = {pid for pid, (label, _) in LABELS.items() if label == "partial"}
    primary = []
    for arm in "ABCD":
        for repeat in [1, 2] if arm == "A" else [3, 4]:
            name = f"full-long-{arm}-{repeat}"
            run = read(OUT / name / "result.json")
            screened = {json.loads(k)[1] for k in run["decisions"]}
            accepted = {json.loads(k)[1] for k, d in run["decisions"].items() if d["include"]}
            cards = {c["arxiv_id"] for c in run["cards"]}
            retrieved = set(run["seen"])
            negatives = {pid for pid in screened if LABELS.get(pid, [None])[0] == "irrelevant"}
            positives = screened & positive_pool
            accepted_positive, accepted_negative = (
                len(accepted & positive_pool),
                len(accepted & negatives),
            )
            primary.append(
                {
                    "run": name,
                    "arm": arm,
                    "status": run["status"],
                    "topics": len(run["subtopics"]),
                    "retrieved": len(retrieved),
                    "screened": len(screened),
                    "accepted_decisions": sorted(accepted),
                    "cards": sorted(cards),
                    "accepted_without_cards": sorted(accepted - cards),
                    "known_positive_screened": len(positives),
                    "known_negative_screened": len(negatives),
                    "offtopic_acceptance_rate_provisional": ratio(
                        accepted_negative, len(negatives)
                    ),
                    "false_rejection_rate_provisional": ratio(
                        len(positives - accepted), len(positives)
                    ),
                    "acceptance_precision_excluding_ambiguous_insufficient": ratio(
                        accepted_positive, accepted_positive + accepted_negative
                    ),
                    "retrieval_positive_fraction_provisional": ratio(
                        len(retrieved & positive_pool), len(retrieved)
                    ),
                    "pooled_positive_retrieval_fraction_NOT_corpus_recall": ratio(
                        len(retrieved & positive_pool), len(positive_pool)
                    ),
                    "unlabeled_retrieved": sorted(retrieved - set(LABELS)),
                    "cost": usage(read(OUT / name / "telemetry.json")),
                }
            )
    save(OUT / "primary-comparison.json", primary)
    fixed = []
    for path in sorted(OUT.glob("fixed-*/result.json")):
        run = read(path)
        accepted = {json.loads(k)[1] for k, d in run["decisions"].items() if d["include"]}
        fixed.append(
            {
                "run": path.parent.name,
                "medical_image_accepted": "2501.00619" in accepted,
                "direct_accepted": "control-direct" in accepted,
                "partial_accepted": "control-partial" in accepted,
                "multimodal_accepted": "control-multimodal" in accepted,
                "insufficient_accepted": "control-unknown" in accepted,
                "scope_statuses": {pid: v["status"] for pid, v in run["scope_results"].items()},
                "cost": usage(read(path.parent / "telemetry.json")),
            }
        )
    save(OUT / "fixed-comparison.json", fixed)
    plans = []
    for arm in "CD":
        for path in sorted(OUT.glob(f"planner-*-{arm}-[45]/result.json")):
            run = read(path)
            plans.append(
                {
                    "run": path.parent.name,
                    "arm": arm,
                    "topics": len(run["subtopics"]),
                    "question": run["config"]["question"],
                    "expansion": run["question_expansion"],
                    "cost": usage(read(path.parent / "telemetry.json")),
                }
            )
    save(OUT / "planner-comparison.json", plans)
    audits = [read(path) for path in OUT.glob("audit-*/assessment.json")]
    save(OUT / "audit-comparison.json", audits)
    print(
        json.dumps(
            {
                "total": usage(events),
                "primary": [
                    {
                        k: v
                        for k, v in row.items()
                        if k
                        in {
                            "run",
                            "status",
                            "cards",
                            "false_rejection_rate_provisional",
                            "offtopic_acceptance_rate_provisional",
                        }
                    }
                    for row in primary
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
