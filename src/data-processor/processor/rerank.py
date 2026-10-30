"""Offline Cross-Encoder experiments over immutable, previously retrieved candidates."""

import argparse
import json
import os
import platform
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np
import onnxruntime as ort
import tokenizers
from tokenizers import Tokenizer

from surveyscout_common.evaluation import metrics, paired_bootstrap, read_benchmark
from surveyscout_common.experiment import load_bundle, read_rows, write_rows
from surveyscout_common.lexical import reciprocal_rank_fusion
from surveyscout_common.manifest import sha256_file
from surveyscout_common.retrieval import Filter

R1 = "R1_minilm_rerank"
R2 = "R2_dense_union_rerank"
U0 = "U0_dense_union_rrf"
KS = (10, 20, 50, 100)


@contextmanager
def offline_only() -> Iterator[None]:
    """Fail closed on Python network attempts, independently of ambient API credentials."""
    error = RuntimeError("Network access is disabled during local reranking")
    with (
        patch.dict(os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}),
        patch.object(socket, "create_connection", side_effect=error),
        patch.object(socket.socket, "connect", side_effect=error),
        patch.object(socket.socket, "connect_ex", side_effect=error),
    ):
        yield


class OnnxReranker:
    """Local BERT Cross-Encoder; preserve long documents through overlapping windows."""

    def __init__(self, folder: Path, batch_size: int = 16, threads: int = 4) -> None:
        """Verify a pinned model manifest before loading local tokenizer and FP32 weights."""
        if batch_size < 1 or threads < 1:
            raise ValueError("Batch size and thread count must be positive")
        manifest = json.loads((folder / "model-manifest.json").read_text(encoding="utf-8"))
        if not {"config.json", "tokenizer.json", "onnx/model.onnx"} <= manifest["files"].keys():
            raise ValueError("Incomplete local model manifest")
        for name, digest in manifest["files"].items():
            path = (folder / name).resolve()
            if not path.is_relative_to(folder.resolve()) or sha256_file(path) != digest:
                raise ValueError("Local reranker checksum mismatch")
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        if config["model_type"] != "bert" or config["max_position_embeddings"] < 512:
            raise ValueError("Expected a BERT sequence classifier with at least 512 positions")
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.window_tokenizer = Tokenizer.from_str(self.tokenizer.to_str())
        self.window_tokenizer.enable_truncation(512, stride=64, strategy="only_second")
        self.pad = config["pad_token_id"]
        self.batch_size = batch_size
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(folder / "onnx/model.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        if {i.name for i in self.session.get_inputs()} != {
            "input_ids",
            "attention_mask",
            "token_type_ids",
        }:
            raise ValueError("Unexpected ONNX inputs")
        self.identity = {
            **manifest,
            "provider": "CPUExecutionProvider",
            "score": "raw_logit",
            "max_length": 512,
            "overflow": "only_second_stride64_max_window_logit",
            "text": "title + two newlines + full abstract",
            "batch_size": batch_size,
            "threads": threads,
            "onnxruntime": ort.__version__,
            "tokenizers": tokenizers.__version__,
        }

    def score(self, query: str, documents: list[str]) -> tuple[list[float], list[dict]]:
        """Score query/text pairs without labels; all document overflow windows are evaluated."""
        query_size = len(self.tokenizer.encode(query, add_special_tokens=False).ids)
        if not query.strip() or not documents or any(not text.strip() for text in documents):
            raise ValueError("Nonempty query and documents required")
        if query_size + 3 + 64 >= 512:
            raise ValueError("Query too long for lossless document windowing")
        windows, metadata = [], []
        for index, text in enumerate(documents):
            full = self.tokenizer.encode(query, text)
            encoded = self.window_tokenizer.encode(query, text)
            parts = [encoded, *encoded.overflowing]
            metadata.append({"pair_tokens": len(full.ids), "windows": len(parts)})
            windows.extend((index, p) for p in parts)
        scores = np.full(len(documents), -np.inf)
        for start in range(0, len(windows), self.batch_size):
            batch = windows[start : start + self.batch_size]
            length = max(len(p.ids) for _, p in batch)
            inputs = {
                "input_ids": np.full((len(batch), length), self.pad, dtype=np.int64),
                "attention_mask": np.zeros((len(batch), length), dtype=np.int64),
                "token_type_ids": np.zeros((len(batch), length), dtype=np.int64),
            }
            for i, (_, encoded) in enumerate(batch):
                n = len(encoded.ids)
                inputs["input_ids"][i, :n] = encoded.ids
                inputs["attention_mask"][i, :n] = encoded.attention_mask
                inputs["token_type_ids"][i, :n] = encoded.type_ids
            logits = np.asarray(self.session.run(None, inputs)[0])
            if logits.shape != (len(batch), 1) or not np.isfinite(logits).all():
                raise ValueError("Invalid Cross-Encoder output")
            for (index, _), value in zip(batch, logits[:, 0], strict=True):
                scores[index] = max(scores[index], float(value))
        return scores.tolist(), metadata


def load_inputs(root: Path) -> tuple:
    """Verify frozen data, original ranking hashes and strict candidate eligibility."""
    engine, bundle = load_bundle(root / "bundle")
    source = json.loads((root / "results/report.json").read_text(encoding="utf-8"))
    dataset_hash = sha256_file(root / "dataset/manifest.json")
    if (
        source["dataset_manifest_sha256"] != dataset_hash
        or bundle["inputs"]["dataset_manifest_sha256"] != dataset_hash
        or source["bundle_version"] != bundle["version_id"]
    ):
        raise ValueError("Source results do not match the frozen bundle/dataset")
    for name in ("rankings.jsonl", "per-query.jsonl"):
        if sha256_file(root / "results" / name) != source["files"][name]:
            raise ValueError("Source results checksum mismatch")
    tasks, gold, excluded = read_benchmark(root / "dataset", source["split"])
    original = {r["survey_id"]: r for r in read_rows(root / "results/per-query.jsonl")}
    rankings = {}
    for row in read_rows(root / "results/rankings.jsonl"):
        if row.get("profile") in {"S2", "S4"}:
            key = (row["survey_id"], row["profile"])
            if key in rankings:
                raise ValueError("Duplicate source ranking")
            rankings[key] = [h["arxiv_id"] for h in row["hits"]]
    if set(original) != {t["survey_id"] for t in tasks} or len(rankings) != 2 * len(tasks):
        raise ValueError("Source query membership mismatch")
    for task in tasks:
        sid = task["survey_id"]
        allowed = {
            pid
            for pid, p in engine.papers.items()
            if Filter(task["cutoff_date"], excluded).accepts(p)
        }
        if not gold[sid] <= allowed:
            raise ValueError("Ineligible gold")
        for profile in ("S2", "S4"):
            ids = rankings[sid, profile]
            if not ids or len(set(ids)) != len(ids) or not set(ids) <= allowed:
                raise ValueError("Invalid source candidates")
            if metrics(ids, gold[sid], KS) != original[sid]["metrics"][profile]:
                raise ValueError("Original metrics cannot be reproduced")
    return engine.papers, tasks, gold, original, rankings, source


def rank_candidates(ids: list[str], scores: dict[str, float]) -> list[str]:
    """Order only supplied candidates with shared model scores and deterministic ties."""
    if len(set(ids)) != len(ids) or any(not np.isfinite(scores[p]) for p in ids):
        raise ValueError("Duplicate candidates or non-finite scores")
    return sorted(ids, key=lambda pid: (-scores[pid], pid))


def run(root: Path, model: Path, output: Path, batch_size: int = 16) -> dict:
    """Compare two frozen candidate sets with identical local scores and no network."""
    staging = output.with_name(output.name + ".building")
    if output.exists() or staging.exists():
        raise FileExistsError("Choose a fresh output path; existing experiments are immutable")
    with offline_only():
        papers, tasks, gold, original, candidates, source = load_inputs(root)
        scorer = OnnxReranker(model, batch_size)
        protocol = {
            "model": scorer.identity,
            "candidate_depth_per_route": 100,
            "profiles": {
                R1: "MiniLM Top100",
                R2: "union(MiniLM Top100,Qwen dense Top100)",
                U0: "same union, equal RRF k=60 without reranking",
            },
            "primary_metric": "recall@20",
            "primary_comparisons": [f"{R1}-S2", f"{R2}-S2", f"{R2}-{R1}"],
            "gold_used_for_scoring": False,
            "network_disabled": True,
            "paid_api_calls": 0,
            "source_report_sha256": sha256_file(root / "results/report.json"),
            "source_files": source["files"],
            "dataset_manifest_sha256": source["dataset_manifest_sha256"],
            "bundle_version": source["bundle_version"],
            "implementation_sha256": sha256_file(Path(__file__)),
            "python": platform.python_version(),
            "numpy": np.__version__,
        }
        staging.mkdir(parents=True)
        (staging / "protocol.json").write_text(json.dumps(protocol, indent=2) + "\n")
        per_query, ranking_rows, score_rows = [], [], []
        started = time.perf_counter()
        for task in tasks:
            sid = task["survey_id"]
            mini, qwen = (candidates[sid, p][:100] for p in ("S2", "S4"))
            union = sorted(set(mini) | set(qwen))
            texts = [f"{papers[p]['title']}\n\n{papers[p]['abstract']}" for p in union]
            query_start = time.perf_counter()
            values, token_info = scorer.score(task["question"], texts)
            elapsed = time.perf_counter() - query_start
            scores = dict(zip(union, values, strict=True))
            ranks = {
                R1: rank_candidates(mini, scores),
                R2: rank_candidates(union, scores),
                U0: rank_candidates(union, reciprocal_rank_fusion(mini, qwen)),
            }
            row = {
                "survey_id": sid,
                "gold_count": len(gold[sid]),
                "metrics": {**original[sid]["metrics"]},
                "candidate_counts": {R1: len(mini), R2: len(union)},
                "candidate_gold_counts": {
                    R1: len(set(mini) & gold[sid]),
                    R2: len(set(union) & gold[sid]),
                },
                "union_scoring_seconds": elapsed,
                "long_document_pairs": sum(m["windows"] > 1 for m in token_info),
                "windows": sum(m["windows"] for m in token_info),
                "max_pair_tokens": max(m["pair_tokens"] for m in token_info),
                "top20_changes_vs_minilm": {},
            }
            for profile, ids in ranks.items():
                row["metrics"][profile] = metrics(ids, gold[sid], KS)
                row["top20_changes_vs_minilm"][profile] = {
                    "gained_gold": sorted((set(ids[:20]) - set(mini[:20])) & gold[sid]),
                    "lost_gold": sorted((set(mini[:20]) - set(ids[:20])) & gold[sid]),
                    "hits20": len(set(ids[:20]) & gold[sid]),
                }
                ranking_rows.append({"survey_id": sid, "profile": profile, "paper_ids": ids})
            score_rows.extend(
                {
                    "survey_id": sid,
                    "arxiv_id": pid,
                    "score": scores[pid],
                    "minilm_rank": mini.index(pid) + 1 if pid in mini else None,
                    "qwen_dense_rank": qwen.index(pid) + 1 if pid in qwen else None,
                    **meta,
                }
                for pid, meta in zip(union, token_info, strict=True)
            )
            per_query.append(row)
            # Save completed scores so an interrupted run can still be audited.
            write_rows(staging / "scores.jsonl", score_rows)
            print(
                f"Scored {sid}: {len(union)} papers, {row['windows']} windows, {elapsed:.1f}s",
                flush=True,
            )
        profiles = list(per_query[0]["metrics"])
        summary = {
            p: {
                m: float(np.mean([r["metrics"][p][m] for r in per_query]))
                for m in per_query[0]["metrics"][p]
            }
            for p in profiles
        }
        for p, values in source["summary"].items():
            if set(summary[p]) != set(values) or any(
                abs(summary[p][metric] - value) > 1e-12 for metric, value in values.items()
            ):
                raise ValueError("Preserved baseline metrics changed")
            summary[p] = values  # preserve original serialization despite reduction roundoff
        comparisons = {
            f"{after}-{before}": {
                m: paired_bootstrap(
                    [r["metrics"][before][m] for r in per_query],
                    [r["metrics"][after][m] for r in per_query],
                )
                for m in ("recall@20", "ndcg@20")
            }
            for before, after in [("S2", R1), ("S2", R2), (R1, R2), (U0, R2), ("H1", R2)]
        }
        write_rows(staging / "per-query.jsonl", per_query)
        write_rows(staging / "rankings.jsonl", ranking_rows)
        report = {
            **protocol,
            "split": source["split"],
            "queries": len(tasks),
            "summary": summary,
            "paired_comparisons": comparisons,
            "scored_pairs": len(score_rows),
            "scored_windows": sum(r["windows"] for r in score_rows),
            "elapsed_seconds": time.perf_counter() - started,
            "limitations": [
                "Same five training queries and gold-inclusive pilot pool, not held-out results.",
                "Gold is survey citation membership, not exhaustive relevance annotation.",
                "Generic MS MARCO reranker; no tuning, no fine-tuning, no model selection on gold.",
                "Union has a larger candidate budget; U0 isolates its effect without reranking.",
                "R1 and R2 reuse shared scores; timing is union CPU scoring, not service latency.",
            ],
            "files": {p.name: sha256_file(p) for p in staging.iterdir() if p.is_file()},
        }
        (staging / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        staging.rename(output)
        return report


def main(argv: list[str] | None = None) -> int:
    """Run an offline experiment using a separately downloaded local model."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args(argv)
    report = run(args.pilot, args.model, args.output, args.batch_size)
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
