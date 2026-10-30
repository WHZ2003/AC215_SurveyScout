"""Frozen six-cell, cache-only experiment with inspectable task-scope adjustments."""

import argparse
import json
import re
import socket
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from processor.gold_repair import KS, _rankings, _score, _verify
from surveyscout_common.evaluation import metrics, read_benchmark
from surveyscout_common.experiment import read_rows, write_rows
from surveyscout_common.manifest import sha256_file
from surveyscout_common.retrieval import Filter

# Generic task expressions, frozen before evaluation; no IDs or title whitelists.
RULES = {
    "primary": r"\b(we|our|propos\w*|present\w*|introduc\w*|develop\w*|designed|"
    r"evaluat\w*|demonstrat\w*|experiments?|results?|system|framework)\b",
    "nlp": r"natural.language|\bnlp\b|language (understanding|models?|processing|reasoning)|"
    r"semantic pars\w*|dialog\w*|question.answer\w*|textual entailment|reading comprehension|"
    r"machine translation|linguistic|text classification",
    "symbolic": r"neuro.symbolic|neural.symbolic|\bsymbolic\b|\blogic(?:al)?\b|"
    r"rule.based|program (synthesis|induction)|logical forms?",
    "nonlanguage": r"\bsat solver\w*|satisfiability|workload\w*|hardware|accelerator\w*|"
    r"image classification|visual concepts?|raven|abstract visual|visual reasoning",
    "kg": r"knowledge (graphs?|bases?)|relational triples?|relation extraction",
    "generative": r"seq2seq|sequence.to.sequence|\bgenerative\b|autoregressive|"
    r"\bgenerat\w*|encoder.decoder",
    "kg_target": r"knowledge (graph|base) completion|relation extraction|triple extraction|"
    r"text.to.graph|text2graph|generat\w* (?:a |the |new )?(?:knowledge |relational )?"
    r"(?:graphs?(?!\s+paths?)|triples?)\b",
    "inverse": r"graph.to.(?:text|sequence)|graph2(?:seq|text)|amr.to.text|"
    r"review generation|generating (?:responses|reviews|text)|text generation",
    "query_only": r"question.answer\w*|query construction|\bsparql\b",
    "privacy": r"membership inference|privacy attacks?",
}
WEIGHTS = (0.7, 0.3)
LAMBDAS = (0.0, 0.1, 0.2)


def _has(rule: str, text: str) -> bool:
    return re.search(RULES[rule], text, flags=re.I) is not None


def query_type(query: str) -> str:
    """Route by task meaning in the query, never by benchmark survey ID."""
    if re.search(r"knowledge graphs?", query, re.I) and re.search(
        r"sequence.to.sequence|seq2seq", query, re.I
    ):
        return "kg"
    if re.search(r"neuro.symbolic|neural.symbolic", query, re.I) and re.search(
        r"natural.language processing|\bnlp\b", query, re.I
    ):
        return "nlp"
    return "neutral"


def task_match(query: str, title: str, abstract: str) -> dict:
    """Return an indicator and source sentences; positive mixed tasks take priority."""
    kind = query_type(query)
    sentences = [("title", title)] + [
        ("abstract", s) for s in re.split(r"(?<=[.!?])\s+|\n+", abstract) if s.strip()
    ]
    full = title + "\n" + abstract
    positive, negative = [], []
    for source, sentence in sentences:
        primary = source == "title" or _has("primary", sentence)
        if not primary:
            continue
        if kind == "nlp":
            if _has("nlp", sentence) and _has("symbolic", full):
                positive.append({"rule": "symbolic_nlp", "source": source, "sentence": sentence})
            if not _has("nlp", full) and _has("nonlanguage", sentence):
                negative.append(
                    {"rule": "nonlanguage_primary", "source": source, "sentence": sentence}
                )
        elif kind == "kg":
            if _has("kg", full) and _has("generative", full) and _has("kg_target", sentence):
                positive.append(
                    {"rule": "generative_kg_target", "source": source, "sentence": sentence}
                )
            for rule in ("inverse", "query_only", "privacy"):
                if _has(rule, sentence):
                    negative.append({"rule": rule, "source": source, "sentence": sentence})
    return {
        "task_type": kind,
        "task_match": 1 if positive else -1 if negative else 0,
        "positive_evidence": positive,
        "negative_evidence": negative,
        "context_evidence": [
            {"source": source, "sentence": s}
            for source, s in sentences
            if _has("symbolic" if kind == "nlp" else "generative", s)
        ]
        if kind != "neutral"
        else [],
    }


def prior(pid: str, mini: dict[str, int], dense: dict[str, int]) -> float:
    """Use original Top100 ranks, with no per-candidate or per-document renormalization."""
    return 61 * sum(
        w / (60 + ranks[pid]) if pid in ranks else 0.0
        for w, ranks in zip(WEIGHTS, (mini, dense), strict=True)
    )


def rank(features: dict[str, dict], candidates: list[str], strength: float) -> list[str]:
    """Stable scoring of a frozen candidate set using only prior and task features."""
    if strength not in LAMBDAS or len(candidates) != len(set(candidates)):
        raise ValueError("Invalid experiment cell")
    return sorted(
        candidates,
        key=lambda pid: (-(features[pid]["prior"] + strength * features[pid]["task_match"]), pid),
    )


def _json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(pilot: Path, repaired: Path, output: Path) -> dict:
    """Freeze inputs and rules before scoring; preserve every baseline and both gold versions."""
    stage = output.with_name(output.name + ".building")
    if output.exists() or stage.exists():
        raise FileExistsError("Choose a fresh experiment output")
    with ExitStack() as stack:
        for owner, name in [
            (socket, "create_connection"),
            (socket.socket, "connect"),
            (socket.socket, "connect_ex"),
        ]:
            stack.enter_context(
                patch.object(owner, name, side_effect=RuntimeError("Network disabled"))
            )
        corrected = _verify(repaired, "report.json")
        tasks, original, excluded = read_benchmark(pilot / "dataset", "train")
        baseline, _ = _rankings(pilot, tasks, original)
        papers = {p["arxiv_id"]: p for p in read_rows(pilot / "bundle/papers.jsonl")}
        views = {
            view: {
                r["survey_id"]: set(r["gold_ids"])
                for r in read_rows(repaired / f"pilot-{view}-gold.jsonl")
            }
            for view in ("original", "corrected_full", "corrected_in_pool")
        }
        if views["original"] != original or any(set(g) != set(original) for g in views.values()):
            raise ValueError("Corrected gold task membership mismatch")
        for view, gs in views.items():
            computed = _score(baseline, gs)
            if any(
                abs(computed[p][m] - v) > 1e-12
                for p, ms in corrected["summary"][view].items()
                for m, v in ms.items()
            ):
                raise ValueError("Corrected baseline metrics cannot be reproduced")
        candidates, candidate_rows = {}, []
        for task in tasks:
            sid = task["survey_id"]
            mini, dense = baseline[sid, "S2", 100], baseline[sid, "S4", 100]
            candidates[sid] = {"C1": mini, "C2": sorted(set(mini) | set(dense))}
            if any(
                not Filter(task["cutoff_date"], excluded).accepts(papers[p])
                for p in candidates[sid]["C2"]
            ):
                raise ValueError("Ineligible candidate")
            candidate_rows.append(
                {
                    "survey_id": sid,
                    "query": task["question"],
                    "task_type": query_type(task["question"]),
                    **candidates[sid],
                }
            )
        stage.mkdir(parents=True)
        write_rows(stage / "candidates.jsonl", candidate_rows)
        protocol = {
            "weights": WEIGHTS,
            "rrf_k": 60,
            "normalizer": 61,
            "depth": 100,
            "strengths": LAMBDAS,
            "rules": RULES,
            "score": "prior + lambda * task_match; missing Top100 routes contribute zero",
            "ties": "arxiv_id ascending",
            "candidate_sets": ["C1", "C2"],
            "source_hashes": {
                str(p): sha256_file(p)
                for p in [
                    pilot / "results/rankings.jsonl",
                    pilot / "results/report.json",
                    pilot / "rerank-minilm-l6-v2/rankings.jsonl",
                    pilot / "rerank-minilm-l6-v2/report.json",
                    pilot / "dataset/manifest.json",
                    pilot / "bundle/papers.jsonl",
                    repaired / "report.json",
                    *[repaired / f"pilot-{v}-gold.jsonl" for v in views],
                    Path(__file__),
                ]
            },
            "candidates_sha256": sha256_file(stage / "candidates.jsonl"),
            "frozen_before_scoring": True,
            "network_disabled": True,
            "paid_api_calls": 0,
            "scope": "Stage 1 only; no embeddings, model inference, candidate expansion or tuning",
            "regression_policy": "Same prior for all five; non-target adjustments neutral",
        }
        _json(stage / "protocol.json", protocol)
        feature_rows, ranking_rows, new_rankings, per_query = [], [], {}, []
        for task in tasks:
            sid = task["survey_id"]
            mini = {p: i for i, p in enumerate(baseline[sid, "S2", 100], 1)}
            dense = {p: i for i, p in enumerate(baseline[sid, "S4", 100], 1)}
            features = {}
            for pid in candidates[sid]["C2"]:
                features[pid] = {
                    "prior": prior(pid, mini, dense),
                    **task_match(task["question"], papers[pid]["title"], papers[pid]["abstract"]),
                }
                feature_rows.append({"survey_id": sid, "arxiv_id": pid, **features[pid]})
            row = {
                "survey_id": sid,
                "task_type": query_type(task["question"]),
                "feature_counts": dict(Counter(f["task_match"] for f in features.values())),
                "candidate_counts": {c: len(ids) for c, ids in candidates[sid].items()},
                "candidate_gold_counts": {
                    v: {c: len(set(ids) & gs[sid]) for c, ids in candidates[sid].items()}
                    for v, gs in views.items()
                },
                "metrics": {v: {} for v in views},
                "hits20": {v: {} for v in views},
            }
            for pool, ids in candidates[sid].items():
                for strength in LAMBDAS:
                    profile = f"{pool}_L{round(strength * 100):02d}"
                    ranked = rank(features, ids, strength)
                    ranking_rows.append({"survey_id": sid, "profile": profile, "paper_ids": ranked})
                    for k in KS:
                        new_rankings[sid, profile, k] = ranked[:k]
                    for view, gs in views.items():
                        row["metrics"][view][profile] = metrics(ranked, gs[sid], KS)
                        row["hits20"][view][profile] = len(set(ranked[:20]) & gs[sid])
            per_query.append(row)
        write_rows(stage / "features.jsonl", feature_rows)
        write_rows(stage / "rankings.jsonl", ranking_rows)
        write_rows(stage / "per-query.jsonl", per_query)
        for path, digest in protocol["source_hashes"].items():
            if sha256_file(Path(path)) != digest:
                raise ValueError("Source changed during experiment")
        report = {
            "protocol_sha256": sha256_file(stage / "protocol.json"),
            "summary": {v: _score(new_rankings, gs) for v, gs in views.items()},
            "baselines": corrected["summary"],
            "per_query": per_query,
            "target_summary": {
                v: _score(
                    {
                        key: ids
                        for key, ids in new_rankings.items()
                        if next(r["task_type"] for r in per_query if r["survey_id"] == key[0])
                        != "neutral"
                    },
                    gs,
                )
                for v, gs in views.items()
            },
            "limitations": [
                "Five training queries; two targeted development cases, not held-out evidence.",
                "Regex task scope is a heuristic, not an independent relevance label.",
                "C2 has a larger candidate budget than C1; all six cells are retained.",
            ],
            "files": {p.name: sha256_file(p) for p in stage.iterdir() if p.is_file()},
        }
        _json(stage / "report.json", report)
        stage.rename(output)
        return report


def main(argv: list[str] | None = None) -> int:
    """Run the predeclared local six-cell matrix."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pilot", "repaired", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    run(args.pilot, args.repaired, args.output)
    print("Six cells completed; outputs saved without changing baselines.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
