"""Explicit experiment CLI: prepare frozen v1 data, encode, then evaluate without network."""

import argparse
import json
import sqlite3
from pathlib import Path

from processor.chunking import split as split_text
from surveyscout_common.evaluation import evaluate, read_benchmark
from surveyscout_common.experiment import (
    DenseCache,
    StrictMiniLMEmbedder,
    build_bundle,
    bundle_qwen,
    load_bundle,
    write_rows,
)
from surveyscout_common.manifest import sha256_file, stable_hash
from surveyscout_common.qwen import QwenEmbedder


def prepare(
    corpus: Path, dataset: Path, output: Path, size: int = 1000, overlap: int = 100
) -> dict:
    """Export the preserved SQLite corpus without rewriting it or exposing gold in chunks."""
    if output.exists():
        raise FileExistsError("Prepared inputs already exist")
    read_benchmark(dataset, "train")
    release = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    with sqlite3.connect(corpus.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        source = json.loads(
            db.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()[0]
        )
        if source["source_sha256"] != release["corpus_source_sha256"]:
            raise ValueError("Dataset and corpus source differ")
        for field in ("categories", "corpus_start", "corpus_end"):
            if source["config"][field] != release["config"][field]:
                raise ValueError(f"Dataset and corpus configuration differ: {field}")
        papers = [
            {
                "arxiv_id": r["id"],
                "title": r["title"],
                "abstract": r["abstract"],
                "published": r["published"],
                "updated": r["updated"],
                "primary_category": r["primary_category"],
            }
            for r in db.execute("SELECT * FROM papers ORDER BY id")
        ]
    if len(papers) != release["corpus_rows"]:
        raise ValueError("Dataset and corpus row count differ")
    chunks = []
    for paper in papers:
        text = f"{paper['title']}\n\n{paper['abstract']}"
        for i, piece in enumerate(split_text(text, "recursive", size, overlap)):
            chunks.append(
                {"id": f"{paper['arxiv_id']}#{i}", "arxiv_id": paper["arxiv_id"], "text": piece}
            )
    stage = output.with_name(output.name + ".building")
    stage.mkdir(parents=True, exist_ok=False)
    write_rows(stage / "papers.jsonl", papers)
    write_rows(stage / "chunks.jsonl", chunks)
    manifest = {
        "kind": "retrieval-inputs",
        "schema_version": 1,
        "dataset_manifest_sha256": sha256_file(dataset / "manifest.json"),
        "corpus_sha256": sha256_file(corpus),
        "corpus_source_sha256": source["source_sha256"],
        "chunking": {"method": "recursive", "size": size, "overlap": overlap},
        "papers": len(papers),
        "chunks": len(chunks),
        "files": {p.name: sha256_file(p) for p in sorted(stage.iterdir())},
    }
    manifest["version_id"] = "inputs-" + stable_hash(manifest)[:16]
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    stage.rename(output)
    return manifest


def main(argv: list[str] | None = None) -> int:
    """Keep experiment execution separate from processor.cli all and make run."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--corpus", type=Path, required=True)
    prep.add_argument("--dataset", type=Path, required=True)
    prep.add_argument("--output", type=Path, required=True)
    prep.add_argument("--size", type=int, default=1000)
    prep.add_argument("--overlap", type=int, default=100)
    encode = commands.add_parser("encode")
    encode.add_argument("--prepared", type=Path, required=True)
    encode.add_argument("--output", type=Path, required=True)
    queries = commands.add_parser("encode-queries")
    queries.add_argument("--bundle", type=Path, required=True)
    queries.add_argument("--dataset", type=Path, required=True)
    queries.add_argument("--split", choices=["train", "val", "test"], required=True)
    for command in (encode, queries):
        command.add_argument("--cache", type=Path, required=True)
        command.add_argument("--allow-paid-api", action="store_true")
        command.add_argument(
            "--generate-minilm", action="store_true", help="May download the local model"
        )
    evaluation = commands.add_parser("evaluate")
    for name in ("bundle", "dataset", "cache", "output"):
        evaluation.add_argument(f"--{name}", type=Path, required=True)
    evaluation.add_argument("--split", choices=["train", "val", "test"], required=True)
    evaluation.add_argument("--depth", type=int, default=100)
    evaluation.add_argument("--rrf-k", type=int, default=60)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        result = prepare(args.corpus, args.dataset, args.output, args.size, args.overlap)
    elif args.command == "evaluate":
        result = evaluate(
            args.bundle, args.dataset, args.split, args.cache, args.output, args.depth, args.rrf_k
        )
    else:
        mini = DenseCache(
            args.cache / "minilm", StrictMiniLMEmbedder() if args.generate_minilm else None
        )
        if args.command == "encode":
            qwen = QwenEmbedder.from_env(args.cache / "qwen", allow_network=args.allow_paid_api)
            result = build_bundle(args.prepared, args.output, mini, qwen)
        else:
            _, manifest = load_bundle(args.bundle)
            if manifest["inputs"]["dataset_manifest_sha256"] != sha256_file(
                args.dataset / "manifest.json"
            ):
                raise ValueError("Query dataset differs from bundle")
            tasks, _, _ = read_benchmark(args.dataset, args.split)
            qwen = bundle_qwen(manifest, args.cache / "qwen", args.allow_paid_api)
            texts = [t["question"] for t in tasks]
            mini.embed_documents(texts)
            qwen.embed(texts, "query")
            result = {"cached_queries": len(texts), "split": args.split}
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
