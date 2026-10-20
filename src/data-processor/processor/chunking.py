"""Split text into chunks (L05). The three methods of the llm-rag tutorial:

- char: cut every `size` characters wherever that lands, with `overlap` characters repeated.
- recursive: prefer to cut between paragraphs, then lines, then sentences, then words, and only
  cut inside a word when a word is longer than a chunk. Chunks still respect `size` and overlap.
- semantic: cut between sentences where the meaning shifts, measured with the embedding model;
  groups that are still longer than `size` are cut again with the recursive method.

Abstracts are short, so most papers become one or two chunks; full-text pages later reuse this.
"""

import math
import re
from collections.abc import Callable, Sequence

DEFAULT_SEPARATORS = ("\n\n", "\n", ". ", " ")
METHODS = ("char", "recursive", "semantic")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Embeds many texts at once, as Embedder.embed_documents does
EmbedMany = Callable[[Sequence[str]], list[list[float]]]


def char_split(
    text: str,  # the text to split
    size: int,  # the largest chunk, in characters
    overlap: int,  # characters repeated at the start of the next chunk
) -> list[str]:  # the chunks, in order
    """Cut fixed windows of `size` characters that advance by `size - overlap`."""
    if not 0 <= overlap < size:
        raise ValueError("overlap must be at least 0 and smaller than size")
    if not text.strip():
        return []
    chunks, start = [], 0
    while True:
        chunks.append(text[start : start + size])
        if start + size >= len(text):
            return chunks
        start += size - overlap


def _merge(pieces: list[str], size: int, overlap: int) -> list[str]:
    """Join small pieces into chunks of at most `size`, carrying a tail of about `overlap`."""
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for piece in pieces:
        if current and length + len(piece) > size:
            chunks.append("".join(current).strip())
            while current and (length > overlap or length + len(piece) > size):
                length -= len(current.pop(0))
        current.append(piece)
        length += len(piece)
    if current:
        chunks.append("".join(current).strip())
    return [chunk for chunk in chunks if chunk]


def recursive_split(
    text: str,  # the text to split
    size: int,  # the largest chunk, in characters
    overlap: int,  # roughly how much text consecutive chunks share
    separators: tuple[str, ...] = DEFAULT_SEPARATORS,  # tried in order, coarsest first
) -> list[str]:  # the chunks, in order
    """Split on the coarsest separator present, recurse into pieces that are still too long."""
    if not 0 <= overlap < size:
        raise ValueError("overlap must be at least 0 and smaller than size")
    if not text.strip():
        return []
    if len(text) <= size:
        return [text.strip()]
    separator = next((s for s in separators if s in text), None)
    if separator is None:
        return char_split(text, size, overlap)
    finer = separators[separators.index(separator) + 1 :]
    parts = text.split(separator)
    pieces = [part + separator for part in parts[:-1]] + [parts[-1]]
    small: list[str] = []
    for piece in pieces:
        if len(piece) > size:
            small.extend(p + " " for p in recursive_split(piece, size, overlap, finer))
        else:
            small.append(piece)
    return _merge(small, size, overlap)


def _cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    """1 - cosine similarity: 0 for the same direction, 1 for orthogonal vectors."""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / norm if norm else 1.0


def _percentile(values: Sequence[float], percent: float) -> float:
    """The percent-th percentile with linear interpolation, as numpy computes it by default."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * percent / 100
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def semantic_split(
    text: str,  # the text to split
    embed: EmbedMany,  # the embedding model, applied to many sentences at once
    size: int,  # the largest chunk, in characters
    overlap: int,  # used when a group is cut again with recursive_split
    buffer: int = 1,  # neighbouring sentences on each side that join a sentence's embedding
    percent: float = 95.0,  # break at the distances above this percentile
) -> list[str]:  # the chunks, in order
    """Cut where consecutive sentences are far apart in meaning (the tutorial's SemanticChunker).

    Each sentence is embedded together with `buffer` neighbours on each side, so one short
    sentence does not decide alone; the cosine distance between consecutive windows measures how
    much the topic moves; the largest distances, above the `percent` percentile, become the cuts.
    """
    if not 0 <= overlap < size:
        raise ValueError("overlap must be at least 0 and smaller than size")
    sentences = [s for s in _SENTENCE_END.split(text.strip()) if s]
    if len(sentences) < 3:  # one distance or none: nothing to compare against
        return recursive_split(text, size, overlap)
    windows = [
        " ".join(sentences[max(0, i - buffer) : i + buffer + 1]) for i in range(len(sentences))
    ]
    vectors = embed(windows)
    distances = [_cosine_distance(a, b) for a, b in zip(vectors, vectors[1:], strict=False)]
    threshold = _percentile(distances, percent)
    groups, current = [], [sentences[0]]
    for sentence, distance in zip(sentences[1:], distances, strict=True):
        if distance > threshold:
            groups.append(" ".join(current))
            current = []
        current.append(sentence)
    groups.append(" ".join(current))
    return [piece for group in groups for piece in recursive_split(group, size, overlap)]


def split(
    text: str,
    method: str,
    size: int,
    overlap: int,
    embed: EmbedMany | None = None,  # required by the semantic method only
) -> list[str]:
    """Split with a method by name: 'char', 'recursive' or 'semantic'."""
    if method == "char":
        return char_split(text, size, overlap)
    if method == "recursive":
        return recursive_split(text, size, overlap)
    if method == "semantic":
        if embed is None:
            raise ValueError("The semantic method needs an embedding model")
        return semantic_split(text, embed, size, overlap)
    raise ValueError(f"Unknown chunk method {method!r}; use one of {', '.join(METHODS)}")
