"""The call to the card model on Vertex AI.

The request is the one model-training tuned and evaluated the model with (`trainer.models`): the
shared card instructions as the system instruction, "Title: ... Abstract: ..." as the input, a
JSON answer constrained to the card schema, and minimal thinking. Serving therefore sees what
training saw. The model is named by `CARD_MODEL`: the endpoint of a tuned model, or a model name.
"""

from dataclasses import dataclass

from pydantic import ValidationError

from surveyscout_common.cards import (
    CARD_INSTRUCTIONS,
    CardDraft,
    card_text,
    is_complete,
)
from surveyscout_common.records import clean_text

THINKING = "MINIMAL"  # as in the evaluation: a tuned model learned to answer directly


@dataclass(frozen=True)
class Written:
    """One answer of the model: the card (None when it is not a complete card) and the tokens."""

    card: CardDraft | None
    input_tokens: int
    output_tokens: int  # the answer and the thinking


def make_client(project: str, location: str) -> object:
    """A google-genai client for Vertex AI, authenticated by Application Default Credentials.

    On Cloud Run these are the credentials of the service account the service runs as: no key.
    """
    from google import genai
    from google.genai import types

    return genai.Client(
        vertexai=True,
        project=project,
        location=location,
        http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=3)),
    )


class CardWriter:
    """Ask one Gemini model for a card."""

    def __init__(self, model: str, client: object) -> None:
        """Keep the model name and the client."""
        self.model = model
        self._client = client

    def write(self, title: str, abstract: str) -> Written:
        """Write one card from a title and an abstract."""
        from google.genai import types

        response = self._client.models.generate_content(  # type: ignore[attr-defined]
            model=self.model,
            contents=card_text(clean_text(title), clean_text(abstract)),
            config=types.GenerateContentConfig(
                system_instruction=CARD_INSTRUCTIONS,
                response_mime_type="application/json",
                response_schema=CardDraft,
                thinking_config=types.ThinkingConfig(thinking_level=THINKING),
            ),
        )
        usage = getattr(response, "usage_metadata", None)
        return Written(
            card=_parse(response.text),
            input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
            output_tokens=(getattr(usage, "candidates_token_count", 0) or 0)
            + (getattr(usage, "thoughts_token_count", 0) or 0),
        )


def _parse(text: str | None) -> CardDraft | None:
    """Read a model answer as a card; None unless it is JSON with the five fields, all filled."""
    if not text:
        return None
    try:
        card = CardDraft.model_validate_json(text.strip())
    except ValidationError:
        return None
    return card if is_complete(card) else None
