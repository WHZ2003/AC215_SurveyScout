"""Offline experiment isolation, cache integrity, input coverage and contribution tests."""

import json
import socket
import sqlite3
from pathlib import Path

import pytest

from processor import controlled_rag as cr
from processor.controlled_validation import choose_tasks, select_pool
from processor.query_variants import variants
from processor.rerank import offline_only, rank_candidates
from surveyscout_common.experiment import read_rows
from tests import test_rerank as fixtures

local_model = fixtures.local_model


def config():
    return json.loads(
        (Path(__file__).parents[1] / "experiments/controlled-rag-v1.json").read_text()
    )


def test_complete_window_coverage_and_cache_identity(local_model, tmp_path):
    folder, batches = local_model
    cache = cr.ScoreCache(folder, tmp_path / "cache", config())
    papers = {"p": {"title": "ordinary", "abstract": "ordinary " * 900 + "relevant"}}
    scores, meta, timing = cache.score("query", ["p"], papers)
    assert scores["p"] == 9 and meta["p"]["windows"] > 1
    assert meta["p"]["uncovered_document_tokens"] == 0 and meta["p"]["query_preserved"]
    assert timing["fresh_pairs"] == 1
    count = len(batches)
    assert cache.score("query", ["p"], papers)[2]["cache_hits"] == 1
    assert len(batches) == count
    assert cache.score("query ordinary", ["p"], papers)[2]["fresh_pairs"] == 1
    papers["p"]["abstract"] = "ordinary"
    assert cache.score("query", ["p"], papers)[0]["p"] == 5
    path = next(
        p
        for p in (tmp_path / "cache").glob("*.json")
        if json.loads(p.read_text())["payload"]["metadata"]["document_tokens"] > 900
        and json.loads(p.read_text())["payload"]["metadata"]["query_tokens"] == 1
    )
    record = json.loads(path.read_text())
    record["payload"]["score"] = 1
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="Corrupt CE cache"):
        # Restore the exact input corresponding to the first cache key.
        papers["p"]["abstract"] = "ordinary " * 900 + "relevant"
        cache.score("query", ["p"], papers)


def test_no_retrieval_penalty_for_dense_only_candidate():
    mini = ["a", "b"]
    dense = ["b", "c"]
    values = {"a": 0.0, "b": 1.0, "c": 10.0}
    assert rank_candidates(sorted(set(mini) | set(dense)), values)[0] == "c"
    assert len(set(mini) | set(dense)) == 3


def test_query_only_templates_preserve_original_and_negation_probe():
    q = "How do sequence-to-sequence methods construct knowledge graphs?"
    pack = variants(q)
    assert pack["original"] == q and len(pack["subqueries"]) == 3
    assert "construct" in pack["rewrite"] and "not" in pack["negated"]
    unknown = "How can X avoid Y in directed A-to-B translation?"
    fallback = variants(unknown)
    assert all(unknown in v for v in [fallback["rewrite"], *fallback["subqueries"]])


def test_multiscore_ties_and_original_anchor():
    tables = {"original": {"a": 10, "b": 0}, **{f"sub{i}": {"a": 0, "b": 10} for i in range(3)}}
    assert cr.multi_scores(tables, ["a", "b"], 0.5) == {"a": 0.5, "b": 0.5}
    assert cr.percentiles({"a": 2.0, "b": 2.0}, ["a", "b"]) == {"a": 0.5, "b": 0.5}


def test_blind_packet_does_not_disclose_method_id_or_gold(tmp_path):
    cr.export_blind(
        tmp_path,
        [{"survey_id": "q", "question": "Question?"}],
        {"p": {"title": "Title", "abstract": "Abstract"}},
        [{"survey_id": "q", "profile": "C_ce_union", "paper_ids": ["p"]}],
    )
    packet = read_rows(tmp_path / "blind-papers.jsonl")
    assert set(packet[0]) == {"item", "question", "title", "abstract"}
    assert read_rows(tmp_path / "judgment-template.jsonl")[0]["grade"] is None
    assert read_rows(tmp_path / "blind-key-private.jsonl")[0]["arxiv_id"] == "p"


def test_bounds_and_network_guard():
    cfg = config()
    cr.check_config(cfg)
    cfg["paid_api"] = True
    with pytest.raises(ValueError):
        cr.check_config(cfg)
    with offline_only(), pytest.raises(RuntimeError, match="Network access"):
        socket.create_connection(("127.0.0.1", 8080))


def test_existing_selection_lock_cannot_be_overwritten(tmp_path):
    (tmp_path / "selection-lock.json").write_text("{}")
    with pytest.raises(FileExistsError, match="selection is immutable"):
        cr.train(
            tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, tmp_path / "second-run"
        )


def test_too_long_query_and_budget_fail_closed(local_model, tmp_path):
    folder, _ = local_model
    cfg = config()
    cfg["max_inference_pairs"] = 1
    cache = cr.ScoreCache(folder, tmp_path / "cache", cfg)
    paper = {"p": {"title": "ordinary", "abstract": "relevant"}}
    with pytest.raises(ValueError, match="too long"):
        cache.score("query " * 450, ["p"], paper)
    cache.score("query", ["p"], paper)
    with pytest.raises(ValueError, match="bound"):
        cache.score("query ordinary", ["p"], paper)


def test_end_to_end_dense_only_contribution_and_full_gold_denominator(local_model, tmp_path):
    folder, _ = local_model
    papers = {
        f"p{i:03d}": {"title": "ordinary", "abstract": "relevant" if i == 139 else "ordinary"}
        for i in range(140)
    }
    mini = list(papers)[:100]

    class Search:
        def retrieve(self, *args):
            return mini, {"total_seconds": 0.1}

    with offline_only():
        report = cr.experiment(
            [{"survey_id": "q", "question": "query", "cutoff_date": "2020-01-01"}],
            papers,
            Search(),
            {"q": list(papers)[40:]},
            {"corrected_full": {"q": {"p139", "not-in-pool"}}},
            config(),
            folder,
            tmp_path / "cache",
            tmp_path / "output",
        )
    assert report["summary"]["corrected_full"]["A_minilm"]["recall@20"] == 0
    assert report["summary"]["corrected_full"]["C_ce_union"]["recall@20"] == 0.5
    rows = read_rows(tmp_path / "output/per-query.jsonl")
    row = next(r for r in rows if r["profile"] == "C_ce_union")
    assert "p139" in row["new_candidate_gold_top20"]
    assert row["candidate_count"] == 140
    assert report["token_audit"]["lost_document_tokens"] == 0
    with pytest.raises(FileExistsError):
        cr.experiment(
            [], {}, Search(), {}, {}, config(), folder, tmp_path / "cache", tmp_path / "output"
        )


def test_validation_runs_only_locked_recipe(local_model, tmp_path):
    folder, _ = local_model
    papers = {f"p{i:03d}": {"title": "ordinary", "abstract": "relevant"} for i in range(100)}

    class Search:
        def retrieve(self, *args):
            return list(papers), {"total_seconds": 0.0}

    with offline_only():
        cr.experiment(
            [{"survey_id": "q", "question": "query", "cutoff_date": "2020-01-01"}],
            papers,
            Search(),
            {},
            {"corrected_full": {"q": {"p000"}}},
            config(),
            folder,
            tmp_path / "cache",
            tmp_path / "out",
            selection={"selected_local_arm": "D_mini_rewrite"},
        )
    assert {r["profile"] for r in read_rows(tmp_path / "out/rankings.jsonl")} == {
        "A_minilm",
        "B_ce_minilm",
        "D_mini_rewrite",
    }
    assert {r["query_name"] for r in read_rows(tmp_path / "out/scores.jsonl")} == {
        "original",
        "rewrite",
    }


def test_gold_blind_pool_filters_and_deterministic_selection():
    cfg = config()
    cfg["validation_lexical_per_query_variant"] = 2
    cfg["validation_random_papers"] = 2
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE papers(id,title,abstract,published,updated,primary_category)")
    db.execute("CREATE VIRTUAL TABLE papers_fts USING fts5(title,abstract)")
    for i, updated in enumerate(["2019-01-01", "2020-01-01", "2019-02-01", "2019-02-01"]):
        db.execute(
            "INSERT INTO papers VALUES(?,?,?,?,?,?)",
            (f"p{i}", "healthcare", "models", "2019-01-01", updated, "cs.CL"),
        )
        db.execute("INSERT INTO papers_fts VALUES(?,?)", ("healthcare", "models"))
    tasks = [{"survey_id": "q", "question": "healthcare models", "cutoff_date": "2020-01-01"}]
    first = select_pool(db, tasks, frozenset({"p2"}), cfg)
    assert {p["arxiv_id"] for p in first[0]} == {"p0", "p3"}
    assert first == select_pool(db, tasks, frozenset({"p2"}), cfg)
    cfg["validation_ids"] = ["q"]
    cfg["validation_queries"] = 1
    assert choose_tasks(tasks, cfg) == tasks
    cfg["validation_ids"] = ["other"]
    with pytest.raises(ValueError, match="membership"):
        choose_tasks(tasks, cfg)
