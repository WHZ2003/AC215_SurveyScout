import json
import socket

import pytest

from processor import gold_repair
from processor import task_scope as s
from surveyscout_common.evaluation import metrics
from surveyscout_common.experiment import read_rows, write_rows
from surveyscout_common.manifest import sha256_file
from tests import test_gold_repair as fixtures

repair_inputs = fixtures.repair_inputs
seal = fixtures.seal

NLP = "How do neuro-symbolic methods support natural language processing?"
KG = "How do sequence-to-sequence methods construct knowledge graphs?"


@pytest.mark.parametrize(
    "query,title,abstract,expected",
    [
        (
            NLP,
            "Neuro-symbolic natural language inference",
            "We combine logic and neural models.",
            1,
        ),
        (
            NLP,
            "A relational learning framework",
            "Neural-symbolic representations combine learning with logic. "
            "We present a framework designed for NLP scenarios.",
            1,
        ),
        (NLP, "Neuro-symbolic workloads and hardware", "We characterize accelerators.", -1),
        (
            NLP,
            "Neuro-symbolic visual reasoning",
            "We study question answering using logic and symbolic reasoning.",
            1,
        ),
        (
            NLP,
            "Neuro-symbolic learning foundations",
            "We describe general learning and reasoning.",
            0,
        ),
        (NLP, "A SAT solver", "We solve satisfiability problems.", -1),
        (KG, "Graph-to-text generation", "We use a knowledge graph to generate reviews.", -1),
        (
            KG,
            "Text-to-graph generation",
            "We use sequence-to-sequence models for knowledge graph construction.",
            1,
        ),
        (
            KG,
            "Question answering over knowledge graphs",
            "We propose a generative model for knowledge graph completion and question answering.",
            1,
        ),
        (KG, "Membership inference attacks on knowledge graphs", "We study privacy attacks.", -1),
        (KG, "Question answering over knowledge graphs", "We produce SPARQL queries.", -1),
        (KG, "Knowledge graph representations", "We study entity embeddings for alignment.", 0),
        (KG, "Relation extraction", "We present an encoder-decoder for relation extraction.", 1),
        (
            "Neuro-symbolic mathematical reasoning",
            "Neuro-symbolic natural language inference",
            "Logical models.",
            0,
        ),
    ],
)
def test_frozen_task_scope_rules(query, title, abstract, expected):
    f = s.task_match(query, title, abstract)
    assert f["task_match"] == expected
    for key in ["positive_evidence", "negative_evidence", "context_evidence"]:
        for e in f[key]:
            assert e["sentence"] in (title if e["source"] == "title" else abstract)


def test_prior_missing_routes_candidate_independence_and_ties():
    mini, dense = {"a": 1, "b": 20}, {"b": 3, "c": 1}
    assert s.prior("a", mini, dense) == pytest.approx(0.7)
    assert s.prior("c", mini, dense) == pytest.approx(0.3)
    f = {
        p: {"prior": s.prior(p, mini, dense), "task_match": t}
        for p, t in [("a", 0), ("b", 1), ("c", -1)]
    }
    assert s.rank(f, ["b", "a"], 0) == ["b", "a"]
    assert s.rank(f, ["c", "b", "a"], 0.2) == ["b", "a", "c"]
    equal = {p: {"prior": 0.5, "task_match": 0} for p in ["a", "b"]}
    assert s.rank(equal, ["b", "a"], 0) == ["a", "b"]
    with pytest.raises(ValueError):
        s.rank(f, ["a", "a"], 0)
    with pytest.raises(ValueError):
        s.rank(f, ["a"], 0.3)


def test_full_run_preserves_inputs_six_cells_protocol_and_network(
    repair_inputs, tmp_path, monkeypatch
):
    pilot, release, corpus, refs = repair_inputs
    papers = read_rows(pilot / "bundle/papers.jsonl")
    for p in papers:
        p["abstract"] = "We evaluate general retrieval methods."
    write_rows(pilot / "bundle/papers.jsonl", papers)
    seal(pilot / "bundle", version_id="b")
    for folder in [release, pilot / "dataset"]:
        tasks = read_rows(folder / "train/tasks.jsonl")
        tasks[0]["question"] = NLP
        write_rows(folder / "train/tasks.jsonl", tasks)
        m = json.loads((folder / "manifest.json").read_text())
        if folder == release:
            audit = read_rows(folder / "audit/surveys.jsonl")
            audit[0]["question"] = NLP
            write_rows(folder / "audit/surveys.jsonl", audit)
        seal(folder, **{k: v for k, v in m.items() if k != "files"})
    for folder in [pilot / "results", pilot / "rerank-minilm-l6-v2"]:
        m = json.loads((folder / "report.json").read_text())
        rows = read_rows(folder / "rankings.jsonl")
        ids = list(reversed(rows[0]["paper_ids"]))
        rows.append({"survey_id": "s", "profile": "S4", "paper_ids": ids})
        write_rows(folder / "rankings.jsonl", rows)
        m["summary"]["S4"] = metrics(ids, {"1901.00000"}, s.KS)
        m["dataset_manifest_sha256"] = sha256_file(pilot / "dataset/manifest.json")
        if folder.name == "rerank-minilm-l6-v2":
            m["source_report_sha256"] = sha256_file(pilot / "results/report.json")
        seal(folder, "report.json", **{k: v for k, v in m.items() if k != "files"})
    repaired = tmp_path / "repaired"
    gold_repair.run(pilot, release, corpus, refs, repaired)
    before = {
        p: sha256_file(p) for folder in [pilot, repaired] for p in folder.rglob("*") if p.is_file()
    }
    original = s.task_match
    out = tmp_path / "scope"

    def guarded(*args):
        assert (tmp_path / "scope.building/protocol.json").exists()
        with pytest.raises(RuntimeError, match="Network disabled"):
            socket.create_connection(("example.invalid", 443))
        return original(*args)

    monkeypatch.setattr(s, "task_match", guarded)
    r = s.run(pilot, repaired, out)
    assert len(r["summary"]["corrected_full"]) == 6
    ranks = read_rows(out / "rankings.jsonl")
    assert len(ranks) == 6 and all(len(x["paper_ids"]) == 100 for x in ranks)
    assert all(sha256_file(p) == digest for p, digest in before.items())
    assert r["per_query"][0]["feature_counts"] == {0: 100}
    gold_repair._verify(out, "report.json")
    assert r["protocol_sha256"] == sha256_file(out / "protocol.json")
    with pytest.raises(FileExistsError):
        s.run(pilot, repaired, out)
