"""Chunk, embed and load the library into Chroma: the RAG side of the pipeline (L05).

Each stage writes a file and a small manifest into processed/, and skips its work when its
manifest shows the same inputs and parameters, so `docker compose up` does not re-embed:

    processed/chunks-<method>.jsonl               one chunk per line with its metadata
    processed/embeddings-<method>-<embedder>.jsonl one vector per chunk
    processed/index.json                           the collection the mcp-service must read

The collection records which embedder made its vectors. The mcp-service reads processed/index.json
and embeds queries with the same embedder (surveyscout_common.embeddings), as L05 requires.
"""

import json
import logging
from pathlib import Path
from typing import Any

from processor import chunking
from processor.library import read_jsonl_records
from processor.settings import Settings
from surveyscout_common.embeddings import Embedder, make_embedder
from surveyscout_common.manifest import Manifest, make_version_id, read_manifest, sha256_file

log = logging.getLogger(__name__)

INDEX_FILE = "index.json"
BATCH = 500


def _read_stage(path: Path) -> Manifest | None:
    """Read a stage manifest written by _write_stage, or None."""
    return Manifest.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None


def _write_stage(path: Path, manifest: Manifest) -> Manifest:
    """Write a stage manifest next to the stage's output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read one JSON object per line."""
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def collection_name(method: str, embedder: str) -> str:
    """Chroma collection names allow letters, digits, dots, dashes and underscores."""
    return f"papers-{method}-{embedder}".replace("_", "-")


def chunk_stage(settings: Settings, embedder: Embedder | None = None) -> Manifest:
    """Split every paper's title and abstract into chunks with their search metadata."""
    library = read_manifest(settings.library_dir)
    arxiv_version = library.inputs["arxiv"]
    params = {
        "arxiv": arxiv_version,
        "method": settings.chunk_method,
        "size": settings.chunk_size,
        "overlap": settings.chunk_overlap,
    }
    embed = None
    if settings.chunk_method == "semantic":  # the cuts depend on the model, so it is a parameter
        model = embedder or make_embedder(settings.embedder)
        embed = model.embed_documents
        params["embedder"] = model.name
    out = settings.processed_dir / f"chunks-{settings.chunk_method}.jsonl"
    stage_path = out.with_suffix(".json")
    previous = _read_stage(stage_path)
    if previous and previous.params == params and out.exists():
        # Citation enrichment changes the library, but not title/abstract chunks.
        if previous.inputs.get("library") != library.version_id:
            previous = previous.model_copy(
                update={"inputs": {**previous.inputs, "library": library.version_id}}
            )
            _write_stage(stage_path, previous)
        log.info("Chunks are up to date (%s)", previous.version_id)
        return previous
    records = read_jsonl_records(
        settings.data_dir / "raw" / "arxiv" / arxiv_version / "papers.jsonl"
    )
    lines = []
    for record in records:
        pieces = chunking.split(
            record.text_for_embedding(),
            settings.chunk_method,
            settings.chunk_size,
            settings.chunk_overlap,
            embed,
        )
        for index, text in enumerate(pieces):
            metadata = {
                "arxiv_id": record.arxiv_id,
                "title": record.title[:300],
                "year": record.year or -1,
                "primary_category": record.primary_category or "unknown",
                "categories": ",".join(record.categories),
                "chunk_index": index,
            }
            lines.append(
                json.dumps({"id": f"{record.arxiv_id}#{index}", "text": text, "metadata": metadata})
            )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(line + "\n" for line in lines), encoding="utf-8", newline="\n")
    digest = sha256_file(out)
    manifest = Manifest(
        kind="chunks",
        version_id=make_version_id("chunks", {"params": params, "content": digest}),
        inputs={"arxiv": arxiv_version, "library": library.version_id},
        params=params,
        counts={"papers": len(records), "chunks": len(lines)},
        files={out.name: digest},
    )
    log.info("Chunked %d papers into %d chunks", len(records), len(lines))
    return _write_stage(stage_path, manifest)


def embed_stage(settings: Settings, embedder: Embedder | None = None) -> Manifest:
    """Embed every chunk with the configured embedder; skipped when nothing changed."""
    chunks_path = settings.processed_dir / f"chunks-{settings.chunk_method}.jsonl"
    chunks_manifest = _read_stage(chunks_path.with_suffix(".json"))
    if chunks_manifest is None:
        raise FileNotFoundError("No chunks yet: run `python -m processor.cli chunk` first")
    embedder = embedder or make_embedder(settings.embedder)
    params = {
        "chunks": chunks_manifest.version_id,
        "embedder": embedder.name,
        "dimension": embedder.dimension,
    }
    out = settings.processed_dir / f"embeddings-{settings.chunk_method}-{embedder.name}.jsonl"
    stage_path = out.with_suffix(".json")
    previous = _read_stage(stage_path)
    if previous and previous.params == params and out.exists():
        log.info("Embeddings are up to date (%s)", previous.version_id)
        return previous
    chunks = _read_jsonl(chunks_path)
    log.info("Embedding %d chunks with %s", len(chunks), embedder.name)
    vectors = embedder.embed_documents([c["text"] for c in chunks])
    out.write_text(
        "".join(
            json.dumps({"id": c["id"], "embedding": v}) + "\n"
            for c, v in zip(chunks, vectors, strict=True)
        ),
        encoding="utf-8",
        newline="\n",
    )
    digest = sha256_file(out)
    manifest = Manifest(
        kind="embeddings",
        version_id=make_version_id("embeddings", {"params": params, "content": digest}),
        inputs={"chunks": chunks_manifest.version_id},
        params=params,
        counts={"vectors": len(vectors)},
        files={out.name: digest},
    )
    return _write_stage(stage_path, manifest)


def make_chroma_client(settings: Settings) -> Any:  # noqa: ANN401 - chromadb's client types vary
    """An HTTP client for the chromadb service, or a local persistent client when no host is set."""
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    chroma_settings = ChromaSettings(anonymized_telemetry=False)
    if settings.chroma_host:
        return chromadb.HttpClient(
            host=settings.chroma_host, port=settings.chroma_port, settings=chroma_settings
        )
    return chromadb.PersistentClient(
        path=str(settings.data_dir / "chromadb-local"), settings=chroma_settings
    )


def load_stage(settings: Settings, client: Any, embedder_name: str | None = None) -> Manifest:  # noqa: ANN401
    """Load chunks and their vectors into a fresh Chroma collection and record it in index.json."""
    embedder_name = embedder_name or make_embedder(settings.embedder).name
    chunks_path = settings.processed_dir / f"chunks-{settings.chunk_method}.jsonl"
    embeddings_path = (
        settings.processed_dir / f"embeddings-{settings.chunk_method}-{embedder_name}.jsonl"
    )
    embeddings_manifest = _read_stage(embeddings_path.with_suffix(".json"))
    chunks_manifest = _read_stage(chunks_path.with_suffix(".json"))
    if embeddings_manifest is None or chunks_manifest is None:
        raise FileNotFoundError("No embeddings yet: run `chunk` and `embed` first")
    name = collection_name(settings.chunk_method, embedder_name)
    index_path = settings.processed_dir / INDEX_FILE
    previous = _read_stage(index_path)
    expected = chunks_manifest.counts["chunks"]
    if (
        previous
        and previous.inputs.get("embeddings") == embeddings_manifest.version_id
        and name in [c.name for c in client.list_collections()]
        and client.get_collection(name).count() == expected
    ):
        collection = client.get_collection(name)
        library_version = chunks_manifest.inputs["library"]
        if (collection.metadata or {}).get("library_version") != library_version:
            # Chroma rejects hnsw:space in modify(), even when unchanged. The
            # distance metric stays in the collection's immutable configuration.
            collection.modify(
                metadata={
                    **{k: v for k, v in (collection.metadata or {}).items() if k != "hnsw:space"},
                    "library_version": library_version,
                }
            )
        if previous.inputs.get("library") != library_version:
            previous = previous.model_copy(
                update={
                    "inputs": {**previous.inputs, "library": library_version},
                    "version_id": make_version_id(
                        "index",
                        {
                            "collection": name,
                            "collection_id": str(collection.id),
                            "embeddings": embeddings_manifest.version_id,
                            "library": library_version,
                        },
                    ),
                }
            )
            _write_stage(index_path, previous)
        log.info("Collection %s is up to date (%d chunks)", name, expected)
        return previous
    if name in [c.name for c in client.list_collections()]:
        client.delete_collection(name)
    collection = client.create_collection(
        name,
        metadata={
            "hnsw:space": "cosine",
            "embedder": embedder_name,
            "dimension": embeddings_manifest.params["dimension"],
            "chunk_method": settings.chunk_method,
            "library_version": chunks_manifest.inputs["library"],
        },
    )
    chunks = _read_jsonl(chunks_path)
    vectors = {row["id"]: row["embedding"] for row in _read_jsonl(embeddings_path)}
    for start in range(0, len(chunks), BATCH):
        batch = chunks[start : start + BATCH]
        collection.add(
            ids=[c["id"] for c in batch],
            documents=[c["text"] for c in batch],
            metadatas=[c["metadata"] for c in batch],
            embeddings=[vectors[c["id"]] for c in batch],
        )
    manifest = Manifest(
        kind="index",
        version_id=make_version_id(
            "index",
            {
                "collection": name,
                "collection_id": str(collection.id),  # a reload makes a new collection id
                "embeddings": embeddings_manifest.version_id,
                "library": chunks_manifest.inputs["library"],
            },
        ),
        inputs={
            "library": chunks_manifest.inputs["library"],
            "chunks": chunks_manifest.version_id,
            "embeddings": embeddings_manifest.version_id,
        },
        params={
            "collection": name,
            "collection_id": str(collection.id),
            "embedder": embedder_name,
            "chunk_method": settings.chunk_method,
            "space": "cosine",
        },
        counts={"chunks": collection.count(), "papers": chunks_manifest.counts["papers"]},
    )
    log.info("Loaded %d chunks into %s", manifest.counts["chunks"], name)
    return _write_stage(index_path, manifest)
