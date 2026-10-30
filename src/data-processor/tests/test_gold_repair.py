import json
import socket
import sqlite3

import pytest

from processor import gold_repair as g
from surveyscout_common.evaluation import metrics
from surveyscout_common.experiment import write_rows
from surveyscout_common.manifest import sha256_file


def paper(pid, title, updated="2020-01-01"):
    return {"arxiv_id": pid, "title": title, "published": "2019-01-01", "updated": updated}


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://arxiv.org/pdf/2505.23754v2.pdf", "2505.23754"),
        ("arXiv:cs/9901001v3", "cs/9901001"),
        (None, None),
        ("broken", None),
    ],
)
def test_original_identifier_contract(value, expected):
    assert g.canonical_id(value) == expected


def test_title_match_handles_hyphenation_unicode_and_removed_spaces():
    title = "DeepTheorem: Advancing LLM Reasoning for Theorem Proving Through Natural Language"
    papers = {"2505.23754": paper("2505.23754", title)}
    for ref in [
        "“DeepTheorem: Ad-vancing LLM reasoning for theorem proving through natural language,”",
        title.replace(" ", ""),
        title.upper(),
    ]:
        result = g.resolve({"title": ref}, papers, g.title_index(papers))
        assert result["status"] == "resolved" and result["paper_id"] == "2505.23754"
    assert g.title_key("Classiﬁcation") == g.title_key("Classification")
    assert g.title_key("生成模型") != ""


def test_refuses_ambiguous_short_year_conflict_and_fuzzy_titles():
    title = "Reliable Mathematical Proof Generation with Large Language Models"
    papers = {
        "1901.00001": paper("1901.00001", title),
        "1901.00002": paper("1901.00002", title.upper()),
        "1901.00003": paper("1901.00003", "Deep Learning"),
    }
    index = g.title_index(papers)
    assert g.resolve({"title": title}, papers, index)["status"] == "ambiguous_title_review"
    assert g.resolve({"title": "Deep Learning"}, papers, index)["status"] == "short_title_review"
    del papers["1901.00002"]
    index = g.title_index(papers)
    assert (
        g.resolve({"title": title, "year": 2015}, papers, index)["status"] == "year_conflict_review"
    )
    assert g.resolve({"title": title + " revised"}, papers, index)["status"] == "unmatched_title"
    # Never overwrite an explicit ID with a title-based guess, even if the ID is outside corpus.
    assert (
        g.resolve({"arxiv_id": "1901.99999", "title": title}, papers, index)["paper_id"]
        == "1901.99999"
    )


def test_preserves_dates_exclusions_duplicates_and_legacy_gold():
    papers = {
        f"1901.{i:05}": paper(
            f"1901.{i:05}", f"Reliable Scientific Retrieval with Neural Model Number {i}"
        )
        for i in range(5)
    }
    papers["1901.00002"]["updated"] = "2021-01-01"
    papers["1901.00004"]["published"] = "2021-01-01"
    refs = [{"arxiv_id": "1901.00000"}] + [{"title": p["title"]} for p in papers.values()]
    refs.append(refs[2])
    survey = {"id": "s", "cutoff_date": "2021-01-01"}
    corrected, audit = g.repair_survey(
        survey, refs, {"1901.00000"}, papers, g.title_index(papers), frozenset({"1901.00003"})
    )
    assert corrected == {"1901.00000", "1901.00001"}
    assert sum(r["status"] == "ineligible_date_or_survey" for r in audit) == 3
    with pytest.raises(ValueError, match="cannot be reproduced"):
        g.repair_survey(survey, refs, {"1901.00001"}, papers, g.title_index(papers), frozenset())


def test_corrected_denominator_and_k_specific_rankings():
    ranks = {("s", "A0", 1): ["a"], ("s", "A0", 2): ["b", "c"]}
    old = g._score(ranks, {"s": {"a"}})
    new = g._score(ranks, {"s": {"a", "b", "outside_pool"}})
    assert old["A0"]["recall@1"] == 1 and old["A0"]["recall@2"] == 0
    assert new["A0"]["recall@1"] == new["A0"]["recall@2"] == 1 / 3


def seal(folder, name="manifest.json", **meta):
    data = {
        **meta,
        "files": {
            p.relative_to(folder).as_posix(): sha256_file(p)
            for p in folder.rglob("*")
            if p.is_file() and p.name != name
        },
    }
    (folder / name).write_text(json.dumps(data))
    return data


@pytest.fixture
def repair_inputs(tmp_path):
    release, pilot, refs = [tmp_path / n for n in ["release", "pilot", "references"]]
    corpus = tmp_path / "corpus.sqlite"
    refs.mkdir()
    ids = [f"1901.{i:05}" for i in range(101)]
    papers = [
        paper(pid, f"Reliable Scientific Retrieval with Neural Model Number {i}")
        for i, pid in enumerate(ids)
    ]
    ref_file = refs / "s.json"
    ref_file.write_text(
        json.dumps(
            {
                "survey_id": "s",
                "complete": True,
                "references": [
                    {"arxiv_id": ids[0]},
                    {"title": papers[1]["title"]},
                    {"title": papers[100]["title"]},
                ],
            }
        )
    )
    task = {"survey_id": "s", "question": "retrieval", "cutoff_date": "2021-01-01"}
    config = {
        "time_policy": "latest_before_cutoff",
        "categories": ["cs.CL"],
        "corpus_start": "2018-01-01",
        "corpus_end": "2022-01-01",
    }
    for d in (release, pilot / "dataset"):
        (d / "train").mkdir(parents=True)
        (d / "evaluation/train").mkdir(parents=True)
        write_rows(d / "train/tasks.jsonl", [task])
        write_rows(d / "evaluation/train/gold.jsonl", [{"survey_id": "s", "gold_ids": [ids[0]]}])
        for name, val in {
            "config": config,
            "splits": {"train": ["s"]},
            "excluded_survey_ids": ["s"],
        }.items():
            (d / f"{name}.json").write_text(json.dumps(val))
    (release / "audit").mkdir()
    write_rows(
        release / "audit/surveys.jsonl",
        [
            {
                "id": "s",
                "question": "retrieval",
                "cutoff_date": task["cutoff_date"],
                "reference_sha256": sha256_file(ref_file),
            }
        ],
    )
    seal(release, corpus_source_sha256="source", corpus_rows=101, config=config)
    seal(pilot / "dataset")
    with sqlite3.connect(corpus) as db:
        db.execute("CREATE TABLE metadata(key TEXT,value TEXT)")
        db.execute(
            "INSERT INTO metadata VALUES (?,?)",
            ("manifest", json.dumps({"source_sha256": "source", "config": config})),
        )
        db.execute("CREATE TABLE papers(id TEXT,title TEXT,published TEXT,updated TEXT)")
        db.executemany(
            "INSERT INTO papers VALUES (?,?,?,?)",
            [(p["arxiv_id"], p["title"], p["published"], p["updated"]) for p in papers],
        )
    bundle = pilot / "bundle"
    bundle.mkdir()
    write_rows(bundle / "papers.jsonl", papers[:100])
    seal(bundle, version_id="b")
    baseline = pilot / "results"
    baseline.mkdir()
    write_rows(
        baseline / "rankings.jsonl", [{"survey_id": "s", "profile": "S2", "paper_ids": ids[:100]}]
    )
    summary = {"S2": metrics(ids[:100], {ids[0]}, g.KS)}
    seal(
        baseline,
        "report.json",
        dataset_manifest_sha256=sha256_file(pilot / "dataset/manifest.json"),
        bundle_version="b",
        summary=summary,
    )
    rerank = pilot / "rerank-minilm-l6-v2"
    rerank.mkdir()
    write_rows(
        rerank / "rankings.jsonl", [{"survey_id": "s", "profile": "S2", "paper_ids": ids[:100]}]
    )
    seal(
        rerank,
        "report.json",
        dataset_manifest_sha256=sha256_file(pilot / "dataset/manifest.json"),
        bundle_version="b",
        source_report_sha256=sha256_file(baseline / "report.json"),
        summary=summary,
    )
    return pilot, release, corpus, refs


def test_end_to_end_immutable_offline_overlay_and_rescore(repair_inputs, tmp_path, monkeypatch):
    pilot, release, corpus, refs = repair_inputs
    before = {
        p: sha256_file(p) for d in [pilot, release, refs] for p in d.rglob("*") if p.is_file()
    }
    before[corpus] = sha256_file(corpus)
    verify = g._verify

    def network_check(*args, **kwargs):
        with pytest.raises(RuntimeError, match="Network disabled"):
            socket.create_connection(("example.invalid", 443))
        return verify(*args, **kwargs)

    monkeypatch.setattr(g, "_verify", network_check)
    output = tmp_path / "repaired"
    report = g.run(pilot, release, corpus, refs, output)
    assert report["original_gold_pairs"] == 1 and report["corrected_gold_pairs"] == 3
    assert report["summary"]["original"]["S2"]["recall@20"] == 1
    assert report["summary"]["corrected_full"]["S2"]["recall@20"] == 2 / 3
    assert report["summary"]["corrected_in_pool"]["S2"]["recall@20"] == 1
    assert report["pilot"][0]["pool_coverage"] == 2 / 3
    assert all(sha256_file(p) == h for p, h in before.items())
    assert (output / "original/train/gold.jsonl").read_bytes() == (
        release / "evaluation/train/gold.jsonl"
    ).read_bytes()
    with pytest.raises(FileExistsError):
        g.run(pilot, release, corpus, refs, output)
    verify(output, "report.json")


@pytest.mark.parametrize("damage", ["reference", "ranking", "gold", "corpus", "audit_hash"])
def test_rejects_changed_source(repair_inputs, tmp_path, damage):
    pilot, release, corpus, refs = repair_inputs
    if damage == "reference":
        (refs / "s.json").write_text("{}")
    elif damage == "ranking":
        (pilot / "results/rankings.jsonl").write_text("{}\n")
    elif damage == "gold":
        (release / "evaluation/train/gold.jsonl").write_text("{}\n")
    elif damage == "audit_hash":
        (release / "audit/surveys.jsonl").write_text("{}\n")
    else:
        with sqlite3.connect(corpus) as db:
            db.execute("DELETE FROM papers WHERE id=?", ("1901.00001",))
    with pytest.raises(ValueError):
        g.run(pilot, release, corpus, refs, tmp_path / "invalid")
    assert not (tmp_path / "invalid").exists()
