"""Section formatting and citation-ID validation, not semantic fact verification.

The durable workflow supplies cards and their evidence through ContextBuilder. An unknown
citation ID triggers one rewrite; remaining unknown IDs are removed and recorded.
"""

import re

from pydantic import BaseModel, Field

from api.harness.context import synthesizer_view
from api.harness.contracts import Card, Report, RunState, Section
from api.harness.planner import Ask

CITATION = re.compile(r"\[([A-Za-z\-.]*/?\d{4}\.?\d{3,5}(?:v\d+)?)\]")


class SectionDraft(BaseModel):
    """What the model writes for one subtopic."""

    text: str = Field(description="One paragraph or a few bullets, citing papers as [arxiv_id]")


SECTION_INSTRUCTIONS = (
    "Write one section using the supplied cards and corresponding source evidence. Cards are "
    "unverified derived summaries; distinguish them from original text. Do not claim full-text "
    "verification when only abstracts are supplied. Support every claim with the "
    "card's id in square brackets, e.g. [2401.01234]. Never cite anything that is not a card. "
    "Point out where papers disagree, if the cards show it."
)


def offline_section(cards: list[Card]) -> str:
    """Without a model: one bullet per paper with its contribution."""
    return "\n".join(
        f"- [{c.arxiv_id}] {c.title} ({c.year or 'n.d.'}): {c.contribution}" for c in cards
    )


def verify(text: str, allowed: set[str]) -> tuple[str, list[str], list[str]]:
    """Remove citations of papers that are not cards; return text, kept ids, removed ids."""
    found = CITATION.findall(text)
    kept = list(dict.fromkeys(c for c in found if c in allowed))
    removed = list(dict.fromkeys(c for c in found if c not in allowed))
    for arxiv_id in removed:
        text = text.replace(f"[{arxiv_id}]", "")
    return text, kept, removed


async def write_report(state: RunState, ask: Ask | None, partial: bool = False) -> Report:
    """Write and verify every section; a model's section gets one rewrite if it cites too much."""
    question = state.config.question
    sections: list[Section] = []
    removed_all: list[str] = []
    for sub in state.subtopics:
        cards = [c for c in state.cards if c.belongs_to(sub.id)]
        if not cards:
            continue
        allowed = {c.arxiv_id for c in cards}
        if ask is None:
            text = offline_section(cards)
        else:
            view = synthesizer_view(question, sub, cards)
            text = (await ask(SECTION_INSTRUCTIONS, view, SectionDraft)).text  # type: ignore[attr-defined]
            if verify(text, allowed)[2]:
                retry = view + f"\n\nCite only these ids: {', '.join(sorted(allowed))}."
                text = (await ask(SECTION_INSTRUCTIONS, retry, SectionDraft)).text  # type: ignore[attr-defined]
        text, kept, removed = verify(text, allowed)
        removed_all += removed
        sections.append(Section(subtopic_id=sub.id, heading=sub.name, text=text, citations=kept))
    return Report(
        question=question,
        sections=sections,
        coverage={s.id: s.accepted for s in state.subtopics},
        removed_citations=removed_all,
        partial=partial,
        written_by="offline" if ask is None else "model",
    )
