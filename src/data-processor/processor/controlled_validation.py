"""Small, gold-blind validation pool and evaluation of a train-locked local recipe."""

import argparse
import hashlib
import json
import sqlite3
import time
from pathlib import Path

import numpy as np

from processor.chunking import recursive_split
from processor.controlled_rag import LocalSearch, check_config, experiment, save
from processor.gold_repair import _verify
from processor.query_variants import variants
from processor.rerank import offline_only
from surveyscout_common.evaluation import read_benchmark
from surveyscout_common.experiment import read_rows, write_rows
from surveyscout_common.lexical import tokenize
from surveyscout_common.manifest import sha256_file, stable_hash
from surveyscout_common.retrieval import Filter


def choose_tasks(tasks: list[dict], config: dict) -> list[dict]:
    """Sample by ID hash, never performance, citation count, or topic."""
    ordered = sorted(
        tasks,
        key=lambda t: hashlib.sha256(
            (config["validation_seed"] + t["survey_id"]).encode()
        ).hexdigest(),
    )
    chosen = ordered[: config["validation_queries"]]
    if [t["survey_id"] for t in chosen] != config["validation_ids"]:
        raise ValueError("Predeclared validation membership changed")
    return chosen


def select_pool(
    db: sqlite3.Connection, tasks: list[dict], excluded: frozenset[str], config: dict
) -> tuple[list[dict], list[dict]]:
    """Query-only lexical union and deterministic random papers; no gold or file access."""
    pool = set()
    log = []
    for task in tasks:
        pack = variants(task["question"])
        for name, query in [
            ("original", pack["original"]),
            ("rewrite", pack["rewrite"]),
            *[(f"sub{i}", q) for i, q in enumerate(pack["subqueries"])],
        ]:
            terms = sorted(set(tokenize(query)))[:48]
            if not terms:
                raise ValueError("Empty lexical query")
            expression = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
            rows = db.execute(
                "SELECT p.id FROM papers_fts JOIN papers p ON p.rowid=papers_fts.rowid "
                "WHERE papers_fts MATCH ? AND p.published < ? AND p.updated < ? "
                "ORDER BY bm25(papers_fts), p.id",
                (expression, task["cutoff_date"], task["cutoff_date"]),
            )
            selected = []
            for row in rows:
                if row[0] not in excluded:
                    selected.append(row[0])
                if len(selected) == config["validation_lexical_per_query_variant"]:
                    break
            pool.update(selected)
            log.append(
                {
                    "survey_id": task["survey_id"],
                    "variant": name,
                    "query": query,
                    "paper_ids": selected,
                }
            )
    cutoff = min(t["cutoff_date"] for t in tasks)
    available = [
        r[0]
        for r in db.execute(
            "SELECT id FROM papers WHERE published < ? AND updated < ?", (cutoff, cutoff)
        )
        if r[0] not in excluded and r[0] not in pool
    ]
    random_ids = sorted(
        available, key=lambda p: hashlib.sha256(("215:blind-pool:" + p).encode()).hexdigest()
    )
    pool.update(random_ids[: config["validation_random_papers"]])
    if len(pool) > config["validation_max_papers"]:
        raise ValueError("Validation pool too large")
    papers = []
    for pid in sorted(pool):
        row = db.execute("SELECT * FROM papers WHERE id=?", (pid,)).fetchone()
        papers.append(
            {
                "arxiv_id": row["id"],
                **{
                    k: row[k]
                    for k in ("title", "abstract", "published", "updated", "primary_category")
                },
            }
        )
    return papers, log


def run(
    dataset: Path,
    corpus: Path,
    repaired: Path,
    config_path: Path,
    selection_path: Path,
    model: Path,
    mini_model: Path,
    embedding_cache: Path,
    output: Path,
) -> dict:
    """Freeze gold-blind candidates before loading labels; never tune using validation scores."""
    with offline_only():
        config = json.loads(config_path.read_text(encoding="utf-8"))
        check_config(config)
        selection = json.loads(selection_path.read_text(encoding="utf-8"))
        for path, digest in selection["source_hashes"].items():
            if sha256_file(Path(path)) != digest:
                raise ValueError("Training source changed before validation")
        if (
            selection["config_sha256"] != sha256_file(config_path)
            or selection["query_code_sha256"]
            != sha256_file(Path(__file__).with_name("query_variants.py"))
            or selection["train_report_sha256"]
            != sha256_file(selection_path.parent / "train/report.json")
        ):
            raise ValueError("Training selection is not locked to these inputs")
        release = _verify(dataset)
        tasks = choose_tasks(read_rows(dataset / "val/tasks.jsonl"), config)
        excluded = frozenset(
            json.loads((dataset / "excluded_survey_ids.json").read_text(encoding="utf-8"))
        )
        splits = json.loads((dataset / "splits.json").read_text(encoding="utf-8"))
        chosen_ids = {t["survey_id"] for t in tasks}
        if not chosen_ids <= set(splits["val"]) or chosen_ids & set(
            splits["train"] + splits["test"]
        ):
            raise ValueError("Split leakage")
        groups = {r["id"]: r["group_id"] for r in read_rows(dataset / "audit/surveys.jsonl")}
        if {groups[p] for p in chosen_ids} & {groups[p] for p in splits["train"] + splits["test"]}:
            raise ValueError("Group leakage")
        pool_dir = output.parent / "validation-pool"
        if pool_dir.exists():
            raise FileExistsError("Choose a new validation output parent")
        pool_dir.mkdir(parents=True)
        started = time.perf_counter()
        with sqlite3.connect(corpus.resolve().as_uri() + "?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            source = json.loads(
                db.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0]
            )
            if (
                source["source_sha256"] != release["corpus_source_sha256"]
                or db.execute("SELECT count(*) FROM papers").fetchone()[0] != release["corpus_rows"]
            ):
                raise ValueError("Source corpus changed")
            papers, lexical_log = select_pool(db, tasks, excluded, config)
        chunks = [
            {"id": f"{p['arxiv_id']}#{i}", "arxiv_id": p["arxiv_id"], "text": text}
            for p in papers
            for i, text in enumerate(recursive_split(p["title"] + "\n\n" + p["abstract"], 600, 60))
        ]
        if len(chunks) > config["validation_max_chunks"]:
            raise ValueError("Validation chunk bound exceeded")
        for name, rows in [
            ("papers", papers),
            ("chunks", chunks),
            ("tasks", tasks),
            ("lexical", lexical_log),
        ]:
            write_rows(pool_dir / (name + ".jsonl"), rows)
        save(
            pool_dir / "pool-lock.json",
            {
                "gold_labels_parsed_for_pool": False,
                "gold_injected": False,
                "paper_count": len(papers),
                "chunk_count": len(chunks),
                "selection_sha256": sha256_file(selection_path),
                "dataset_sha256": sha256_file(dataset / "manifest.json"),
                "source_corpus_manifest": source,
                "implementation_sha256": sha256_file(Path(__file__)),
                "files": {p.name: sha256_file(p) for p in pool_dir.iterdir() if p.is_file()},
                "pool_build_seconds": time.perf_counter() - started,
            },
        )
        print(
            f"Gold-blind validation pool frozen: {len(papers)} papers, {len(chunks)} chunks.",
            flush=True,
        )
        # Only now inspect gold. It cannot change the previously saved candidate pool.
        _, old_gold, _ = read_benchmark(dataset, "val")
        _verify(repaired, "report.json")
        corrected = {
            r["survey_id"]: set(r["gold_ids"])
            for r in read_rows(repaired / "corrected/val/gold.jsonl")
        }
        views = {
            "original": {p: old_gold[p] for p in chosen_ids},
            "corrected_full": {p: corrected[p] for p in chosen_ids},
        }
        by_id = {p["arxiv_id"]: p for p in papers}
        search = LocalSearch(
            by_id,
            chunks,
            np.ones((len(chunks), 384), dtype=np.float32),
            mini_model,
            embedding_cache,
            excluded,
        )
        encode_started = time.perf_counter()
        matrix = np.asarray(
            search.cache.embed_documents([c["text"] for c in chunks]), dtype=np.float32
        )
        np.save(pool_dir / "minilm.npy", matrix)
        from surveyscout_common.retrieval import normalized

        search.matrix = normalized(matrix)
        save(
            pool_dir / "encoding.json",
            {
                "local_seconds": time.perf_counter() - encode_started,
                "matrix_sha256": sha256_file(pool_dir / "minilm.npy"),
                "network": False,
            },
        )
        result = experiment(
            tasks,
            by_id,
            search,
            {},
            views,
            config,
            model,
            output.parent / "ce-cache",
            output,
            selection=selection,
            context={
                "split": "val",
                "exploratory": False,
                "full_corpus_result": False,
                "gold_injected": False,
                "pool_lock_sha256": sha256_file(pool_dir / "pool-lock.json"),
            },
        )
        qwen_manifests = [
            Path(p)
            for p in selection["source_hashes"]
            if p.replace("\\", "/").endswith("/bundle/manifest.json")
        ]
        coverage = {}
        if qwen_manifests:
            identity = json.loads(qwen_manifests[0].read_text(encoding="utf-8"))["qwen"]
            cache = embedding_cache.parent / "qwen"
            coverage = {
                t["survey_id"]: (
                    cache
                    / (
                        stable_hash({**identity, "text_type": "query", "text": t["question"]})
                        + ".json"
                    )
                ).is_file()
                for t in tasks
            }
        save(
            output.parent / "validation-audit.json",
            {
                "split": "val",
                "queries": tasks,
                "selected_local_arm": selection["selected_local_arm"],
                "pool_gold_recall": {
                    view: {
                        t["survey_id"]: len(
                            gs[t["survey_id"]]
                            & {
                                p
                                for p, r in by_id.items()
                                if Filter(t["cutoff_date"], excluded).accepts(r)
                            }
                        )
                        / len(gs[t["survey_id"]])
                        for t in tasks
                    }
                    for view, gs in views.items()
                },
                "qwen_union_validated": False,
                "qwen_cached_queries_present": coverage,
                "qwen_reason": (
                    "Held-out query/document Qwen coverage was not prepared; "
                    "this command validates only the locked local path."
                ),
                "candidate_pool_gold_blind": True,
                "full_corpus_dense_retrieval": False,
                "source_sha256": {
                    str(p): sha256_file(p)
                    for p in [dataset / "manifest.json", repaired / "report.json", selection_path]
                },
                "groups_disjoint": True,
                "production_changed": False,
            },
        )
        return result


def main(argv: list[str] | None = None) -> int:
    """Run three held-out queries, requiring a completed training selection lock."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "dataset",
        "corpus",
        "repaired",
        "config",
        "selection",
        "model",
        "mini-model",
        "embedding-cache",
        "output",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    a = parser.parse_args(argv)
    run(
        a.dataset,
        a.corpus,
        a.repaired,
        a.config,
        a.selection,
        a.model,
        a.mini_model,
        a.embedding_cache,
        a.output,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
