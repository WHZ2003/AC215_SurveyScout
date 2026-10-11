"""A tiny raw snapshot (three papers, two citation edges) and settings that need no services."""

from dataclasses import replace
from datetime import date

import pytest

from processor.settings import Settings
from surveyscout_common.manifest import Manifest, set_latest, write_manifest
from surveyscout_common.records import CitationEdge, PaperRecord

PAPERS = [
    PaperRecord(
        arxiv_id="2401.00001",
        title="Long-Context Retrieval Benchmarks",
        abstract=(
            "We introduce a benchmark for retrieval over long contexts. "
            "We evaluate twelve models on the dataset. "
            "Results show retrieval accuracy drops by 30% past 64k tokens. "
            "However, the benchmark only covers English."
        ),
        authors=["Ada Lovelace", "Alan Turing"],
        categories=["cs.CL", "cs.LG"],
        primary_category="cs.CL",
        published=date(2024, 1, 2),
        source="arxiv-api",
    ),
    PaperRecord(
        arxiv_id="2401.00002",
        title="Graph Retrieval for Agents",
        abstract="We propose graph retrieval for agents over citation networks.",
        authors=["Grace Hopper", "Ada Lovelace"],
        categories=["cs.AI"],
        primary_category="cs.AI",
        published=date(2024, 1, 5),
        source="arxiv-api",
    ),
    PaperRecord(
        arxiv_id="2401.00003",
        title="Protein Folding with Diffusion",
        abstract="A diffusion model for protein structure.",
        authors=["Rosalind Franklin"],
        categories=["q-bio.BM"],
        source="arxiv-api",
    ),
]

EDGES = [
    CitationEdge(citing_arxiv_id="2401.00002", cited_arxiv_id="2401.00001", cited_s2_id="a"),
    CitationEdge(
        citing_arxiv_id="2401.00002", cited_arxiv_id="1706.03762", cited_title="Attention"
    ),
]


@pytest.fixture
def data_dir(tmp_path):
    arxiv = tmp_path / "raw" / "arxiv" / "arxiv-test"
    arxiv.mkdir(parents=True)
    (arxiv / "papers.jsonl").write_text("".join(p.model_dump_json() + "\n" for p in PAPERS))
    write_manifest(arxiv, Manifest(kind="raw-arxiv", version_id="arxiv-test"))
    set_latest(tmp_path / "raw" / "arxiv", "arxiv-test")
    s2 = tmp_path / "raw" / "s2" / "s2-test"
    s2.mkdir(parents=True)
    (s2 / "citations.jsonl").write_text("".join(e.model_dump_json() + "\n" for e in EDGES))
    write_manifest(
        s2, Manifest(kind="raw-s2", version_id="s2-test", inputs={"arxiv": "arxiv-test"})
    )
    set_latest(tmp_path / "raw" / "s2", "s2-test")
    return tmp_path


@pytest.fixture
def settings(data_dir):
    base = Settings.from_env()
    return replace(
        base,
        data_dir=data_dir,
        database_url=f"sqlite:///{data_dir / 'library.sqlite'}",
        chroma_host="",
        embedder="hashing",
        chunk_method="recursive",
        chunk_size=120,
        chunk_overlap=20,
        card_provider="heuristic",
        card_limit=None,
    )
