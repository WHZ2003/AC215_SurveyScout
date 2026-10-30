import json
import sqlite3
from pathlib import Path

import pytest

from processor import experiment
from surveyscout_common.experiment import read_rows, verify_files, write_rows
from surveyscout_common.manifest import sha256_file


@pytest.fixture
def frozen(tmp_path):
    dataset = tmp_path / "v1"
    (dataset / "train").mkdir(parents=True)
    (dataset / "evaluation/train").mkdir(parents=True)
    config = {
        "time_policy": "latest_before_cutoff",
        "categories": ["cs.CL"],
        "corpus_start": "2010-01-01",
        "corpus_end": "2023-01-01",
    }
    for name, value in [
        ("config.json", config),
        ("splits.json", {"train": ["s"]}),
        ("excluded_survey_ids.json", ["s"]),
    ]:
        (dataset / name).write_text(json.dumps(value))
    write_rows(
        dataset / "train/tasks.jsonl",
        [{"survey_id": "s", "question": "retrieval", "cutoff_date": "2023-01-01"}],
    )
    write_rows(dataset / "evaluation/train/gold.jsonl", [{"survey_id": "s", "gold_ids": ["a"]}])
    manifest = {
        "files": {
            p.relative_to(dataset).as_posix(): sha256_file(p)
            for p in dataset.rglob("*")
            if p.is_file()
        },
        "corpus_source_sha256": "source",
        "corpus_rows": 1,
        "config": config,
    }
    (dataset / "manifest.json").write_text(json.dumps(manifest))
    corpus = tmp_path / "corpus.sqlite"
    with sqlite3.connect(corpus) as db:
        db.execute("CREATE TABLE metadata(key TEXT, value TEXT)")
        db.execute(
            "INSERT INTO metadata VALUES (?, ?)",
            ("manifest", json.dumps({"source_sha256": "source", "config": config})),
        )
        db.execute(
            "CREATE TABLE papers(id TEXT, title TEXT, abstract TEXT, "
            "published TEXT, updated TEXT, primary_category TEXT)"
        )
        db.execute(
            "INSERT INTO papers VALUES (?, ?, ?, ?, ?, ?)",
            ("a", "retrieval", "neural search " * 20, "2020-01-01", "2020-02-01", "cs.CL"),
        )
    return corpus, dataset


def test_prepare_read_only_reproducible_no_gold(frozen, tmp_path):
    corpus, dataset = frozen
    before = sha256_file(corpus)
    output = tmp_path / "prepared"
    manifest = experiment.prepare(corpus, dataset, output, 80, 10)
    assert sha256_file(corpus) == before
    assert manifest["papers"] == 1 and manifest["chunks"] > 1
    assert manifest == verify_files(output)
    assert all(set(r) == {"id", "arxiv_id", "text"} for r in read_rows(output / "chunks.jsonl"))
    assert experiment.prepare(corpus, dataset, tmp_path / "again", 80, 10) == manifest
    with pytest.raises(FileExistsError):
        experiment.prepare(corpus, dataset, output)
    assert (
        experiment.main(
            [
                "prepare",
                "--corpus",
                str(corpus),
                "--dataset",
                str(dataset),
                "--output",
                str(tmp_path / "cli"),
            ]
        )
        == 0
    )


@pytest.mark.parametrize(
    "field,value",
    [("corpus_source_sha256", "different"), ("corpus_rows", 2), ("config", {"categories": []})],
)
def test_prepare_rejects_mismatched_release(frozen, tmp_path, field, value):
    corpus, dataset = frozen
    path = dataset / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest[field] = value
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="differ"):
        experiment.prepare(corpus, dataset, tmp_path / "prepared")


def test_cli_encode_offline_default_even_with_ambient_key(monkeypatch, tmp_path):
    monkeypatch.setenv("SURVEYSCOUT_ALLOW_PAID_EMBEDDINGS", "true")
    calls = []

    def build(prepared, output, mini, qwen):
        calls.append((mini.embedder, qwen.allow_network))
        return {"ok": True}

    monkeypatch.setattr(experiment, "build_bundle", build)
    args = ["encode", "--prepared", "unused", "--output", "unused", "--cache", str(tmp_path)]
    experiment.main(args)
    assert calls == [(None, False)]
    monkeypatch.setattr(experiment, "StrictMiniLMEmbedder", lambda: "fake-local")
    experiment.main([*args, "--allow-paid-api", "--generate-minilm"])
    assert calls[-1] == ("fake-local", True)  # only inspects flags, never calls the client


def test_query_encoding_and_evaluation_cli(frozen, tmp_path, monkeypatch):
    _, dataset = frozen
    cached = []
    manifest = {"inputs": {"dataset_manifest_sha256": sha256_file(dataset / "manifest.json")}}
    monkeypatch.setattr(experiment, "load_bundle", lambda _: (None, manifest))

    class Mini:
        def __init__(self, *args):
            pass

        def embed_documents(self, texts):
            cached.append(("mini", texts))

    class Qwen:
        def embed(self, texts, kind):
            cached.append((kind, texts))

    monkeypatch.setattr(experiment, "DenseCache", Mini)
    monkeypatch.setattr(
        experiment, "bundle_qwen", lambda m, c, enabled: Qwen() if not enabled else None
    )
    args = [
        "encode-queries",
        "--bundle",
        "unused",
        "--dataset",
        str(dataset),
        "--split",
        "train",
        "--cache",
        str(tmp_path),
    ]
    assert experiment.main(args) == 0
    assert cached == [("mini", ["retrieval"]), ("query", ["retrieval"])]
    manifest["inputs"]["dataset_manifest_sha256"] = "wrong"
    with pytest.raises(ValueError, match="differs"):
        experiment.main(args)
    seen = []
    monkeypatch.setattr(experiment, "evaluate", lambda *a: seen.append(a) or {"ok": True})
    args[0] = "evaluate"
    experiment.main([*args, "--output", str(tmp_path / "result")])
    assert seen[0][0] == Path("unused") and seen[0][-2:] == (100, 60)
