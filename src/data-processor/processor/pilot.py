"""Bounded train-only Qwen pilot on a labelled candidate pool, never the full benchmark."""

import argparse
import json
import random
import sqlite3
import time
from pathlib import Path

from processor.chunking import recursive_split
from surveyscout_common.evaluation import evaluate, read_benchmark
from surveyscout_common.experiment import (
    DenseCache,
    StrictMiniLMEmbedder,
    build_bundle,
    read_rows,
    verify_files,
    write_rows,
)
from surveyscout_common.lexical import tokenize
from surveyscout_common.manifest import sha256_file, stable_hash
from surveyscout_common.qwen import QwenEmbedder


def _json(path: Path, value: dict | list) -> None:
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def _seal(folder: Path, metadata: dict) -> dict:
    manifest = {
        **metadata,
        "files": {
            p.relative_to(folder).as_posix(): sha256_file(p)
            for p in sorted(folder.rglob("*"))
            if p.is_file() and p.name != "manifest.json"
        },
    }
    manifest["version_id"] = "pilot-" + stable_hash(manifest)[:16]
    _json(folder / "manifest.json", manifest)
    return manifest


def prepare_pilot(
    corpus: Path,
    dataset: Path,
    output: Path,
    count: int = 5,
    lexical: int = 100,
    random_count: int = 200,
    seed: int = 215,
) -> dict:
    """Freeze a small pool: all selected gold + FTS candidates + deterministic random papers."""
    if output.exists():
        raise FileExistsError("Pilot output exists; choose a new directory")
    tasks, gold, excluded = read_benchmark(dataset, "train")
    if (
        not 1 <= count <= min(10, len(tasks))
        or not 0 <= lexical <= 200
        or not 0 <= random_count <= 1000
    ):
        raise ValueError("Pilot bounds exceeded")
    rng = random.Random(seed)  # noqa: S311 - deterministic benchmark sampling
    chosen = sorted(
        rng.sample(sorted(tasks, key=lambda t: t["survey_id"]), count), key=lambda t: t["survey_id"]
    )
    pool = set().union(*(gold[t["survey_id"]] for t in chosen))
    gold_size = len(pool)
    release = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    with sqlite3.connect(corpus.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        source = json.loads(
            db.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0]
        )
        if source["source_sha256"] != release["corpus_source_sha256"] or any(
            source["config"][k] != release["config"][k]
            for k in ("categories", "corpus_start", "corpus_end")
        ):
            raise ValueError("Source corpus differs from frozen release")
        ids = [
            r[0] for r in db.execute("SELECT id FROM papers ORDER BY id") if r[0] not in excluded
        ]
        if db.execute("SELECT count(*) FROM papers").fetchone()[0] != release["corpus_rows"]:
            raise ValueError("Corpus row count differs from frozen release")
        for task in chosen:
            terms = sorted(set(tokenize(task["question"])))[:24]
            if not terms or not lexical:
                continue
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
                if len(selected) == lexical:
                    break
            pool.update(selected)
        lexical_size = len(pool) - gold_size
        remaining = [pid for pid in ids if pid not in pool]
        pool.update(rng.sample(remaining, min(random_count, len(remaining))))
        papers = []
        for pid in sorted(pool):
            r = db.execute("SELECT * FROM papers WHERE id=?", (pid,)).fetchone()
            if r is None:
                raise ValueError("Gold paper absent from corpus")
            papers.append(
                {
                    "arxiv_id": r["id"],
                    **{
                        k: r[k]
                        for k in ("title", "abstract", "published", "updated", "primary_category")
                    },
                }
            )
    chunks = [
        {"id": f"{p['arxiv_id']}#{i}", "arxiv_id": p["arxiv_id"], "text": text}
        for p in papers
        for i, text in enumerate(recursive_split(f"{p['title']}\n\n{p['abstract']}", 600, 60))
    ]
    characters = sum(len(c["text"]) for c in chunks)
    if len(chunks) > 5000 or characters > 2_000_000:
        raise ValueError("Pilot exceeds 5000 chunks / 2M characters; reduce sample size")
    stage = output.with_name(output.name + ".building")
    subset, inputs = stage / "dataset", stage / "inputs"
    (subset / "train").mkdir(parents=True)
    (subset / "evaluation/train").mkdir(parents=True)
    inputs.mkdir()
    _json(subset / "config.json", json.loads((dataset / "config.json").read_text()))
    _json(subset / "splits.json", {"train": [t["survey_id"] for t in chosen]})
    _json(subset / "excluded_survey_ids.json", sorted(excluded))
    write_rows(subset / "train/tasks.jsonl", chosen)
    write_rows(
        subset / "evaluation/train/gold.jsonl",
        [{"survey_id": t["survey_id"], "gold_ids": sorted(gold[t["survey_id"]])} for t in chosen],
    )
    selection = {
        "kind": "pooled-train-pilot",
        "seed": seed,
        "queries": count,
        "gold_union": gold_size,
        "additional_lexical": lexical_size,
        "random_requested": random_count,
        "lexical_per_query": lexical,
        "source_dataset_sha256": sha256_file(dataset / "manifest.json"),
        "limitation": (
            "Pool includes gold and FTS-selected papers; metrics are not full-corpus results."
        ),
    }
    _seal(subset, selection)
    write_rows(inputs / "papers.jsonl", papers)
    write_rows(inputs / "chunks.jsonl", chunks)
    manifest = _seal(
        inputs,
        {
            "kind": "retrieval-inputs",
            "pilot": selection,
            "dataset_manifest_sha256": sha256_file(subset / "manifest.json"),
            "corpus_sha256": sha256_file(corpus),
            "papers": len(papers),
            "chunks": len(chunks),
            "characters": characters,
            "chunking": {"method": "recursive", "size": 600, "overlap": 60},
        },
    )
    stage.rename(output)
    return manifest


def run_pilot(root: Path, cache: Path, env_file: Path, model_dir: Path, allow_paid: bool) -> dict:
    """Generate within the frozen bounds, then evaluate only cached vectors."""
    if (root / "results").exists():
        raise FileExistsError("Pilot results already exist")
    if not allow_paid:
        raise ValueError("Pilot generation requires --allow-paid-api")
    verify_files(root / "inputs")
    texts = [r["text"] for r in read_rows(root / "inputs/chunks.jsonl")]
    tasks, _, _ = read_benchmark(root / "dataset", "train")
    if len(texts) > 5000 or sum(map(len, texts)) > 2_000_000 or len(tasks) > 10:
        raise ValueError("Pilot generation bounds exceeded")
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
    from dotenv import load_dotenv

    load_dotenv(env_file, override=True)
    ONNXMiniLM_L6_V2.DOWNLOAD_PATH = model_dir.resolve()
    mini = DenseCache(cache / "minilm", StrictMiniLMEmbedder())
    qwen = QwenEmbedder.from_env(cache / "qwen", allow_network=True)
    start = time.monotonic()
    # Finish all local token validation, including queries, before any paid request.
    print("Encoding MiniLM documents and queries", flush=True)
    mini.embed_documents(texts)
    queries = [t["question"] for t in tasks]
    mini.embed_documents(queries)
    for position in range(0, len(texts), 10):
        qwen.embed(texts[position : position + 10], "document")
        if position % 100 == 0:
            print(f"Qwen cached {min(position + 10, len(texts))}/{len(texts)} chunks", flush=True)
    qwen.embed(queries, "query")
    qwen.allow_network = False
    if not (root / "bundle").exists():
        build_bundle(root / "inputs", root / "bundle", DenseCache(cache / "minilm"), qwen)
    report = evaluate(root / "bundle", root / "dataset", "train", cache, root / "results")
    usage = {}
    for path in (cache / "qwen").glob("*.json"):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("request_id"):
            usage[entry["request_id"]] = entry.get("batch_usage") or {}
    _json(
        root / "usage.json",
        {
            "elapsed_seconds": time.monotonic() - start,
            "cache_wide_requests": len(usage),
            "cache_wide_usage_by_request": usage,
            "total_tokens": sum(v.get("total_tokens", 0) for v in usage.values()),
        },
    )
    return report


def main(argv: list[str] | None = None) -> int:
    """Prepare and run are separate so the exact paid workload can be inspected first."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--allow-paid-api", action="store_true")
    args = parser.parse_args(argv)
    required = (
        ("corpus", "dataset") if args.command == "prepare" else ("cache", "env_file", "model_dir")
    )
    if any(getattr(args, name) is None for name in required):
        parser.error("Missing arguments: " + ", ".join(required))
    if args.command == "prepare":
        result = prepare_pilot(args.corpus, args.dataset, args.root)
    else:
        result = run_pilot(
            args.root, args.cache, args.env_file, args.model_dir, args.allow_paid_api
        )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
