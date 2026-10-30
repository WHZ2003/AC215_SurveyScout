import json
import socket
from types import SimpleNamespace

import numpy as np
import pytest
from tokenizers import Tokenizer, models, pre_tokenizers, processors

from processor import rerank
from surveyscout_common.evaluation import metrics
from surveyscout_common.experiment import read_rows, write_rows
from surveyscout_common.manifest import sha256_file


@pytest.fixture
def local_model(tmp_path, monkeypatch):
    folder = tmp_path / "model"
    (folder / "onnx").mkdir(parents=True)
    tokenizer = Tokenizer(
        models.WordLevel(
            {
                "[PAD]": 0,
                "[UNK]": 1,
                "[CLS]": 2,
                "[SEP]": 3,
                "query": 4,
                "ordinary": 5,
                "relevant": 9,
            },
            unk_token="[UNK]",
        )
    )
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.post_processor = processors.BertProcessing(("[SEP]", 3), ("[CLS]", 2))
    tokenizer.save(str(folder / "tokenizer.json"))
    (folder / "onnx/model.onnx").write_bytes(b"fake model for injected session")
    (folder / "config.json").write_text(
        json.dumps(
            {
                "model_type": "bert",
                "max_position_embeddings": 512,
                "pad_token_id": 0,
            }
        )
    )
    (folder / "model-manifest.json").write_text(
        json.dumps(
            {
                "model": "test",
                "revision": "test-revision",
                "files": {
                    p.relative_to(folder).as_posix(): sha256_file(p)
                    for p in folder.rglob("*")
                    if p.is_file()
                },
            }
        )
    )
    batches = []

    class Session:
        def __init__(self, *args, **kwargs):
            assert kwargs["providers"] == ["CPUExecutionProvider"]

        def get_inputs(self):
            return [
                SimpleNamespace(name=n) for n in ("input_ids", "attention_mask", "token_type_ids")
            ]

        def run(self, _, inputs):
            batches.append(inputs)
            assert all(v.dtype == np.int64 for v in inputs.values())
            assert inputs["input_ids"].shape[1] <= 512
            scores = (inputs["input_ids"] * inputs["token_type_ids"]).max(axis=1)
            return [scores.astype(np.float32).reshape(-1, 1)]

    monkeypatch.setattr(rerank.ort, "InferenceSession", Session)
    return folder, batches


def test_windowing_preserves_tail_and_deduplicates_paper_scores(local_model):
    folder, batches = local_model
    scorer = rerank.OnnxReranker(folder, batch_size=2)
    # The only high-scoring token lies beyond the initial 512-token window.
    scores, info = scorer.score("query", ["ordinary " * 900 + "relevant", "ordinary"])
    assert scores == [9.0, 5.0]
    assert info[0]["windows"] > 1 and info[0]["pair_tokens"] > 512
    assert info[1]["windows"] == 1
    assert len(batches) > 1
    assert any((b["attention_mask"] == 0).any() for b in batches)
    for batch in batches:
        for ids in batch["input_ids"]:
            assert ids[:3].tolist() == [2, 4, 3]  # repeat the complete query in each window
    with pytest.raises(ValueError, match="Query too long"):
        scorer.score("query " * 500, ["ordinary"])
    with pytest.raises(ValueError, match="Nonempty"):
        scorer.score("", ["ordinary"])


def test_corrupt_weights_rejected_and_network_block_restored(local_model):
    folder, _ = local_model
    (folder / "onnx/model.onnx").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        rerank.OnnxReranker(folder)
    original = socket.create_connection
    with rerank.offline_only(), pytest.raises(RuntimeError, match="disabled"):
        socket.create_connection(("example.com", 443))
    assert socket.create_connection is original


def test_rank_candidates_is_subset_only_deterministic_and_rejects_invalid():
    scores = {"a": 1.0, "b": 1.0, "outside": 100.0}
    assert rerank.rank_candidates(["b", "a"], scores) == ["a", "b"]
    with pytest.raises(ValueError):
        rerank.rank_candidates(["a", "a"], scores)
    with pytest.raises(ValueError):
        rerank.rank_candidates(["a"], {"a": float("nan")})


def test_two_candidate_groups_share_scores_and_preserve_baseline(tmp_path, monkeypatch):
    root = tmp_path / "pilot"
    (root / "results").mkdir(parents=True)
    (root / "results/report.json").write_text("{}")
    task = {"survey_id": "s", "question": "query", "cutoff_date": "2024-01-01"}
    papers = {p: {"title": p, "abstract": "text"} for p in ("a", "b", "c")}
    gold = {"s": {"c"}}
    baseline = {
        p: metrics(ids, gold["s"], rerank.KS)
        for p, ids in [("S2", ["a", "b"]), ("S4", ["b", "c"]), ("H1", ["a", "b"])]
    }
    source = {
        "summary": baseline,
        "split": "train",
        "files": {},
        "dataset_manifest_sha256": "frozen",
        "bundle_version": "bundle",
    }
    # The source mean may use a different floating-point reduction order.
    source["summary"] = json.loads(json.dumps(baseline))
    source["summary"]["S2"]["recall@20"] += 1e-17
    calls = []

    class Scorer:
        identity = {"model": "fake-local"}

        def __init__(self, *args):
            pass

        def score(self, query, texts):
            calls.append((query, texts))
            # The model sees text only; neither labels nor source ranks enter scoring.
            assert texts == ["a\n\ntext", "b\n\ntext", "c\n\ntext"]
            with pytest.raises(RuntimeError, match="disabled"):
                socket.create_connection(("example.com", 443))
            return [0.1, 0.2, 0.9], [{"pair_tokens": 10, "windows": 1}] * 3

    monkeypatch.setattr(rerank, "OnnxReranker", Scorer)
    monkeypatch.setattr(
        rerank,
        "load_inputs",
        lambda _: (
            papers,
            [task],
            gold,
            {"s": {"metrics": baseline}},
            {("s", "S2"): ["a", "b"], ("s", "S4"): ["b", "c"]},
            source,
        ),
    )
    output = tmp_path / "reranked"
    report = rerank.run(root, tmp_path / "model", output)
    assert len(calls) == 1 and report["scored_pairs"] == 3
    assert report["paid_api_calls"] == 0 and report["network_disabled"]
    assert report["summary"]["S2"] == source["summary"]["S2"]
    assert report["summary"][rerank.R1]["recall@20"] == 0
    assert report["summary"][rerank.R2]["recall@20"] == 1
    rankings = {r["profile"]: r["paper_ids"] for r in read_rows(output / "rankings.jsonl")}
    assert rankings[rerank.R1] == ["b", "a"]
    assert rankings[rerank.R2] == ["c", "b", "a"]
    assert set(rankings[rerank.U0]) == {"a", "b", "c"}
    with pytest.raises(FileExistsError):
        rerank.run(root, tmp_path / "model", output)
    for name, digest in report["files"].items():
        assert sha256_file(output / name) == digest


def test_frozen_source_integrity_and_time_filter_are_enforced(tmp_path, monkeypatch):
    root = tmp_path / "pilot"
    (root / "results").mkdir(parents=True)
    (root / "dataset").mkdir()
    (root / "dataset/manifest.json").write_text("{}")
    dataset_hash = sha256_file(root / "dataset/manifest.json")
    papers = {"a": {"arxiv_id": "a", "published": "2020-01-01", "updated": "2020-01-01"}}
    bundle = {"version_id": "bundle", "inputs": {"dataset_manifest_sha256": dataset_hash}}
    task = {"survey_id": "s", "question": "query", "cutoff_date": "2023-01-01"}
    monkeypatch.setattr(rerank, "load_bundle", lambda _: (SimpleNamespace(papers=papers), bundle))
    monkeypatch.setattr(
        rerank, "read_benchmark", lambda *args: ([task], {"s": {"a"}}, frozenset({"s"}))
    )
    values = metrics(["a"], {"a"}, rerank.KS)
    write_rows(
        root / "results/per-query.jsonl",
        [{"survey_id": "s", "metrics": {"S2": values, "S4": values}}],
    )
    write_rows(
        root / "results/rankings.jsonl",
        [{"survey_id": "s", "profile": p, "hits": [{"arxiv_id": "a"}]} for p in ("S2", "S4")],
    )
    report = {
        "dataset_manifest_sha256": dataset_hash,
        "bundle_version": "bundle",
        "split": "train",
        "files": {p.name: sha256_file(p) for p in (root / "results").iterdir()},
    }
    (root / "results/report.json").write_text(json.dumps(report))
    assert rerank.load_inputs(root)[4]["s", "S2"] == ["a"]
    papers["a"]["updated"] = task["cutoff_date"]
    with pytest.raises(ValueError, match="Ineligible gold"):
        rerank.load_inputs(root)
    papers["a"]["updated"] = "2020-01-01"
    with (root / "results/rankings.jsonl").open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="checksum"):
        rerank.load_inputs(root)
    report["bundle_version"] = "different"
    (root / "results/report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="match the frozen"):
        rerank.load_inputs(root)


def test_cli_is_local_only(monkeypatch, tmp_path):
    calls = []

    def run(*args):
        calls.append(args)
        return {"summary": {}}

    monkeypatch.setattr(rerank, "run", run)
    assert (
        rerank.main(
            [
                "--pilot",
                str(tmp_path),
                "--model",
                str(tmp_path),
                "--output",
                str(tmp_path / "results"),
            ]
        )
        == 0
    )
    assert calls == [(tmp_path, tmp_path, tmp_path / "results", 16)]
