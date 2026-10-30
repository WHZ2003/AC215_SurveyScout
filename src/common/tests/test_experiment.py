"""End-to-end publication and ablation evaluation using only deterministic fake embeddings."""

import json

import pytest

from surveyscout_common.evaluation import evaluate, read_benchmark
from surveyscout_common.experiment import (
    DenseCache,
    build_bundle,
    bundle_qwen,
    load_bundle,
    verify_files,
    write_rows,
)
from surveyscout_common.manifest import sha256_file
from surveyscout_common.qwen import QwenEmbedder


class Mini:
    name = "minilm"
    dimension = 384

    def embed_documents(self, texts):
        return [[1.0, *([0.0] * 383)] for _ in texts]


def test_minilm_cache_batches_deduplicates_and_preserves_order(tmp_path):
    calls = []

    class Counting(Mini):
        def embed_documents(self, texts):
            calls.append(len(texts))
            return [[float(int(t) + 1), *([0.0] * 383)] for t in texts]

    cache = DenseCache(tmp_path, Counting())
    texts = [str(i) for i in range(130)] + ["2"]
    vectors = cache.embed_documents(texts)
    assert calls == [64, 64, 2]
    assert [v[0] for v in vectors] == [float(int(t) + 1) for t in texts]
    assert DenseCache(tmp_path).embed_documents(texts) == vectors


def fake_qwen(payload):
    return {
        "output": {
            "embeddings": [
                {
                    "text_index": i,
                    "embedding": [1.0, *([0.0] * 63)],
                    "sparse_embedding": [{"index": 2, "value": 1.0}],
                }
                for i, _ in enumerate(payload["input"]["texts"])
            ]
        }
    }


def seal(folder, **extra):
    manifest = {
        "files": {
            p.relative_to(folder).as_posix(): sha256_file(p)
            for p in folder.rglob("*")
            if p.is_file() and p.name != "manifest.json"
        },
        **extra,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


@pytest.fixture
def bundle(tmp_path):
    dataset, prepared, cache, output = [
        tmp_path / s for s in ["dataset", "prepared", "cache", "bundle"]
    ]
    (dataset / "train").mkdir(parents=True)
    (dataset / "evaluation/train").mkdir(parents=True)
    for name, obj in {
        "config.json": {"time_policy": "latest_before_cutoff"},
        "splits.json": {"train": ["s1", "s2"]},
        "excluded_survey_ids.json": ["s1", "s2"],
    }.items():
        (dataset / name).write_text(json.dumps(obj))
    tasks = [
        {"survey_id": sid, "question": "retrieval", "cutoff_date": "2023-01-01"}
        for sid in ["s1", "s2"]
    ]
    write_rows(dataset / "train/tasks.jsonl", tasks)
    write_rows(
        dataset / "evaluation/train/gold.jsonl",
        [{"survey_id": s, "gold_ids": ["a"]} for s in ["s1", "s2"]],
    )
    seal(dataset)
    prepared.mkdir()
    paper = {
        "arxiv_id": "a",
        "title": "retrieval",
        "abstract": "retrieval",
        "published": "2020-01-01",
        "updated": "2020-02-01",
        "primary_category": "cs.CL",
    }
    write_rows(prepared / "papers.jsonl", [paper])
    write_rows(prepared / "chunks.jsonl", [{"id": "a#0", "arxiv_id": "a", "text": "retrieval"}])
    seal(
        prepared,
        kind="retrieval-inputs",
        dataset_manifest_sha256=sha256_file(dataset / "manifest.json"),
    )
    mini = DenseCache(cache / "minilm", Mini())
    qwen = QwenEmbedder(cache / "qwen", 64, transport=fake_qwen)
    build_bundle(prepared, output, mini, qwen)
    mini.embed_query("retrieval")
    qwen.embed(["retrieval"], "query")
    return dataset, prepared, cache, output


def test_offline_end_to_end_eight_profiles_reference_and_bootstrap(bundle, tmp_path, monkeypatch):
    # Even an ambient opt-in must not turn the evaluator into a network client.
    monkeypatch.setenv("SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS", "true")

    def forbidden(*args, **kwargs):
        raise AssertionError("No network allowed")

    monkeypatch.setattr("urllib.request.build_opener", forbidden)
    dataset, _, cache, output = bundle
    report = evaluate(output, dataset, "train", cache, tmp_path / "results", bootstrap_samples=100)
    assert len(report["summary"]) == 9
    assert all(r["recall@20"] == 1 for r in report["summary"].values())
    assert report["paired_comparisons"]["H4-H1"]["recall@20"]["mean_delta"] == 0
    assert (tmp_path / "results/rankings.jsonl").is_file()
    with pytest.raises(FileExistsError):
        evaluate(output, dataset, "train", cache, tmp_path / "results")
    with pytest.raises(ValueError):
        evaluate(output, dataset, "train", cache, tmp_path / "another", depth=10)


def test_bundle_immutable_hash_verified_and_model_identity_preserved(bundle):
    _, prepared, cache, output = bundle
    engine, manifest = load_bundle(output)
    assert engine.matrices["qwen_dense"].shape == (1, 64)
    assert bundle_qwen(manifest, cache / "qwen").dimension == 64
    with pytest.raises(FileExistsError):
        build_bundle(
            prepared, output, DenseCache(cache / "minilm"), bundle_qwen(manifest, cache / "qwen")
        )
    (output / "chunks.jsonl").write_text("corrupted")
    with pytest.raises(ValueError, match="checksum"):
        load_bundle(output)
    with pytest.raises(ValueError, match="model"):
        bundle_qwen({"qwen": {"model": "different"}}, cache)


def test_cache_only_miss_and_corruption(tmp_path):
    cache = DenseCache(tmp_path)
    with pytest.raises(RuntimeError, match="cache miss"):
        cache.embed_query("q")
    generating = DenseCache(tmp_path, Mini())
    assert len(generating.embed_query("q")) == 384
    path = next(tmp_path.glob("*.json"))
    record = json.loads(path.read_text())
    record["vector"][0] = 0.5
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="checksum"):
        cache.embed_query("q")

    class Wrong(Mini):
        name = "hashing"

    with pytest.raises(ValueError, match="contract"):
        DenseCache(tmp_path, Wrong()).embed_query("new")

    class BadDimension(Mini):
        def embed_documents(self, texts):
            return [[1]]

    with pytest.raises(ValueError, match="dimension"):
        DenseCache(tmp_path, BadDimension()).embed_query("new")


def test_dataset_mismatch_tamper_and_gold_outside_corpus(bundle, tmp_path):
    dataset, _, cache, output = bundle
    path = dataset / "evaluation/train/gold.jsonl"
    write_rows(path, [{"survey_id": s, "gold_ids": ["missing"]} for s in ["s1", "s2"]])
    with pytest.raises(ValueError, match="release file"):
        read_benchmark(dataset, "train")
    seal(dataset)
    with pytest.raises(ValueError, match="differ"):
        evaluate(output, dataset, "train", cache, tmp_path / "results")
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["inputs"]["dataset_manifest_sha256"] = sha256_file(dataset / "manifest.json")
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="Gold outside"):
        evaluate(output, dataset, "train", cache, tmp_path / "results")
    assert not (tmp_path / "results").exists()


def test_manifest_paths_and_required_fields(bundle, tmp_path):
    dataset, _, _, output = bundle
    with pytest.raises(ValueError, match="split"):
        read_benchmark(dataset, "unknown")
    path = dataset / "manifest.json"
    path.write_text(json.dumps({"files": {}}))
    with pytest.raises(ValueError, match="required"):
        read_benchmark(dataset, "train")
    path = output / "manifest.json"
    path.write_text(json.dumps({"files": {"../outside": "anything"}}))
    with pytest.raises(ValueError, match="simple"):
        verify_files(output)
    path.write_text('{"files": {}}')
    with pytest.raises(ValueError, match="Empty"):
        verify_files(output)


def test_strict_minilm_rejects_truncation_before_inference():
    from types import SimpleNamespace

    from surveyscout_common.experiment import StrictMiniLMEmbedder

    called = []

    class Model:
        tokenizer = SimpleNamespace(
            encode=lambda t: SimpleNamespace(overflowing=[1] if t == "long" else [])
        )

        def _download_model_if_not_exists(self):
            pass

        def __call__(self, texts):
            called.extend(texts)
            return [[1.0] * 384 for _ in texts]

    # Avoid constructing a real ONNX object or downloading anything.
    embedder = object.__new__(StrictMiniLMEmbedder)
    embedder._model = Model()
    with pytest.raises(ValueError, match="256 tokens"):
        embedder.embed_documents(["short", "long"])
    assert called == []
    assert len(embedder.embed_query("short")) == 384
