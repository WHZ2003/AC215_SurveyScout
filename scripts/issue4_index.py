"""Build and verify the 1000-paper MiniLM corpus and assign 30 thematic buckets."""

import json
import logging
import os
import shutil
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "data-processor", "data-collector"):
    sys.path.insert(0, str(ROOT / "src" / folder))


def main() -> None:
    """Back up indexes, encode all papers and record actual vector dimensions/counts."""
    data = (ROOT / "data").resolve()
    papers = (data / "library/papers").resolve()
    if not papers.is_relative_to(ROOT.resolve()) or papers != ROOT / "data/library/papers":
        raise ValueError("Unexpected library replacement path")
    backup = ROOT / ".local/issue4-baseline/data"
    backup.mkdir(parents=True, exist_ok=True)
    for name in ("library", "processed", "library.sqlite"):
        source, target = data / name, backup / name
        if source.exists() and not target.exists():
            shutil.copytree(source, target) if source.is_dir() else shutil.copy2(source, target)
    os.environ.update(
        DATA_DIR=str(data),
        DATABASE_URL="sqlite:///" + str(data / "library.sqlite"),
        CHROMA_HOST="",
        EMBEDDER="minilm",
        CARD_PROVIDER="heuristic",
        ANONYMIZED_TELEMETRY="False",
    )
    # Keep known reference edges when adding papers; never pretend new references were fetched.
    from collector.snapshots import latest_manifest, read_citations, write_citations
    from processor.cli import main as pipeline

    raw_version = (data / "raw/arxiv/LATEST").read_text().strip()
    current_citations = latest_manifest(data / "raw/s2")
    if current_citations and current_citations.inputs.get("arxiv") != raw_version:
        edges, missing = read_citations(data / "raw/s2" / current_citations.version_id)
        collection_info = json.loads(
            (ROOT.parent / f"{ROOT.name}_private/results/issue4/corpus/collection.json").read_text(
                encoding="utf-8"
            )
        )
        pending = sorted(set(missing or []) | set(collection_info["new_paper_topics"]))
        preserved = write_citations(
            data / "raw/s2",
            edges,
            {
                "method": "carry-forward-known-citations",
                "prior_snapshot": current_citations.version_id,
                "new_papers_not_fetched": len(collection_info["new_paper_topics"]),
            },
            raw_version,
            pending,
        )
        (
            ROOT.parent / f"{ROOT.name}_private/results/issue4/corpus/citation-preservation.json"
        ).write_text(preserved.model_dump_json(indent=2), encoding="utf-8")
    logging.basicConfig(level=logging.INFO)
    pipeline(["all"])
    output = ROOT.parent / f"{ROOT.name}_private/results/issue4/corpus"
    info = json.loads((output / "collection.json").read_text(encoding="utf-8"))
    chunks = [
        json.loads(line)
        for line in (data / "processed/chunks-recursive.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    vectors = {
        r["id"]: r["embedding"]
        for r in map(
            json.loads,
            (data / "processed/embeddings-recursive-minilm.jsonl")
            .read_text(encoding="utf-8")
            .splitlines(),
        )
    }
    grouped = {}
    for chunk in chunks:
        grouped.setdefault(chunk["metadata"]["arxiv_id"], []).append(vectors[chunk["id"]])
    ids = sorted(grouped)
    matrix = np.array([np.mean(grouped[i], axis=0) for i in ids])
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    topics = list(info["topic_queries"])
    new = info["new_paper_topics"]
    centers = np.array(
        [
            np.mean([matrix[n] for n, i in enumerate(ids) if new.get(i) == topic], axis=0)
            for topic in topics
        ]
    )
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    similarities = matrix @ centers.T
    assignments = {i: new.get(i, topics[int(similarities[n].argmax())]) for n, i in enumerate(ids)}
    index = json.loads((data / "processed/index.json").read_text())
    import chromadb

    client = chromadb.PersistentClient(path=str(data / "chromadb-local"))
    collection = client.get_collection(index["params"]["collection"])
    count = collection.count()
    if len(ids) != 1000 or len(set(assignments.values())) != 30:
        raise ValueError("Expected 1000 papers across 30 topics")
    if matrix.shape != (1000, 384) or not np.isfinite(matrix).all():
        raise ValueError("Invalid MiniLM vectors")
    if count != len(chunks) or count != len(vectors):
        raise ValueError("Index and chunk counts differ")
    report = {
        "model": "all-MiniLM-L6-v2",
        "dimension": 384,
        "papers": len(ids),
        "chunks": len(chunks),
        "chroma_count": count,
        "topic_count": 30,
        "topic_counts": dict(Counter(assignments.values())),
        "assignment_method": (
            "500 new papers: declared arXiv query strata; original 500: nearest normalized "
            "mean MiniLM topic centroid. Buckets are thematic sampling labels, "
            "not a claim of 30 natural graph communities."
        ),
        "assignments": assignments,
        "index": index,
        "all_vectors_finite": True,
    }
    (data / "processed/topics-30.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output / "minilm-verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    np.savez_compressed(
        data / "processed/paper-vectors-minilm.npz",
        ids=np.array(ids),
        vectors=matrix,
        topics=np.array([assignments[i] for i in ids]),
    )
    print(
        json.dumps(
            {k: report[k] for k in ("model", "papers", "dimension", "chunks", "topic_counts")}
        )
    )


if __name__ == "__main__":
    main()
