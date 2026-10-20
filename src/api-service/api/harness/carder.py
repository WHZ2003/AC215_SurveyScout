"""Cards: what the review keeps about an accepted paper.

The library already holds a card for most papers, written once by the first agent system (the
data-processor). The review reuses it; only a paper without a library card costs a model call.
"""

import re

from pydantic import BaseModel, Field

from api.harness.context import carder_view
from api.harness.contracts import Card, Paper, Subtopic, Verdict
from api.harness.planner import Ask

NOT_STATED = "Not stated in the abstract."
_FIELD = re.compile(
    r"^- (contribution|method|key_result|limitation|generated_by): (.*)$", re.MULTILINE
)


class CardDraft(BaseModel):
    """What the model fills when the library has no card."""

    contribution: str = Field(description="What the paper contributes, one sentence")
    method: str = Field(description="How, one sentence")
    key_result: str = Field(description="Main result, one sentence")
    limitation: str = Field(description="A limitation, or 'Not stated in the abstract.'")


CARD_INSTRUCTIONS = (
    "Summarize one paper for a literature review, from its library entry only. One sentence per "
    f"field; write '{NOT_STATED}' when the entry does not support a field."
)


def library_card(entry: str) -> dict[str, str] | None:
    """The card fields of a library entry, or None when the paper has no card yet."""
    card_part = entry.split("## Card", 1)[-1].split("## Citations", 1)[0]
    fields = dict(_FIELD.findall(card_part))
    return fields if "contribution" in fields else None


def _first_sentence(text: str) -> str:
    """The first sentence of a snippet."""
    return re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0] if text.strip() else NOT_STATED


async def make_card(
    question: str,
    subtopic: Subtopic,
    paper: Paper,
    verdict: Verdict,
    entry: str,  # the paper's library entry, from the read_paper tool
    ask: Ask | None,
) -> Card:
    """Reuse the library card; otherwise ask the model; otherwise use the snippet."""
    fields = library_card(entry)
    if fields:
        source = f"library:{fields.get('generated_by', 'unknown')}"
    elif ask is not None:
        draft = await ask(CARD_INSTRUCTIONS, carder_view(question, subtopic, entry), CardDraft)
        fields = draft.model_dump()
        source = "model"
    else:
        fields = {"contribution": _first_sentence(paper.snippet)}
        source = "snippet"
    return Card(
        arxiv_id=paper.arxiv_id,
        title=paper.title,
        year=paper.year,
        subtopic_id=subtopic.id,
        relevance=verdict.probability,
        decided_by=verdict.decided_by,
        found_by=paper.found_by,
        retrieval_signals=paper.retrieval_signals,
        matched_concepts=paper.matched_concepts,
        related_to=paper.related_to,
        contribution=fields.get("contribution", NOT_STATED),
        method=fields.get("method", NOT_STATED),
        key_result=fields.get("key_result", NOT_STATED),
        limitation=fields.get("limitation", NOT_STATED),
        card_source=source,
    )
