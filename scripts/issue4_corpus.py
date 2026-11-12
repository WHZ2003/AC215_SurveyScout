"""Collect 500 additional unique abstracts across 30 declared research themes."""

import json
import logging
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "data-collector"):
    sys.path.insert(0, str(ROOT / "src" / folder))

from collector.arxiv_api import ArxivClient  # noqa: E402
from collector.snapshots import read_papers, write_papers  # noqa: E402
from surveyscout_common.records import PaperRecord  # noqa: E402

TOPICS = [
    ("retrieval_augmented_generation", 'all:"retrieval augmented generation"'),
    ("long_context", 'all:"long context"'),
    ("language_model_evaluation", 'all:"language model" AND all:benchmark'),
    ("reasoning", 'all:"chain of thought"'),
    ("agents", 'all:"language agents"'),
    ("alignment", 'all:"reinforcement learning from human feedback"'),
    ("interpretability", 'all:"mechanistic interpretability"'),
    ("model_compression", 'all:"model compression"'),
    ("efficient_finetuning", 'all:"parameter efficient"'),
    ("multimodal_models", 'all:"vision language"'),
    ("diffusion_models", 'all:"diffusion models"'),
    ("image_segmentation", 'all:"image segmentation"'),
    ("object_detection", 'all:"object detection"'),
    ("video_understanding", 'all:"video understanding"'),
    ("speech_recognition", 'all:"speech recognition"'),
    ("machine_translation", 'all:"machine translation"'),
    ("text_summarization", 'all:"text summarization"'),
    ("information_extraction", 'all:"information extraction"'),
    ("knowledge_graphs", 'all:"knowledge graph"'),
    ("graph_neural_networks", 'all:"graph neural networks"'),
    ("recommendation", 'all:"recommender systems"'),
    ("time_series", 'all:"time series forecasting"'),
    ("causal_inference", 'all:"causal inference"'),
    ("federated_learning", 'all:"federated learning"'),
    ("differential_privacy", 'all:"differential privacy"'),
    ("adversarial_robustness", 'all:"adversarial robustness"'),
    ("uncertainty_calibration", 'all:"uncertainty quantification"'),
    ("robot_learning", 'all:"robot learning"'),
    ("reinforcement_learning", 'all:"offline reinforcement learning"'),
    ("scientific_machine_learning", 'all:"physics informed neural"'),
]


def main() -> None:
    """Keep the original 500 intact and checkpoint every thematic query."""
    logging.basicConfig(level=logging.INFO)
    output = ROOT.parent / f"{ROOT.name}_private/results/issue4/corpus"
    output.mkdir(parents=True, exist_ok=True)
    raw = ROOT / "data/raw/arxiv"
    baseline = output / "baseline.json"
    if not baseline.exists():
        version = (raw / "LATEST").read_text().strip()
        original = read_papers(raw / version)
        if len(original) != 500:
            raise ValueError(f"Expected initial 500 papers, got {len(original)}")
        baseline.write_text(json.dumps({"version": version, "ids": [p.arxiv_id for p in original]}))
    info = json.loads(baseline.read_text())
    records = {p.arxiv_id: p for p in read_papers(raw / info["version"])}
    client = ArxivClient(delay_seconds=3.2)
    assignments = {}
    for index, (topic, query) in enumerate(TOPICS):
        quota = 17 if index < 20 else 16
        checkpoint = output / f"{topic}.json"
        if checkpoint.exists():
            selected = [PaperRecord.model_validate(p) for p in json.loads(checkpoint.read_text())]
        else:
            selected = []
            # Fixed pre-existing publication window makes old/new experiments comparable.
            query += " AND submittedDate:[202401010000 TO 202412312359]"
            for paper in client.search(query, max_results=200, page_size=100):
                if paper.arxiv_id not in records and paper.arxiv_id not in {
                    p.arxiv_id for p in selected
                }:
                    selected.append(paper)
                if len(selected) == quota:
                    break
            if len(selected) != quota:
                raise RuntimeError(f"Insufficient papers for {topic}: {len(selected)}/{quota}")
            checkpoint.write_text(
                json.dumps([p.model_dump(mode="json") for p in selected], ensure_ascii=False),
                encoding="utf-8",
            )
            time.sleep(3.2)
        for paper in selected:
            if paper.arxiv_id in records:
                raise ValueError("Duplicate between topic checkpoints")
            records[paper.arxiv_id] = paper
            assignments[paper.arxiv_id] = topic
        print(f"{topic}: {len(selected)}; total {len(records)}", flush=True)
    if len(records) != 1000:
        raise ValueError("Collection must contain exactly 1000 distinct arXiv IDs")
    manifest = write_papers(
        raw,
        records.values(),
        {
            "source": "arxiv-api",
            "baseline": info["version"],
            "topics": dict(TOPICS),
            "additional": 500,
        },
    )
    report = {
        "version": manifest.version_id,
        "papers": len(records),
        "retained": len(info["ids"]),
        "added": len(assignments),
        "topic_queries": dict(TOPICS),
        "new_paper_topics": assignments,
        "new_topic_counts": dict(Counter(assignments.values())),
        "content": "titles, original abstracts, metadata; not PDF full text",
    }
    (output / "collection.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
