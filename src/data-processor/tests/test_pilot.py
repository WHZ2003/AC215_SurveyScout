import json
import sqlite3

import pytest

from processor import pilot
from surveyscout_common.experiment import read_rows, verify_files
from surveyscout_common.qwen import QwenEmbedder
from tests import test_experiment as fixtures

frozen = fixtures.frozen


def test_pilot_preparation_is_frozen_readonly_and_train_only(frozen, tmp_path):
    corpus, dataset = frozen
    with sqlite3.connect(corpus) as db:
        db.execute(
            "CREATE VIRTUAL TABLE papers_fts USING "
            "fts5(title, abstract, content='papers', content_rowid='rowid')"
        )
        db.execute("INSERT INTO papers_fts(papers_fts) VALUES ('rebuild')")
    root = tmp_path / "pilot"
    manifest = pilot.prepare_pilot(corpus, dataset, root, count=1, lexical=2, random_count=2)
    assert manifest["pilot"]["queries"] == 1
    assert manifest["pilot"]["gold_union"] == 1
    assert manifest["papers"] == 1
    assert manifest == verify_files(root / "inputs")
    assert [t["survey_id"] for t in read_rows(root / "dataset/train/tasks.jsonl")] == ["s"]
    assert not (root / "dataset/test").exists()
    with pytest.raises(FileExistsError):
        pilot.prepare_pilot(corpus, dataset, root, count=1)
    with pytest.raises(ValueError, match="bounds"):
        pilot.prepare_pilot(corpus, dataset, tmp_path / "invalid", count=0)


def test_pilot_runner_with_fake_models_produces_real_report(frozen, tmp_path, monkeypatch):
    corpus, dataset = frozen
    root, cache = tmp_path / "pilot", tmp_path / "cache"
    pilot.prepare_pilot(corpus, dataset, root, count=1, lexical=0, random_count=0)
    with pytest.raises(ValueError, match="allow-paid"):
        pilot.run_pilot(root, cache, tmp_path / ".env", tmp_path / "models", False)

    class Mini:
        name, dimension = "minilm", 384

        def embed_documents(self, texts):
            return [[1.0] * 384 for _ in texts]

    calls = []

    def transport(payload):
        calls.append(payload)
        return {
            "request_id": f"fake-{len(calls)}",
            "usage": {"total_tokens": 7},
            "output": {
                "embeddings": [
                    {
                        "text_index": i,
                        "embedding": [1.0] * 64,
                        "sparse_embedding": [{"index": 2, "value": 1.0}],
                    }
                    for i, _ in enumerate(payload["input"]["texts"])
                ]
            },
        }

    monkeypatch.setattr(pilot, "StrictMiniLMEmbedder", Mini)
    # Patch the factory, not the request method: an accidental evaluator request must still fail.
    monkeypatch.setattr(
        QwenEmbedder,
        "from_env",
        classmethod(lambda cls, cache, **kw: cls(cache, dimension=64, transport=transport)),
    )
    report = pilot.run_pilot(root, cache, tmp_path / ".env", tmp_path / "models", True)
    assert report["queries"] == 1 and report["summary"]["H4"]["recall@20"] == 1
    usage = json.loads((root / "usage.json").read_text())
    assert usage["total_tokens"] == 7 * len(calls)
    assert (root / "bundle/qwen.npy").exists()
    before = len(calls)
    with pytest.raises(FileExistsError):
        pilot.run_pilot(root, cache, tmp_path / ".env", tmp_path / "models", True)
    assert len(calls) == before


def test_cli_requires_paths_and_explicit_paid_opt_in(monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        pilot.main(["prepare", "--root", str(tmp_path)])
    seen = []
    monkeypatch.setattr(pilot, "prepare_pilot", lambda *a: seen.append(a) or {"ok": True})
    assert pilot.main(["prepare", "--root", str(tmp_path), "--corpus", "c", "--dataset", "d"]) == 0
    monkeypatch.setattr(pilot, "run_pilot", lambda *a: seen.append(a) or {"ok": True})
    assert (
        pilot.main(
            [
                "run",
                "--root",
                str(tmp_path),
                "--cache",
                "cache",
                "--env-file",
                "env",
                "--model-dir",
                "model",
            ]
        )
        == 0
    )
    assert seen[-1][-1] is False
