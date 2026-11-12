"""The fine-tuning dataset: papers split into train, validation and test, as Gemini examples.

One example is one paper: the model reads the card instructions and the paper's title and
abstract, and must answer with the card as JSON. The reference cards come from a larger teacher
model (trainer/models.py); here they are only joined with the papers, split and written out.

A paper's split depends only on its arXiv id, so it never changes when the corpus grows, and a
test paper can never leak into a later training set.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path

from surveyscout_common.cards import CARD_FIELDS, CARD_INSTRUCTIONS, CardDraft, card_input
from surveyscout_common.manifest import (
    Manifest,
    make_version_id,
    read_manifest,
    set_latest,
    sha256_file,
    write_manifest,
)
from surveyscout_common.records import PaperRecord

SPLITS = ("train", "val", "test")
CHARS_PER_TOKEN = 4  # a rough rule for English text, used only to estimate the tuning cost
_HAS_TEXT = re.compile(r"[A-Za-z0-9]")


def split_of(arxiv_id: str) -> str:
    """Assign a paper to a split by a hash of its id: 80% train, 10% validation, 10% test."""
    bucket = int(hashlib.sha256(arxiv_id.encode()).hexdigest(), 16) % 10
    if bucket == 0:
        return "test"
    if bucket == 1:
        return "val"
    return "train"


def read_papers(snapshot: Path) -> list[PaperRecord]:
    """Read the papers of a raw snapshot folder."""
    lines = (snapshot / "papers.jsonl").read_text().splitlines()
    return [PaperRecord.model_validate_json(line) for line in lines if line.strip()]


def is_complete(card: CardDraft) -> bool:
    """Whether every field says something: a field that is empty or only '...' is no card.

    A model sometimes answers with valid JSON whose fields are placeholders (the teacher did so
    for 4 of our 500 papers). Such a card must not become a training label or count as valid.
    """
    return all(_HAS_TEXT.search(getattr(card, field)) for field in CARD_FIELDS)


def read_cards(path: Path) -> dict[str, CardDraft]:
    """Read saved cards (one JSON object per line: arxiv_id and card) keyed by paper id.

    Incomplete cards are left out, so `label` asks for them again; a later line for the same
    paper replaces an earlier one.
    """
    if not path.exists():
        return {}
    cards: dict[str, CardDraft] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            card = CardDraft.model_validate(row["card"])
            if is_complete(card):
                cards[row["arxiv_id"]] = card
    return cards


def read_library_cards(path: Path) -> dict[str, CardDraft]:
    """Read the cards the data processor wrote into the library (flat rows), keyed by paper id."""
    if not path.exists():
        return {}
    rows = (json.loads(line) for line in path.read_text().splitlines() if line.strip())
    return {
        row["arxiv_id"]: CardDraft.model_validate({name: row[name] for name in CARD_FIELDS})
        for row in rows
    }


def append_card(path: Path, arxiv_id: str, card: CardDraft) -> None:
    """Add one card to a cards file, so an interrupted run keeps what it already paid for."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps({"arxiv_id": arxiv_id, "card": card.model_dump()}) + "\n")


def card_text(card: CardDraft) -> str:
    """The exact text the tuned model learns to write: the card as one JSON object."""
    return json.dumps(card.model_dump(), ensure_ascii=False)


def tuning_example(record: PaperRecord, card: CardDraft) -> dict:
    """One line of a Gemini supervised-tuning file: instructions, the paper, the card."""
    return {
        "systemInstruction": {"role": "system", "parts": [{"text": CARD_INSTRUCTIONS}]},
        "contents": [
            {"role": "user", "parts": [{"text": card_input(record)}]},
            {"role": "model", "parts": [{"text": card_text(card)}]},
        ],
    }


def _write_jsonl(path: Path, rows: Iterable[dict]) -> int:
    """Write rows as JSON lines and return their total length in characters."""
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text)
    return len(text)


def build(
    data_dir: Path,
    papers: list[PaperRecord],
    cards: dict[str, CardDraft],
    snapshot_version: str,  # the raw snapshot the papers came from, recorded in the manifest
    teacher: str,  # the model that wrote the reference cards
) -> Manifest:
    """Write train.jsonl, val.jsonl and test.jsonl for the papers that have a teacher card."""
    by_split: dict[str, list[PaperRecord]] = {name: [] for name in SPLITS}
    for record in papers:
        if record.arxiv_id in cards:
            by_split[split_of(record.arxiv_id)].append(record)
    if not by_split["train"]:
        raise ValueError("No paper has a teacher card yet; run the label step first")

    params = {"teacher": teacher, "instructions": CARD_INSTRUCTIONS, "split": "sha256(id) % 10"}
    ids = {name: [r.arxiv_id for r in records] for name, records in by_split.items()}
    content = {name: [card_text(cards[i]) for i in ids[name]] for name in SPLITS}
    version_id = make_version_id("cards", [snapshot_version, params, ids, content])
    parent = data_dir / "training"
    folder = parent / version_id
    folder.mkdir(parents=True, exist_ok=True)

    counts: dict[str, int] = {}
    files: dict[str, str] = {}
    for name, records in by_split.items():
        path = folder / f"{name}.jsonl"
        chars = _write_jsonl(path, (tuning_example(r, cards[r.arxiv_id]) for r in records))
        counts[name] = len(records)
        counts[f"{name}_tokens_estimate"] = chars // CHARS_PER_TOKEN
        files[path.name] = sha256_file(path)
    (folder / "splits.json").write_text(json.dumps(ids, indent=2) + "\n")
    files["splits.json"] = sha256_file(folder / "splits.json")

    manifest = Manifest(
        kind="training-cards",
        version_id=version_id,
        inputs={"raw-arxiv": snapshot_version},
        params=params,
        counts=counts,
        files=files,
    )
    write_manifest(folder, manifest)
    set_latest(parent, version_id)
    return manifest


def read_split_ids(folder: Path) -> dict[str, list[str]]:
    """Which papers a dataset version put in each split."""
    return json.loads((folder / "splits.json").read_text())


def dataset_manifest(folder: Path) -> Manifest:
    """The manifest of a dataset version folder."""
    return read_manifest(folder)
