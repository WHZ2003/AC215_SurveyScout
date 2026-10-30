"""Offline citation-recovery metrics and paired survey bootstrap for frozen retrieval runs."""

import json
import math
import random
import time
from pathlib import Path

import numpy as np

from surveyscout_common.experiment import (
    DenseCache,
    bundle_qwen,
    implementation_identity,
    load_bundle,
    read_rows,
    write_rows,
)
from surveyscout_common.lexical import BM25, reciprocal_rank_fusion
from surveyscout_common.manifest import sha256_file, stable_hash
from surveyscout_common.retrieval import PROFILES, ExactRetriever, Filter


def metrics(ranked: list[str], gold: set[str], ks: tuple[int, ...]) -> dict[str, float]:
    """Macro inputs: one query's recall, binary nDCG and zero-hit flag at each k."""
    if not gold or len(set(ranked)) != len(ranked) or any(k < 1 for k in ks):
        raise ValueError("Metrics require nonempty gold, distinct ranked papers and positive k")
    values = {}
    for k in ks:
        relevance = [int(pid in gold) for pid in ranked[:k]]
        dcg = sum(rel / math.log2(i + 2) for i, rel in enumerate(relevance))
        ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(gold))))
        values.update(
            {
                f"recall@{k}": sum(relevance) / len(gold),
                f"ndcg@{k}": dcg / ideal,
                f"zero_hit@{k}": float(not any(relevance)),
            }
        )
    return values


def paired_bootstrap(
    before: list[float], after: list[float], samples: int = 10000, seed: int = 215
) -> dict:
    """Resample paired surveys, never individual paper pairs, with a deterministic seed."""
    if not before or len(before) != len(after) or samples < 1:
        raise ValueError("Bootstrap needs equally sized nonempty paired samples")
    delta = np.asarray(after) - np.asarray(before)
    if not np.isfinite(delta).all():
        raise ValueError("Non-finite metric")
    rng = random.Random(seed)  # noqa: S311 - reproducible statistical sampling
    means = [
        sum(delta[rng.randrange(len(delta))] for _ in delta) / len(delta) for _ in range(samples)
    ]
    lower, upper = np.quantile(means, [0.025, 0.975])
    return {
        "mean_delta": float(delta.mean()),
        "ci95": [float(lower), float(upper)],
        "surveys": len(delta),
        "samples": samples,
        "seed": seed,
    }


def read_benchmark(
    dataset: Path, split: str
) -> tuple[list[dict], dict[str, set[str]], frozenset[str]]:
    """Read frozen inputs and verify the v1 release hashes before loading evaluation gold."""
    if split not in {"train", "val", "test"}:
        raise ValueError("Unknown split")
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    files = manifest.get("files", {})
    required = {
        "config.json",
        "splits.json",
        "excluded_survey_ids.json",
        f"{split}/tasks.jsonl",
        f"evaluation/{split}/gold.jsonl",
    }
    if not required <= files.keys():
        raise ValueError("Release manifest misses required evaluation files")
    for name, digest in files.items():
        path = (dataset / name).resolve()
        if not path.is_relative_to(dataset.resolve()) or sha256_file(path) != digest:
            raise ValueError(f"Invalid release file: {name}")
    config = json.loads((dataset / "config.json").read_text(encoding="utf-8"))
    if config["time_policy"] != "latest_before_cutoff":
        raise ValueError("This benchmark requires latest_before_cutoff")
    tasks = read_rows(dataset / split / "tasks.jsonl")
    ids = json.loads((dataset / "splits.json").read_text(encoding="utf-8"))[split]
    if (
        not tasks
        or len(set(ids)) != len(ids)
        or len(tasks) != len(ids)
        or {t["survey_id"] for t in tasks} != set(ids)
    ):
        raise ValueError("Task/split mismatch")
    if any(set(t) != {"survey_id", "question", "cutoff_date"} for t in tasks):
        raise ValueError("Unexpected fields in retrieval task")
    rows = read_rows(dataset / "evaluation" / split / "gold.jsonl")
    gold = {r["survey_id"]: set(r["gold_ids"]) for r in rows}
    if len(gold) != len(rows) or set(gold) != set(ids) or any(not g for g in gold.values()):
        raise ValueError("Invalid gold membership")
    excluded = frozenset(
        json.loads((dataset / "excluded_survey_ids.json").read_text(encoding="utf-8"))
    )
    return tasks, gold, excluded


def a0_reference(
    engine: ExactRetriever, lexical: BM25, query: str, dense: list[dict], filters: Filter, k: int
) -> list[str]:
    """Paper-BM25 + chunk-MiniLM with original depth/RRF, using exact rather than Chroma ANN."""
    depth = max(2 * k, 20)
    allowed = {pid for pid, p in engine.papers.items() if filters.accepts(p)}
    bm = lexical.search(query, depth, allowed)
    fused = reciprocal_rank_fusion([pid for pid, _ in bm], [h["arxiv_id"] for h in dense[:depth]])
    return sorted(fused, key=lambda pid: (-fused[pid], pid))[:k]


def evaluate(
    bundle: Path,
    dataset: Path,
    split: str,
    cache: Path,
    output: Path,
    depth: int = 100,
    rrf_k: int = 60,
    ks: tuple[int, ...] = (10, 20, 50, 100),
    bootstrap_samples: int = 10000,
) -> dict:
    """Evaluate cached queries only; this function never enables paid calls or downloads a model."""
    if output.exists():
        raise FileExistsError("Evaluation output already exists")
    if (
        not ks
        or 20 not in ks
        or min(ks) < 1
        or depth < max(ks)
        or rrf_k < 1
        or bootstrap_samples < 1
    ):
        raise ValueError("Invalid evaluation settings")
    engine, manifest = load_bundle(bundle)
    if manifest["inputs"].get("dataset_manifest_sha256") != sha256_file(dataset / "manifest.json"):
        raise ValueError("Bundle and evaluation dataset differ")
    tasks, gold, excluded = read_benchmark(dataset, split)
    # Validate all questions before doing any retrieval; missing gold is never silently discarded.
    for task in tasks:
        filters = Filter(task["cutoff_date"], excluded)
        if any(
            pid not in engine.papers or not filters.accepts(engine.papers[pid])
            for pid in gold[task["survey_id"]]
        ):
            raise ValueError(f"Gold outside eligible corpus: {task['survey_id']}")
    mini, qwen = DenseCache(cache / "minilm"), bundle_qwen(manifest, cache / "qwen")
    lexical = BM25.build(
        (pid, f"{p['title']}\n\n{p['abstract']}") for pid, p in engine.papers.items()
    )
    all_routes = ("bm25", "minilm", "qwen_sparse", "qwen_dense")
    rows, per_query = [], []
    for task in tasks:
        query, sid = task["question"], task["survey_id"]
        mini_vector, qwen_vector = mini.embed_query(query), qwen.embed([query], "query")[0]
        filters = Filter(task["cutoff_date"], excluded)
        start = time.perf_counter()
        rankings = engine.routes(
            query, mini_vector, qwen_vector, filters, max(depth, 2 * max(ks)), all_routes
        )
        elapsed = time.perf_counter() - start
        row = {
            "survey_id": sid,
            "query_sha256": stable_hash(query),
            "gold_count": len(gold[sid]),
            "metrics": {},
        }
        for profile in PROFILES:
            controlled = {r: hits[:depth] for r, hits in rankings.items()}
            hits = engine.combine(controlled, profile, max(ks), rrf_k)
            ids = [h["arxiv_id"] for h in hits]
            row["metrics"][profile] = metrics(ids, gold[sid], ks)
            rows.append(
                {
                    "survey_id": sid,
                    "profile": profile,
                    "hits": hits,
                    "matched_gold": sorted(set(ids) & gold[sid]),
                }
            )
        row["metrics"]["A0_exact_reference"] = {}
        for k in ks:
            ids = a0_reference(engine, lexical, query, rankings["minilm"], filters, k)
            row["metrics"]["A0_exact_reference"].update(metrics(ids, gold[sid], (k,)))
            rows.append(
                {"survey_id": sid, "profile": "A0_exact_reference", "k": k, "paper_ids": ids}
            )
        rows.append(
            {
                "survey_id": sid,
                "profile": "raw_routes",
                "rankings": rankings,
                "exact_search_seconds_all_routes": elapsed,
            }
        )
        per_query.append(row)
    profiles = [*PROFILES, "A0_exact_reference"]
    summary = {
        p: {
            m: sum(r["metrics"][p][m] for r in per_query) / len(per_query)
            for m in per_query[0]["metrics"][p]
        }
        for p in profiles
    }
    comparisons = {}
    for before, after in (("H1", "H4"), ("H1", "H2"), ("H2", "H4"), ("A0_exact_reference", "H4")):
        comparisons[f"{after}-{before}"] = {
            m: paired_bootstrap(
                [r["metrics"][before][m] for r in per_query],
                [r["metrics"][after][m] for r in per_query],
                bootstrap_samples,
            )
            for m in ("recall@20", "ndcg@20")
            if m in summary[before]
        }
    report = {
        "implementation": implementation_identity(),
        "bundle_version": manifest["version_id"],
        "dataset_manifest_sha256": sha256_file(dataset / "manifest.json"),
        "split": split,
        "queries": len(tasks),
        "depth": depth,
        "rrf_k": rrf_k,
        "ks": ks,
        "primary_comparison": "H4-H1",
        "primary_metric": "recall@20",
        "summary": summary,
        "paired_comparisons": comparisons,
        "limitations": [
            "Gold means survey citation, not exhaustive human relevance.",
            "A0_exact_reference uses exact dense search, not the unchanged production ANN path.",
            "Cached-query exact-search timings are not online service latency or API cost.",
        ],
    }
    stage = output.with_name(output.name + ".building")
    stage.mkdir(parents=True, exist_ok=False)
    write_rows(stage / "rankings.jsonl", rows)
    write_rows(stage / "per-query.jsonl", per_query)
    report["files"] = {p.name: sha256_file(p) for p in sorted(stage.iterdir())}
    (stage / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    stage.rename(output)
    return report
