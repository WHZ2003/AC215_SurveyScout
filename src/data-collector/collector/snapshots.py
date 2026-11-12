"""Write collected records into versioned raw snapshots under DATA_DIR/raw.

    raw/arxiv/<version_id>/papers.jsonl      one PaperRecord per line, sorted by arxiv_id
    raw/arxiv/<version_id>/manifest.json     parameters, counts and file hashes
    raw/arxiv/LATEST                         the version the next step uses by default
    raw/s2/<version_id>/citations.jsonl      one CitationEdge per line
    raw/s2/<version_id>/manifest.json        names the arxiv version it was built from
    raw/s2/<version_id>/missing.txt          papers whose references did not arrive (if any)

A snapshot is never overwritten. Asking again with the same parameters reuses the latest snapshot
unless --force is given, so `docker compose up` can run the collector every time cheaply.
"""

import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from surveyscout_common.manifest import (
    LATEST_NAME,
    Manifest,
    make_version_id,
    read_manifest,
    set_latest,
    sha256_file,
    write_manifest,
)
from surveyscout_common.records import CitationEdge, PaperRecord

log = logging.getLogger(__name__)


def latest_manifest(parent: Path) -> Manifest | None:
    """The manifest of parent/LATEST, or None when nothing was collected yet."""
    pointer = parent / LATEST_NAME
    if not pointer.exists():
        return None
    folder = parent / pointer.read_text(encoding="utf-8").strip()
    return read_manifest(folder) if (folder / "manifest.json").exists() else None


def reusable(parent: Path, params: dict[str, Any], force: bool) -> Manifest | None:
    """The latest snapshot if it was made with the same parameters and no refresh is forced."""
    manifest = None if force else latest_manifest(parent)
    if manifest and manifest.params == params:
        log.info("Reusing %s: same parameters (use --force to collect again)", manifest.version_id)
        return manifest
    return None


def _write_versioned(
    parent: Path,  # raw/arxiv or raw/s2
    kind: str,  # raw-arxiv or raw-s2
    prefix: str,  # arxiv or s2
    file_name: str,  # papers.jsonl or citations.jsonl
    lines: list[str],  # one JSON object per line
    params: dict[str, Any],  # how the data was collected
    counts: dict[str, int],  # what was collected
    inputs: dict[str, str] | None = None,  # upstream version ids
) -> Manifest:  # the manifest of the new snapshot
    """Write lines to a temporary folder, name it by its content, and point LATEST at it."""
    incoming = parent / "_incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    data_path = incoming / file_name
    data_path.write_text("".join(line + "\n" for line in lines), encoding="utf-8", newline="\n")
    digest = sha256_file(data_path)
    version_id = make_version_id(prefix, {"params": params, "content": digest})
    folder = parent / version_id
    folder.mkdir(parents=True, exist_ok=True)
    data_path.replace(folder / file_name)
    incoming.rmdir()
    manifest = Manifest(
        kind=kind,
        version_id=version_id,
        inputs=inputs or {},
        params=params,
        counts=counts,
        files={file_name: digest},
    )
    write_manifest(folder, manifest)
    set_latest(parent, version_id)
    log.info("Wrote %s with %s", folder, counts)
    return manifest


def write_papers(
    parent: Path, records: Iterable[PaperRecord], params: dict[str, Any]
) -> Manifest:  # manifest of the new raw/arxiv snapshot
    """Deduplicate records by arXiv id, sort them, and write a new paper snapshot."""
    unique: dict[str, PaperRecord] = {}
    for record in records:
        unique.setdefault(record.arxiv_id, record)
    lines = [unique[key].model_dump_json() for key in sorted(unique)]
    return _write_versioned(
        parent, "raw-arxiv", "arxiv", "papers.jsonl", lines, params, {"papers": len(lines)}
    )


MISSING_FILE = "missing.txt"


def write_citations(
    parent: Path,
    edges: Iterable[CitationEdge],
    params: dict[str, Any],
    arxiv_version: str,
    missing: list[str] | None = None,  # papers whose references could not be fetched this time
) -> Manifest:  # manifest of the new raw/s2 snapshot
    """Write a new citation snapshot that names the paper snapshot it came from."""
    missing = missing or []
    lines = [edge.model_dump_json() for edge in edges]
    with_arxiv = sum('"cited_arxiv_id":null' not in line for line in lines)
    counts = {"edges": len(lines), "edges_to_arxiv": with_arxiv, "papers_failed": len(missing)}
    manifest = _write_versioned(
        parent, "raw-s2", "s2", "citations.jsonl", lines, params, counts, {"arxiv": arxiv_version}
    )
    if missing:  # the next run fetches only these and keeps the edges above
        (parent / manifest.version_id / MISSING_FILE).write_text(
            "".join(f"{i}\n" for i in missing), encoding="utf-8", newline="\n"
        )
    return manifest


def read_citations(folder: Path) -> tuple[list[CitationEdge], list[str] | None]:
    """The edges of a citation snapshot, and the papers it is missing (None: not recorded)."""
    with (folder / "citations.jsonl").open(encoding="utf-8") as handle:
        edges = [CitationEdge.model_validate_json(line) for line in handle if line.strip()]
    missing_path = folder / MISSING_FILE
    missing = missing_path.read_text(encoding="utf-8").split() if missing_path.exists() else None
    return edges, missing


def read_papers(folder: Path) -> list[PaperRecord]:
    """Read the records of a paper snapshot folder."""
    with (folder / "papers.jsonl").open(encoding="utf-8") as handle:
        return [PaperRecord.model_validate_json(line) for line in handle if line.strip()]
