"""Paper cards: the first agent system maintains the library by summarizing each paper once.

Following the TF's advice, every paper gets a fixed-schema card when it enters the library, so
the review workflow later reads short cards instead of raw abstracts (context engineering, L07).
Two writers exist: an LLM writer (OpenAI structured output) and a heuristic writer that picks
sentences by cue words; the heuristic needs no key and makes the pipeline run offline.
"""

import logging
import re
from typing import Protocol

from pydantic import BaseModel, Field

from surveyscout_common.records import PaperCard, PaperRecord

log = logging.getLogger(__name__)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
NOT_STATED = "Not stated in the abstract."
_CUES = {
    "method": ("we propose", "we introduce", "we present", "we develop", "approach", "framework"),
    "setting": ("dataset", "benchmark", "task", "domain", "corpus", "evaluate", "experiments"),
    "key_result": ("outperform", "improv", "achiev", "state-of-the-art", "%", "results show"),
    "limitation": ("however", "limitation", "fail", "remain", "challenge", "costly"),
}


class CardWriter(Protocol):
    """Anything that writes a card for a paper."""

    name: str

    def card(self, record: PaperRecord) -> PaperCard:
        """Write one card from the paper's title and abstract."""
        ...


class HeuristicCardWriter:
    """Pick, for each field, the first sentence of the abstract that contains a cue word."""

    name = "heuristic"

    def card(self, record: PaperRecord) -> PaperCard:
        """Write one card by sentence selection, with no model."""
        sentences = [s.strip() for s in _SENTENCE_END.split(record.abstract) if s.strip()]
        used: set[str] = set()

        def pick(field: str) -> str:
            """The first sentence with a cue for this field, preferring one not used yet."""
            cues = _CUES[field]
            matches = [s for s in sentences if any(c in s.lower() for c in cues)]
            choice = next((s for s in matches if s not in used), matches[0] if matches else None)
            if choice is None:
                return NOT_STATED
            used.add(choice)
            return choice

        method = pick("method")
        setting = pick("setting")
        key_result = pick("key_result")
        limitation = pick("limitation")
        return PaperCard(
            arxiv_id=record.arxiv_id,
            contribution=sentences[0] if sentences else record.title,
            method=method,
            setting=setting,
            key_result=key_result,
            limitation=limitation,
            generated_by=self.name,
        )


class CardDraft(BaseModel):
    """What the model is asked to fill: one sentence per field, from the abstract only."""

    contribution: str = Field(description="What the paper contributes")
    method: str = Field(description="How it does it")
    setting: str = Field(description="Data, task or domain it is evaluated on")
    key_result: str = Field(description="The main reported result")
    limitation: str = Field(description="A limitation the abstract states or implies")


CARD_INSTRUCTIONS = (
    "You summarize research papers into a fixed schema from the title and abstract only. "
    "Write one short sentence per field. Use only what the abstract says, and write "
    f"'{NOT_STATED}' for a field it does not support. Never add outside knowledge."
)


class OpenAICardWriter:
    """Ask an OpenAI model for a structured card (Responses API with a Pydantic schema)."""

    def __init__(self, model: str, client: object | None = None) -> None:
        """Use an injected client in tests, or one built from OPENAI_API_KEY."""
        if client is None:
            from openai import OpenAI

            client = OpenAI()
        self._client = client
        self.name = model

    def card(self, record: PaperRecord) -> PaperCard:
        """Write one card with the model."""
        response = self._client.responses.parse(  # type: ignore[attr-defined]
            model=self.name,
            instructions=CARD_INSTRUCTIONS,
            input=f"Title: {record.title}\n\nAbstract: {record.abstract}",
            text_format=CardDraft,
        )
        draft: CardDraft = response.output_parsed
        return PaperCard(arxiv_id=record.arxiv_id, **draft.model_dump(), generated_by=self.name)


def make_writer(provider: str, model: str) -> CardWriter | None:
    """The writer for a provider name: heuristic, openai, or none."""
    if provider == "none":
        return None
    if provider == "heuristic":
        return HeuristicCardWriter()
    if provider == "openai":
        return OpenAICardWriter(model)
    raise ValueError(f"Unknown card provider {provider!r}; use heuristic, openai or none")


def write_missing_cards(
    records: list[PaperRecord],
    existing: dict[str, PaperCard],
    writer: CardWriter,
    limit: int | None = None,  # at most this many new cards, to bound the cost of a model
) -> dict[str, PaperCard]:  # existing cards plus the new ones
    """Card every paper without one; a model writer also replaces heuristic cards."""
    replace_heuristic = writer.name != HeuristicCardWriter.name
    todo = [
        r
        for r in records
        if r.arxiv_id not in existing
        or (replace_heuristic and existing[r.arxiv_id].generated_by == HeuristicCardWriter.name)
    ][:limit]
    cards = dict(existing)
    for done, record in enumerate(todo, start=1):
        try:
            cards[record.arxiv_id] = writer.card(record)
        except Exception:  # one failed card must not lose the others
            log.exception("Card failed for %s", record.arxiv_id)
        if done % 50 == 0:
            log.info("Cards: %d of %d", done, len(todo))
    log.info("Cards written by %s: %d new, %d total", writer.name, len(todo), len(cards))
    return cards
