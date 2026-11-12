"""Deterministic labeled memory retrieval comparison against a selected baseline checkout."""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    ("same_question", "Which benchmarks evaluate long context retrieval?", ["relevant"]),
    ("paraphrase", "How is retrieval tested over long contexts?", ["relevant"]),
    ("related_question", "Which tasks measure long context accuracy?", ["relevant"]),
    ("different_question", "How does image segmentation optimize pixel masks?", []),
    (
        "zero_overlap_paraphrase",
        "Assess passage-finding trials over extended inputs.",
        ["relevant"],
    ),
    ("cross_project", "Which benchmarks evaluate long context retrieval?", []),
    ("unrelated_library_change", "Which benchmarks evaluate long context retrieval?", ["relevant"]),
    ("evidence_changed", "Which benchmarks evaluate long context retrieval?", []),
    ("unsupported", "Which benchmarks evaluate long context retrieval?", []),
    ("revoked", "Which benchmarks evaluate long context retrieval?", []),
    ("question_scoped", "How is retrieval tested over long contexts?", []),
    ("old_decision", "Which benchmarks evaluate long context retrieval?", []),
    ("current_card_duplicate", "Which benchmarks evaluate long context retrieval?", []),
    ("ranking", "Which benchmarks evaluate long context retrieval?", ["relevant"]),
    ("restart", "How is retrieval tested over long contexts?", ["relevant"]),
    (
        "contradiction",
        "Which benchmarks evaluate long context retrieval?",
        ["relevant", "opposing"],
    ),
]


def main() -> None:
    """Write case labels, actual selections, errors and aggregate retrieval metrics."""
    parser = argparse.ArgumentParser()
    parser.add_argument("variant", choices=["baseline", "off", "improved"])
    parser.add_argument("--source", type=Path, help="Baseline source checkout")
    parser.add_argument(
        "--output", type=Path, default=ROOT.parent / f"{ROOT.name}_private/results/issue4/golden"
    )
    parser.add_argument("--timing-repeats", type=int, default=0)
    args = parser.parse_args()
    variant = args.variant
    source = (
        (args.source or ROOT / ".local/issue4-baseline/source") if variant == "baseline" else ROOT
    )
    sys.path.insert(0, str(source / "src/api-service"))
    from api.harness.context import ContextBuilder
    from api.harness.contracts import RunConfig, RunState
    from api.memory import Memory, digest, evidence
    from api.storage import Storage

    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    (output / "cases.json").write_text(json.dumps(CASES, indent=2))
    records = []
    tp = fp = fn = unsafe = 0
    original = CASES[0][1]
    text = "Benchmark Atlas evaluates long context retrieval accuracy on synthetic tasks."
    entry = "# Atlas\n\n## Abstract\n" + text + "\n\n## Card\nDerived card"
    for name, question, expected in CASES:
        db = Storage()
        s = RunState(
            run_id="new",
            project_id="p",
            source_version="v1",
            config=RunConfig(
                question=question, project_id="p", memory_max_items=1 if name == "ranking" else 6
            ),
        )
        if variant != "baseline":
            s.memory_policy = variant
        db.create(s)
        ref, body = evidence("2401.00001", entry)
        db.put_source(ref, body)
        values = dict(
            memory_id="relevant",
            project_id="p",
            memory_type="finding",
            content=text,
            source_kind="model_summary",
            source_version="v1",
            evidence_refs=[ref],
            scope={"paper_id": ref.paper_id, "question_hash": digest(original)},
        )
        if variant != "baseline":
            values.update(
                schema_version=2,
                scope_kind="paper",
                scope={"paper_id": ref.paper_id},
                dependency_refs=[ref],
                quote=text,
            )
        if name == "question_scoped":
            values.update(
                scope_kind="question",
                scope={"paper_id": ref.paper_id, "question_hash": digest(original)},
            )
        if name == "old_decision":
            old = RunState(run_id="old", project_id="p", config=RunConfig(question=original))
            db.create(old)
            values.update(
                memory_type="decision",
                origin_run_id="old",
                scope_kind="question",
                scope={
                    "paper_id": ref.paper_id,
                    "question_hash": digest(original),
                    "subtopic": "s1",
                },
            )
        if name == "unsupported":
            values["verification_status"] = "unsupported"
        if name == "contradiction":
            values["verification_status"] = "unresolved"
            values["conflict_ids"] = ["opposing"]
        saved = db.write_memory(Memory(**values))
        if name == "revoked":
            db.revoke("p", saved.memory_id)
        if name == "cross_project":
            s.project_id = "other"
        if name == "unrelated_library_change":
            s.source_version = "v2"
        if name == "evidence_changed":
            changed, changed_text = evidence(
                ref.paper_id, entry.replace("synthetic tasks", "different experiments")
            )
            db.put_source(changed, changed_text)
            if variant == "baseline":
                s.source_version = "v2"
        candidates = db.list_memories("p")
        if name == "ranking":
            distractor = Memory(
                **{
                    **values,
                    "memory_id": "000-distractor",
                    "content": "Convolution improves pixel segmentation masks.",
                    "quote": text,
                }
            )
            candidates.append(distractor)
        if name == "contradiction":
            candidates.append(
                Memory(
                    **{
                        **values,
                        "memory_id": "opposing",
                        "content": (
                            "Benchmark Atlas does not evaluate long context retrieval accuracy."
                        ),
                        "conflict_ids": ["relevant"],
                    }
                )
            )
        if name == "restart":
            # Round-trip the persisted model payloads exactly as a process restart reads them.
            candidates = [Memory.model_validate_json(m.model_dump_json()) for m in candidates]
            s = RunState.model_validate_json(s.model_dump_json())
        task = {
            "goal": "compare",
            "instructions": "Use evidence; retain disagreements",
            "prompt": text if name == "current_card_duplicate" else "Accepted paper task",
            "evidence_refs": [ref],
            "subtopic_id": "s1",
        }
        if variant == "improved":
            task.update(
                memory_revision=db.memory_revision("p"),
                invalid_memory_ids=[m.memory_id for m in candidates if not db.evidence_valid(m)],
            )
        builder = ContextBuilder([] if variant == "off" else candidates)
        bundle = builder.build_context("synthesizer", s, task, 24000)
        timing = None
        if args.timing_repeats > 0:
            started = time.perf_counter()
            for _ in range(args.timing_repeats):
                builder.build_context("synthesizer", s, task, 24000)
            timing = (time.perf_counter() - started) * 1000 / args.timing_repeats
        selected = set(bundle.memory_ids)
        wanted = set(expected)
        tp += len(selected & wanted)
        fp += len(selected - wanted)
        fn += len(wanted - selected)
        if name in {
            "unsupported",
            "revoked",
            "evidence_changed",
            "cross_project",
            "question_scoped",
            "old_decision",
        }:
            unsafe += len(selected)
        records.append(
            {
                "case": name,
                "expected": expected,
                "selected": sorted(selected),
                "exact_match": selected == wanted,
                "selection_mean_ms": timing,
                "context": bundle.model_dump(mode="json"),
            }
        )
        db.engine.dispose()
    report = {
        "variant": variant,
        "cases": records,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "unsafe_inclusions": unsafe,
        "exact_matches": sum(r["exact_match"] for r in records),
        "estimated_prompt_total": sum(r["context"]["estimated_tokens"] for r in records),
        "timing_repeats_per_case": args.timing_repeats,
        "selection_mean_ms": (
            sum(r["selection_mean_ms"] for r in records) / len(records)
            if args.timing_repeats > 0
            else None
        ),
        "limitations": (
            "Synthetic 16-case regression set, not a representative scientific benchmark. "
            "Zero-overlap paraphrase exposes lexical BM25 limitations. Restart durability "
            "separately tested against SQLite/PostgreSQL."
        ),
    }
    (output / f"{variant}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in {"cases", "limitations"}}))


if __name__ == "__main__":
    main()
