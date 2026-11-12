"""Data versions: every pipeline output folder carries a manifest that names its version.

A version id is readable and content-addressed: `arxiv-20261011-3f2a9c1b` says what it is, when it
was made, and the first eight hex digits of a hash over its parameters and output files. The
manifest records the version ids of its inputs, so any artifact can be traced back to the raw
snapshot it came from. DVC versions the same folders in GCS (docs/data_versioning.md).
"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

MANIFEST_NAME = "manifest.json"
LATEST_NAME = "LATEST"


def sha256_file(path: Path) -> str:
    """Hash a file in 1 MB blocks, so large snapshots do not need to fit in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def stable_hash(payload: Any) -> str:  # noqa: ANN401 - any JSON-serializable value is accepted
    """Hash any JSON-serializable value independently of key order."""
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def make_version_id(prefix: str, payload: Any, when: datetime | None = None) -> str:  # noqa: ANN401
    """Build a readable version id: prefix, UTC date, and a short hash of the payload."""
    moment = when or datetime.now(UTC)
    return f"{prefix}-{moment:%Y%m%d}-{stable_hash(payload)[:8]}"


class Manifest(BaseModel):
    """What a pipeline step produced, from which inputs, with which parameters."""

    kind: str = Field(description="Which step wrote it: raw-arxiv, raw-s2, library, index")
    version_id: str = Field(description="The id of this output, used by downstream steps")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    inputs: dict[str, str] = Field(default_factory=dict, description="Input name -> version id")
    params: dict[str, Any] = Field(default_factory=dict, description="Parameters of the step")
    counts: dict[str, int] = Field(default_factory=dict, description="Record counts")
    files: dict[str, str] = Field(default_factory=dict, description="File name -> sha256")


def write_manifest(folder: Path, manifest: Manifest) -> Path:
    """Write manifest.json into an output folder."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / MANIFEST_NAME
    path.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


def read_manifest(folder: Path) -> Manifest:
    """Read the manifest.json of an output folder."""
    return Manifest.model_validate_json((folder / MANIFEST_NAME).read_text(encoding="utf-8"))


def set_latest(parent: Path, version_id: str) -> None:
    """Point parent/LATEST at a version folder, so the next step finds it without arguments."""
    parent.mkdir(parents=True, exist_ok=True)
    (parent / LATEST_NAME).write_text(version_id + "\n", encoding="utf-8", newline="\n")


def resolve_version(parent: Path, version: str = "latest") -> Path:
    """Turn 'latest' or an explicit version id into the version's folder."""
    if version == "latest":
        latest = parent / LATEST_NAME
        if not latest.exists():
            raise FileNotFoundError(f"No {LATEST_NAME} in {parent}; run the step that writes it")
        version = latest.read_text(encoding="utf-8").strip()
    folder = parent / version
    if not folder.is_dir():
        raise FileNotFoundError(f"No version folder {folder}")
    return folder
