"""Build the library: one Markdown file per paper, readable by people, grep and agents.

    library/papers/<arxiv_id>.md    title, metadata, abstract, card, and citations in the library
    library/cards.jsonl             the paper cards (expensive to make, so kept across rebuilds)
    library/manifest.json           which raw snapshots the library was built from

The files are the source of truth that DVC versions. PostgreSQL and Chroma are indexes rebuilt
from them, so they never need to be backed up on their own.
"""

import logging
import shutil
from collections import defaultdict
from pathlib import Path

from surveyscout_common.manifest import (
    Manifest,
    make_version_id,
    read_manifest,
    resolve_version,
    sha256_file,
    stable_hash,
    write_manifest,
)
from surveyscout_common.records import CitationEdge, PaperCard, PaperRecord, paper_file_name

log = logging.getLogger(__name__)

CARDS_FILE = "cards.jsonl"


def read_jsonl_records(path: Path) -> list[PaperRecord]:
    """Read paper records, one JSON object per line."""
    with path.open(encoding="utf-8") as handle:
        return [PaperRecord.model_validate_json(line) for line in handle if line.strip()]


def read_edges(path: Path) -> list[CitationEdge]:
    """Read citation edges, one JSON object per line."""
    with path.open(encoding="utf-8") as handle:
        return [CitationEdge.model_validate_json(line) for line in handle if line.strip()]


def read_cards(library_dir: Path) -> dict[str, PaperCard]:
    """The existing cards by arXiv id; an empty dict before any card was made."""
    path = library_dir / CARDS_FILE
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        cards = [PaperCard.model_validate_json(line) for line in handle if line.strip()]
    return {card.arxiv_id: card for card in cards}


def write_cards(library_dir: Path, cards: dict[str, PaperCard]) -> None:
    """Write every card, sorted by arXiv id so the file only changes when a card does."""
    library_dir.mkdir(parents=True, exist_ok=True)
    lines = [cards[key].model_dump_json() + "\n" for key in sorted(cards)]
    (library_dir / CARDS_FILE).write_text("".join(lines), encoding="utf-8", newline="\n")


def find_citations(raw_dir: Path, arxiv_version: str) -> tuple[str | None, list[CitationEdge]]:
    """The latest citation snapshot built from this paper snapshot, if there is one."""
    s2_dir = raw_dir / "s2"
    try:
        folder = resolve_version(s2_dir)
    except FileNotFoundError:
        return None, []
    manifest = read_manifest(folder)
    if manifest.inputs.get("arxiv") != arxiv_version:
        log.warning("Citation snapshot %s is for another paper snapshot; skipping it", folder.name)
        return None, []
    return manifest.version_id, read_edges(folder / "citations.jsonl")


def render_markdown(
    record: PaperRecord,  # the paper
    card: PaperCard | None,  # its card, if made
    cites: list[tuple[str, str]],  # (arxiv id, title) of library papers it cites
    cited_by: list[tuple[str, str]],  # (arxiv id, title) of library papers citing it
) -> str:  # the file's text
    """Write one paper's file: metadata lines first, so grep finds them in a predictable form."""
    lines = [
        f"# {record.title}",
        "",
        f"- arxiv_id: {record.arxiv_id}",
        f"- year: {record.year or 'unknown'}",
        f"- published: {record.published or 'unknown'}",
        f"- primary_category: {record.primary_category or 'unknown'}",
        f"- categories: {', '.join(record.categories)}",
        f"- authors: {', '.join(record.authors)}",
        f"- url: https://arxiv.org/abs/{record.arxiv_id}",
    ]
    if record.doi:
        lines.append(f"- doi: {record.doi}")
    lines += ["", "## Abstract", "", record.abstract, "", "## Card", ""]
    if card:
        lines += [
            f"- contribution: {card.contribution}",
            f"- method: {card.method}",
            f"- setting: {card.setting}",
            f"- key_result: {card.key_result}",
            f"- limitation: {card.limitation}",
            f"- generated_by: {card.generated_by}",
        ]
    else:
        lines.append("_No card yet: `python -m processor.cli cards` writes one._")
    lines += ["", "## Citations within the library", ""]
    lines += [f"- cites {arxiv_id}: {title}" for arxiv_id, title in cites] or ["- cites: none"]
    lines += [f"- cited by {arxiv_id}: {title}" for arxiv_id, title in cited_by] or [
        "- cited by: none"
    ]
    return "\n".join(lines) + "\n"


def render_papers(
    records: list[PaperRecord],
    edges: list[CitationEdge],
    cards: dict[str, PaperCard],
) -> dict[str, str]:  # file name -> text
    """Render every paper's file in memory, with the citations inside the library."""
    titles = {r.arxiv_id: r.title for r in records}
    cites: dict[str, list[tuple[str, str]]] = defaultdict(list)
    cited_by: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for edge in edges:
        if edge.cited_arxiv_id in titles and edge.citing_arxiv_id in titles:
            cites[edge.citing_arxiv_id].append((edge.cited_arxiv_id, titles[edge.cited_arxiv_id]))
            cited_by[edge.cited_arxiv_id].append(
                (edge.citing_arxiv_id, titles[edge.citing_arxiv_id])
            )
    return {
        paper_file_name(record.arxiv_id): render_markdown(
            record, cards.get(record.arxiv_id), cites[record.arxiv_id], cited_by[record.arxiv_id]
        )
        for record in records
    }


def write_paper_files(library_dir: Path, texts: dict[str, str]) -> int:  # files written
    """Rewrite library/papers/ from scratch, so papers that left the corpus leave the library."""
    papers_dir = library_dir / "papers"
    if papers_dir.exists():
        shutil.rmtree(papers_dir)
    papers_dir.mkdir(parents=True)
    for name, text in texts.items():
        (papers_dir / name).write_text(text, encoding="utf-8", newline="\n")
    return len(texts)


def up_to_date(library_dir: Path, inputs: dict[str, str], files: dict[str, str]) -> Manifest | None:
    """The existing library, when it was built from the same inputs into the same files."""
    try:
        previous = read_manifest(library_dir)
    except (FileNotFoundError, ValueError):
        return None
    papers = library_dir / "papers"
    if previous.inputs != inputs or previous.files != files or not papers.is_dir():
        return None
    if len(list(papers.glob("*.md"))) != previous.counts.get("papers"):
        return None  # someone deleted files: rebuild them
    return previous


def build_library(
    data_dir: Path,  # holds raw/ and library/
    snapshot: str = "latest",  # paper snapshot version id
) -> Manifest:  # the library's manifest
    """Build library/ from a paper snapshot and its citation snapshot, keeping existing cards.

    The version id is content-addressed: the same snapshots and cards render the same files, and
    then the existing version is kept, date included. Re-running the pipeline on another day
    therefore does not invent a new library version, and nothing downstream (the database, the
    index, the review memory that records which library it read) sees a change that is not there.
    """
    raw_dir = data_dir / "raw"
    library_dir = data_dir / "library"
    arxiv_folder = resolve_version(raw_dir / "arxiv", snapshot)
    records = read_jsonl_records(arxiv_folder / "papers.jsonl")
    s2_version, edges = find_citations(raw_dir, arxiv_folder.name)
    ids = {r.arxiv_id for r in records}
    cards = {key: card for key, card in read_cards(library_dir).items() if key in ids}
    write_cards(library_dir, cards)
    texts = render_papers(records, edges, cards)
    inputs = {"arxiv": arxiv_folder.name} | ({"s2": s2_version} if s2_version else {})
    cards_digest = sha256_file(library_dir / CARDS_FILE)
    files = {CARDS_FILE: cards_digest, "papers": stable_hash(texts)}
    previous = up_to_date(library_dir, inputs, files)
    if previous is not None:
        log.info("Library %s is up to date", previous.version_id)
        return previous
    count = write_paper_files(library_dir, texts)
    manifest = Manifest(
        kind="library",
        version_id=make_version_id("library", {"inputs": inputs, "files": files}),
        inputs=inputs,
        counts={
            "papers": count,
            "citations": len(edges),
            "citations_within_library": sum(e.cited_arxiv_id in ids for e in edges),
            "cards": len(cards),
        },
        files=files,
    )
    write_manifest(library_dir, manifest)
    log.info("Library %s: %s", manifest.version_id, manifest.counts)
    return manifest
