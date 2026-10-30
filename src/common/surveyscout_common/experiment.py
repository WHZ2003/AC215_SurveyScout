"""Immutable experiment bundles and resumable embedding caches, separate from index.json."""

import json
import platform
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import scipy

from surveyscout_common.embeddings import Embedder, MiniLMEmbedder
from surveyscout_common.manifest import sha256_file, stable_hash
from surveyscout_common.qwen import QwenEmbedder
from surveyscout_common.retrieval import ExactRetriever, normalized


def implementation_identity() -> dict:
    """Record the exact evaluator/encoder source and numeric runtime for reproducibility."""
    folder = Path(__file__).parent
    return {
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "source_sha256": {
            name: sha256_file(folder / name)
            for name in (
                "embeddings.py",
                "qwen.py",
                "lexical.py",
                "retrieval.py",
                "experiment.py",
                "evaluation.py",
            )
        },
    }


def read_rows(path: Path) -> list[dict]:
    """Read UTF-8 JSONL records."""
    with path.open(encoding="utf-8-sig") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def write_rows(path: Path, rows: list[dict]) -> None:
    """Write JSONL with stable UTF-8 encoding and LF newlines."""
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


class StrictMiniLMEmbedder(MiniLMEmbedder):
    """Controlled experiments reject token truncation; the production baseline is unchanged."""

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Inspect overflow before encoding; only the explicit generation CLI uses this class."""
        self._model._download_model_if_not_exists()
        for text in texts:
            if self._model.tokenizer.encode(text).overflowing:
                raise ValueError("MiniLM input exceeds 256 tokens; prepare smaller shared chunks")
        return super().embed_documents(texts)


class DenseCache:
    """A cache-only MiniLM reader unless an explicit local embedder is supplied."""

    identity = {
        "model": "all-MiniLM-L6-v2",
        "backend": "chromadb-onnx",
        "dimension": 384,
        "truncation": "reject-over-256",
    }

    def __init__(self, folder: Path, embedder: Embedder | None = None) -> None:
        """An injected embedder generates misses; normal evaluation has no generator."""
        self.folder, self.embedder = folder, embedder

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Cache per text, validating dimensions and content hashes on reuse."""
        found, missing, keys = {}, {}, []
        for text in texts:
            key = stable_hash({"identity": self.identity, "text": text})
            keys.append(key)
            path = self.folder / f"{key}.json"
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                vector = record["vector"]
                if record.get("sha256") != stable_hash(vector):
                    raise ValueError("MiniLM cache checksum mismatch")
                if len(vector) != 384:
                    raise ValueError("MiniLM dimension mismatch")
                normalized([vector])
                found[key] = vector
            else:
                missing[key] = text
        if missing and self.embedder is None:
            raise RuntimeError("MiniLM cache miss; generate embeddings explicitly first")
        if missing and (self.embedder.name != "minilm" or self.embedder.dimension != 384):
            raise ValueError("Experiment MiniLM cache requires the MiniLM contract")
        pending = list(missing)
        for start in range(0, len(pending), 64):
            batch = pending[start : start + 64]
            vectors = self.embedder.embed_documents([missing[key] for key in batch])
            if len(vectors) != len(batch) or any(len(v) != 384 for v in vectors):
                raise ValueError("MiniLM dimension or batch length mismatch")
            normalized(vectors)
            for key, vector in zip(batch, vectors, strict=True):
                path = self.folder / f"{key}.json"
                self.folder.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(".tmp")
                temporary.write_text(
                    json.dumps({"vector": vector, "sha256": stable_hash(vector)}), encoding="utf-8"
                )
                temporary.replace(path)
                found[key] = vector
        return [found[key] for key in keys]

    def embed_query(self, text: str) -> list[float]:
        """MiniLM uses the same encoding for queries and documents."""
        return self.embed_documents([text])[0]


def build_bundle(prepared: Path, output: Path, mini: DenseCache, qwen: QwenEmbedder) -> dict:
    """Publish only a complete immutable bundle; interrupted generations reuse their caches."""
    if output.exists():
        raise FileExistsError("Experiment bundle already exists; choose a new output")
    prepared_manifest = verify_files(prepared)
    if prepared_manifest.get("kind") != "retrieval-inputs":
        raise ValueError("Expected prepared retrieval inputs")
    papers, chunks = read_rows(prepared / "papers.jsonl"), read_rows(prepared / "chunks.jsonl")
    texts = [c["text"] for c in chunks]
    # Run in batches so provider caches make interrupted work reusable without publishing an index.
    # Complete the local token-length checks before any paid document request can occur.
    mini_vectors = mini.embed_documents(texts)
    dense, sparse = [], []
    for start in range(0, len(texts), 10):
        batch = texts[start : start + 10]
        vectors = qwen.embed(batch, "document")
        dense.extend(v.dense for v in vectors)
        sparse.extend(v.sparse for v in vectors)
    ExactRetriever(papers, chunks, mini_vectors, dense, sparse)
    stage = output.with_name(output.name + ".building")
    stage.mkdir(parents=True, exist_ok=False)
    write_rows(stage / "papers.jsonl", papers)
    write_rows(stage / "chunks.jsonl", chunks)
    write_rows(stage / "sparse.jsonl", [{"weights": s} for s in sparse])
    np.save(stage / "minilm.npy", np.asarray(mini_vectors, dtype=np.float32), allow_pickle=False)
    np.save(stage / "qwen.npy", np.asarray(dense, dtype=np.float32), allow_pickle=False)
    manifest = {
        "kind": "retrieval-experiment",
        "schema_version": 1,
        "implementation": implementation_identity(),
        "inputs": prepared_manifest,
        "minilm": mini.identity,
        "qwen": qwen.identity,
        "aggregation": "max_chunk_then_paper",
        "dense_metric": "cosine",
        "sparse_metric": "inner_product",
        "files": {p.name: sha256_file(p) for p in sorted(stage.iterdir())},
    }
    manifest["version_id"] = "retrieval-" + stable_hash(manifest)[:16]
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    stage.rename(output)
    return manifest


def verify_files(folder: Path) -> dict:
    """Check every manifest file, rejecting path traversal or modified artifacts."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if not manifest.get("files"):
        raise ValueError("Empty artifact manifest")
    for name, expected in manifest["files"].items():
        if Path(name).name != name or "\\" in name or "/" in name:
            raise ValueError("Artifact paths must be simple file names")
        if sha256_file(folder / name) != expected:
            raise ValueError(f"Artifact checksum mismatch: {name}")
    return manifest


def load_bundle(folder: Path) -> tuple[ExactRetriever, dict]:
    """Open a verified bundle without instantiating any embedding client."""
    manifest = verify_files(folder)
    if manifest.get("minilm") != DenseCache.identity:
        raise ValueError("Unsupported bundle MiniLM encoding contract")
    if manifest.get("kind") != "retrieval-experiment":
        raise ValueError("Not a retrieval experiment bundle")
    sparse = [
        {int(k): v for k, v in r["weights"].items()} for r in read_rows(folder / "sparse.jsonl")
    ]
    retriever = ExactRetriever(
        read_rows(folder / "papers.jsonl"),
        read_rows(folder / "chunks.jsonl"),
        np.load(folder / "minilm.npy", allow_pickle=False),
        np.load(folder / "qwen.npy", allow_pickle=False),
        sparse,
    )
    if retriever.matrices["qwen_dense"].shape[1] != manifest["qwen"]["dimension"]:
        raise ValueError("Bundle Qwen dimension mismatch")
    if retriever.matrices["minilm"].shape[1] != 384:
        raise ValueError("Bundle MiniLM dimension mismatch")
    return retriever, manifest


def bundle_qwen(manifest: dict, cache: Path, allow_network: bool = False) -> QwenEmbedder:
    """Reconstruct the recorded document model for queries, ignoring changed env settings."""
    identity = manifest["qwen"]
    if identity["model"] != QwenEmbedder.model:
        raise ValueError("Unsupported bundle Qwen model")
    return QwenEmbedder.from_env(
        cache,
        dimension=identity["dimension"],
        endpoint=identity["endpoint"],
        instruct=identity["instruct"],
        allow_network=allow_network,
    )
