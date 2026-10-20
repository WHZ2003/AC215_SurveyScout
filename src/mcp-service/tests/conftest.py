"""A small library built like the data-processor builds it: files, SQLite, a graph, a collection."""

import math
from datetime import date

import chromadb
import pytest
from chromadb.config import Settings as ChromaSettings
from sqlalchemy import create_engine, insert

from mcp_server.library import Library
from surveyscout_common.embeddings import HashingEmbedder
from surveyscout_common.library_schema import (
    authors,
    citations,
    communities,
    concepts,
    metadata,
    paper_authors,
    paper_categories,
    paper_communities,
    paper_concepts,
    paper_edges,
    papers,
)
from surveyscout_common.manifest import Manifest, write_manifest
from surveyscout_common.records import PaperRecord, paper_file_name

PAPERS = [
    PaperRecord(
        arxiv_id="2401.00001",
        title="Long-Context Retrieval Benchmarks",
        abstract="A benchmark for retrieval over long contexts in language models.",
        authors=["Ada Lovelace", "Alan Turing"],
        categories=["cs.CL", "cs.LG"],
        primary_category="cs.CL",
        published=date(2024, 1, 2),
        source="arxiv-api",
    ),
    PaperRecord(
        arxiv_id="2401.00002",
        title="Graph Retrieval for Agents",
        abstract="Agents retrieve over citation graphs with LoRA adapters.",
        authors=["Grace Hopper", "Ada Lovelace"],
        categories=["cs.AI"],
        primary_category="cs.AI",
        published=date(2023, 6, 5),
        source="arxiv-api",
    ),
    PaperRecord(
        arxiv_id="2401.00003",
        title="Protein Folding with Diffusion",
        abstract="A diffusion model for protein structure prediction.",
        authors=["Rosalind Franklin"],
        categories=["q-bio.BM"],
        primary_category="q-bio.BM",
        published=date(2022, 3, 1),
        source="arxiv-api",
    ),
]


@pytest.fixture
def library(tmp_path):
    papers_dir = tmp_path / "library" / "papers"
    papers_dir.mkdir(parents=True)
    for p in PAPERS:
        (papers_dir / paper_file_name(p.arxiv_id)).write_text(
            f"# {p.title}\n\n- arxiv_id: {p.arxiv_id}\n- authors: {', '.join(p.authors)}\n\n"
            f"## Abstract\n\n{p.abstract}\n"
        )
    write_manifest(tmp_path / "library", Manifest(kind="library", version_id="library-test"))
    engine = create_engine(f"sqlite:///{tmp_path / 'lib.sqlite'}")
    metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(
            insert(papers),
            [
                {
                    "arxiv_id": p.arxiv_id,
                    "title": p.title,
                    "abstract": p.abstract,
                    "year": p.year,
                    "published": p.published,
                    "primary_category": p.primary_category,
                    "file_name": paper_file_name(p.arxiv_id),
                    "source_version": "library-test",
                }
                for p in PAPERS
            ],
        )
        names = sorted({a for p in PAPERS for a in p.authors})
        c.execute(insert(authors), [{"author_id": i, "name": n} for i, n in enumerate(names, 1)])
        ids = {n: i for i, n in enumerate(names, 1)}
        c.execute(
            insert(paper_authors),
            [
                {"arxiv_id": p.arxiv_id, "author_id": ids[a], "position": i}
                for p in PAPERS
                for i, a in enumerate(p.authors)
            ],
        )
        c.execute(
            insert(paper_categories),
            [{"arxiv_id": p.arxiv_id, "category": cat} for p in PAPERS for cat in p.categories],
        )
        c.execute(
            insert(citations),
            [
                {"citing_arxiv_id": "2401.00002", "cited_arxiv_id": "2401.00001"},
                {
                    "citing_arxiv_id": "2401.00002",
                    "cited_arxiv_id": "1706.03762",
                    "cited_title": "Attention",
                },
            ],
        )
        # the graph index: papers 1 and 2 share 'retrieval' and 2 cites 1; paper 3 stands alone
        concept_names = ["retrieval", "long context", "citation graph", "diffusion"]
        frequency = {"retrieval": 2}
        c.execute(
            insert(concepts),
            [
                {
                    "concept_id": i,
                    "name": n,
                    "document_frequency": frequency.get(n, 1),
                    "idf": round(math.log(3 / frequency.get(n, 1)), 4),
                }
                for i, n in enumerate(concept_names, 1)
            ],
        )
        c.execute(
            insert(paper_concepts),
            [
                {"arxiv_id": a, "concept_id": i, "weight": 1}
                for a, i in [
                    ("2401.00001", 1),
                    ("2401.00001", 2),
                    ("2401.00002", 1),
                    ("2401.00002", 3),
                    ("2401.00003", 4),
                ]
            ],
        )
        c.execute(
            insert(paper_edges),
            [
                {
                    "source_arxiv_id": source,
                    "target_arxiv_id": target,
                    "relation": relation,
                    "weight": weight,
                    "shared": shared,
                }
                for source, target in [("2401.00001", "2401.00002"), ("2401.00002", "2401.00001")]
                for relation, weight, shared in [
                    ("concepts", 0.4055, ["retrieval"]),
                    ("citation", 1.0986, []),
                ]
            ],
        )
        c.execute(
            insert(communities),
            [{"community_id": 1, "size": 2, "label": "retrieval", "concepts": ["retrieval"]}],
        )
        c.execute(
            insert(paper_communities),
            [{"arxiv_id": a, "community_id": 1} for a in ("2401.00001", "2401.00002")],
        )
    embedder = HashingEmbedder()
    client = chromadb.PersistentClient(
        path=str(tmp_path / "chroma"), settings=ChromaSettings(anonymized_telemetry=False)
    )
    collection = client.create_collection(
        "papers-recursive-hashing-256", metadata={"hnsw:space": "cosine", "embedder": embedder.name}
    )
    texts = [p.text_for_embedding() for p in PAPERS]
    collection.add(
        ids=[f"{p.arxiv_id}#0" for p in PAPERS],
        documents=texts,
        embeddings=embedder.embed_documents(texts),
        metadatas=[
            {
                "arxiv_id": p.arxiv_id,
                "title": p.title,
                "year": p.year,
                "primary_category": p.primary_category,
                "categories": ",".join(p.categories),
                "chunk_index": 0,
            }
            for p in PAPERS
        ],
    )
    processed = tmp_path / "processed"
    processed.mkdir()
    index = Manifest(
        kind="index",
        version_id="index-test",
        params={"collection": "papers-recursive-hashing-256", "embedder": embedder.name},
    )
    (processed / "index.json").write_text(index.model_dump_json())
    (processed / "graph.json").write_text(
        Manifest(kind="graph", version_id="graph-test").model_dump_json()
    )
    return Library.open(tmp_path, engine, client)
