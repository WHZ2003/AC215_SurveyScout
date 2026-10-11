"""Settings of the MCP service, read from the environment (docker-compose.yml sets them)."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Where the library and its indexes are."""

    data_dir: Path
    database_url: str
    chroma_host: str
    chroma_port: int
    port: int

    @classmethod
    def from_env(cls) -> "Settings":
        """Read every setting, with defaults that match docker-compose.yml."""
        return cls(
            data_dir=Path(os.environ.get("DATA_DIR", "../../data")),
            database_url=os.environ.get(
                "DATABASE_URL",
                "postgresql+psycopg://surveyscout:surveyscout@postgres:5432/surveyscout",
            ),
            chroma_host=os.environ.get("CHROMA_HOST", "chromadb"),
            chroma_port=int(os.environ.get("CHROMA_PORT", "8000")),
            port=int(os.environ.get("MCP_PORT", "8080")),
        )
