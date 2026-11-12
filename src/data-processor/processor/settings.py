"""Settings of the data processor, read from the environment (docker-compose.yml sets them)."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Where data lives, which databases to write, and how to chunk and embed."""

    data_dir: Path
    database_url: str
    chroma_host: str
    chroma_port: int
    embedder: str
    chunk_method: str
    chunk_size: int
    chunk_overlap: int
    card_provider: str
    card_limit: int | None
    card_workers: int
    openai_model: str
    deepseek_model: str
    graph_extractor: str
    graph_max_df_ratio: float
    graph_neighbors: int

    @classmethod
    def from_env(cls) -> "Settings":
        """Read every setting, with defaults that match docker-compose.yml."""
        limit = os.environ.get("CARD_LIMIT", "").strip()
        return cls(
            data_dir=Path(os.environ.get("DATA_DIR", "../../data")),
            database_url=os.environ.get(
                "DATABASE_URL",
                "postgresql+psycopg://surveyscout:surveyscout@postgres:5432/surveyscout",
            ),
            chroma_host=os.environ.get("CHROMA_HOST", "chromadb"),
            chroma_port=int(os.environ.get("CHROMA_PORT", "8000")),
            embedder=os.environ.get("EMBEDDER", "minilm"),
            chunk_method=os.environ.get("CHUNK_METHOD", "recursive"),
            chunk_size=int(os.environ.get("CHUNK_SIZE", "1000")),
            chunk_overlap=int(os.environ.get("CHUNK_OVERLAP", "100")),
            card_provider=os.environ.get("CARD_PROVIDER", "heuristic"),
            card_limit=int(limit) if limit else None,
            card_workers=int(os.environ.get("CARD_WORKERS", "8")),
            openai_model=os.environ.get("OPENAI_MODEL", "gpt-5.6-luna"),
            deepseek_model=os.environ.get("DEEPSEEK_MODEL", "deepseek-flash"),
            graph_extractor=os.environ.get("GRAPH_EXTRACTOR", "heuristic"),
            graph_max_df_ratio=float(os.environ.get("GRAPH_MAX_DF_RATIO", "0.1")),
            graph_neighbors=int(os.environ.get("GRAPH_NEIGHBORS", "10")),
        )

    @property
    def library_dir(self) -> Path:
        """The library: one Markdown file per paper, the cards, and a manifest."""
        return self.data_dir / "library"

    @property
    def processed_dir(self) -> Path:
        """Chunks and embeddings derived from the library."""
        return self.data_dir / "processed"
