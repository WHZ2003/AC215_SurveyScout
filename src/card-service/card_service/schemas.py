"""Request and response contracts of the card API."""

from pydantic import BaseModel, Field

from surveyscout_common.cards import CardDraft


class CardRequest(BaseModel):
    """One paper to summarize: the same two texts the model was tuned on."""

    title: str = Field(min_length=1, max_length=1000)
    abstract: str = Field(min_length=1, max_length=12000)
    arxiv_id: str | None = Field(default=None, max_length=64, description="Echoed in the answer")


class CardResponse(BaseModel):
    """The card, the model that wrote it and what the call consumed."""

    arxiv_id: str | None
    card: CardDraft
    model_version: str
    input_tokens: int
    output_tokens: int
