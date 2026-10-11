"""Embedding models, defined once so that documents and queries use the same one (L05).

The data-processor embeds the chunks and the mcp-service embeds each query. If they used two
different models, the vectors would live in two different spaces and every distance would be
meaningless. Both services build their embedder here, and the collection records the embedder's
name in its metadata, so the mcp-service can refuse a collection made with another model.

| name      | model                                    | needs                          |
|-----------|------------------------------------------|--------------------------------|
| minilm    | all-MiniLM-L6-v2, ONNX, runs locally     | nothing (downloads ~80 MB once)|
| openai    | text-embedding-3-small                   | OPENAI_API_KEY                 |
| vertex    | gemini-embedding-001, 256 dimensions     | GCP service account (L10)      |
| hashing   | feature hashing of words, lexical only   | nothing; for tests and offline |
"""

import hashlib
import math
import os
import re
from collections.abc import Callable, Sequence
from typing import Protocol

_WORD = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    """Anything that turns text into vectors of one fixed dimension."""

    name: str
    dimension: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many texts for storage in the vector database."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embed one query, in the same space as the documents."""
        ...


def _batched(items: Sequence[str], size: int) -> list[Sequence[str]]:
    """Split a sequence into consecutive batches of at most `size` items."""
    return [items[i : i + size] for i in range(0, len(items), size)]


class HashingEmbedder:
    """Feature hashing of lower-cased words into a fixed number of signed buckets.

    It needs no model and no network, and it is deterministic, so tests and offline demos use it.
    It only captures shared words, not meaning: two texts with no word in common score zero.
    """

    def __init__(self, dimension: int = 256) -> None:
        """Choose the number of buckets."""
        self.dimension = dimension
        self.name = f"hashing-{dimension}"

    def _vector(self, text: str) -> list[float]:
        """Hash each word into a bucket with a sign, then scale the vector to length 1."""
        vector = [0.0] * self.dimension
        for word in _WORD.findall(text.lower()):
            digest = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=8).digest(), "big")
            sign = 1.0 if digest & 1 else -1.0
            vector[(digest >> 1) % self.dimension] += sign
        norm = math.sqrt(sum(v * v for v in vector))
        return [v / norm for v in vector] if norm else vector

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many texts."""
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        """Embed one query."""
        return self._vector(text)


class MiniLMEmbedder:
    """all-MiniLM-L6-v2 through chromadb's ONNX runtime: semantic, local, free, 384 dimensions."""

    name = "minilm"
    dimension = 384

    def __init__(self) -> None:
        """Load the ONNX model; chromadb downloads it to ~/.cache/chroma on first use."""
        from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

        self._model = ONNXMiniLM_L6_V2()

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many texts, 64 at a time."""
        vectors: list[list[float]] = []
        for batch in _batched(texts, 64):
            vectors.extend([float(x) for x in v] for v in self._model(list(batch)))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        """Embed one query."""
        return self.embed_documents([text])[0]


class OpenAIEmbedder:
    """OpenAI text-embedding-3-small, 1536 dimensions. Reads OPENAI_API_KEY."""

    name = "openai"
    dimension = 1536
    model = "text-embedding-3-small"

    def __init__(self) -> None:
        """Create the OpenAI client from the environment."""
        from openai import OpenAI

        self._client = OpenAI()

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many texts, 256 per request."""
        vectors: list[list[float]] = []
        for batch in _batched(texts, 256):
            response = self._client.embeddings.create(model=self.model, input=list(batch))
            vectors.extend(item.embedding for item in response.data)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        """Embed one query."""
        return self.embed_documents([text])[0]


class VertexEmbedder:
    """gemini-embedding-001 on Vertex AI, cut to 256 dimensions, as in the llm-rag tutorial."""

    name = "vertex"
    dimension = 256
    model = "gemini-embedding-001"

    def __init__(self) -> None:
        """Create the Gemini client; it authenticates with GOOGLE_APPLICATION_CREDENTIALS."""
        from google import genai

        self._client = genai.Client(
            vertexai=True,
            project=os.environ["GCP_PROJECT"],
            location=os.environ.get("GCP_LOCATION", "us-central1"),
        )

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many texts, 100 per request."""
        from google.genai import types

        config = types.EmbedContentConfig(output_dimensionality=self.dimension)
        vectors: list[list[float]] = []
        for batch in _batched(texts, 100):
            response = self._client.models.embed_content(
                model=self.model, contents=list(batch), config=config
            )
            vectors.extend(list(e.values or []) for e in response.embeddings or [])
        return vectors

    def embed_query(self, text: str) -> list[float]:
        """Embed one query."""
        return self.embed_documents([text])[0]


_FACTORIES: dict[str, Callable[[], Embedder]] = {
    "hashing": HashingEmbedder,
    "minilm": MiniLMEmbedder,
    "openai": OpenAIEmbedder,
    "vertex": VertexEmbedder,
}


def available_embedders() -> list[str]:
    """Names accepted by make_embedder."""
    return sorted(_FACTORIES)


def make_embedder(name: str) -> Embedder:
    """Build an embedder by name; 'hashing-256' and 'hashing' are the same model."""
    key = name.split("-")[0] if name.startswith("hashing") else name
    if key not in _FACTORIES:
        raise ValueError(f"Unknown embedder {name!r}; choose one of {available_embedders()}")
    return _FACTORIES[key]()
