"""The card-writing task: the prompt and output schema every card model shares.

The data-processor asks a model for a card with these instructions, and model-training
fine-tunes a model on examples built from the same instructions and the same input text. Keeping
both in one place means the tuned model sees at serving time exactly what it saw in training.
"""

from pydantic import BaseModel, Field

from surveyscout_common.records import PaperRecord

NOT_STATED = "Not stated in the abstract."

CARD_INSTRUCTIONS = (
    "You summarize research papers into a fixed schema from the title and abstract only. "
    "Write one short sentence per field. Use only what the abstract says, and write "
    f"'{NOT_STATED}' for a field it does not support. Never add outside knowledge."
)


class CardDraft(BaseModel):
    """What the model is asked to fill: one sentence per field, from the abstract only."""

    contribution: str = Field(description="What the paper contributes")
    method: str = Field(description="How it does it")
    setting: str = Field(description="Data, task or domain it is evaluated on")
    key_result: str = Field(description="The main reported result")
    limitation: str = Field(description="A limitation the abstract states or implies")


CARD_FIELDS = tuple(CardDraft.model_fields)


def card_input(record: PaperRecord) -> str:
    """The text a card model reads for one paper: the title, then the abstract."""
    return f"Title: {record.title}\n\nAbstract: {record.abstract}"
