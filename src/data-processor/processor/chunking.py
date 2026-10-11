"""Split text into chunks (L05). Two methods, as in the llm-rag tutorial:

- char: cut every `size` characters wherever that lands, with `overlap` characters repeated.
- recursive: prefer to cut between paragraphs, then lines, then sentences, then words, and only
  cut inside a word when a word is longer than a chunk. Chunks still respect `size` and overlap.

Abstracts are short, so most papers become one or two chunks; full-text pages later reuse this.
"""

DEFAULT_SEPARATORS = ("\n\n", "\n", ". ", " ")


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


def split(text: str, method: str, size: int, overlap: int) -> list[str]:
    """Split with a method by name: 'char' or 'recursive'."""
    if method == "char":
        return char_split(text, size, overlap)
    if method == "recursive":
        return recursive_split(text, size, overlap)
    raise ValueError(f"Unknown chunk method {method!r}; use 'char' or 'recursive'")
