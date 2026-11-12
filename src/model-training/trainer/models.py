"""Gemini card models on Vertex AI: the teacher, the base student and the tuned student.

All three are called the same way: the card instructions as the system instruction, the paper's
title and abstract as the input, and a JSON answer constrained to the card schema. Only the model
name differs (a tuned model is addressed by its endpoint), so the evaluation compares the models
and nothing else. The temperature is not set: Gemini 3 and later models ignore custom values.
"""

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from pydantic import ValidationError

from surveyscout_common.cards import CARD_INSTRUCTIONS, CardDraft, card_input
from surveyscout_common.records import PaperRecord
from trainer.dataset import is_complete

log = logging.getLogger(__name__)


def make_client(project: str, location: str) -> object:
    """A google-genai client for Vertex AI, authenticated by Application Default Credentials."""
    from google import genai
    from google.genai import types

    return genai.Client(
        vertexai=True,
        project=project,
        location=location,
        http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=5)),
    )


def parse_card(text: str | None) -> CardDraft | None:
    """Read a model answer as a card; None unless it is JSON with the five fields, all filled."""
    if not text:
        return None
    try:
        card = CardDraft.model_validate_json(text.strip())
    except ValidationError:
        return None
    return card if is_complete(card) else None


class GeminiCardModel:
    """Ask one Gemini model for a card."""

    def __init__(
        self,
        model: str,  # a model name, or the endpoint resource name of a tuned model
        client: object,
        thinking_level: str | None = None,  # MINIMAL, LOW, MEDIUM or HIGH; None is the default
    ) -> None:
        """Keep the client and the request settings; count the tokens the model is billed for."""
        self.model = model
        self.input_tokens = 0
        self.output_tokens = 0  # the answer and the thinking
        self._client = client
        self._thinking_level = thinking_level
        self._lock = threading.Lock()

    def write(self, record: PaperRecord) -> CardDraft | None:
        """Write one card, or None when the answer does not parse."""
        from google.genai import types

        thinking = (
            None
            if self._thinking_level is None
            else types.ThinkingConfig(thinking_level=self._thinking_level)
        )
        response = self._client.models.generate_content(  # type: ignore[attr-defined]
            model=self.model,
            contents=card_input(record),
            config=types.GenerateContentConfig(
                system_instruction=CARD_INSTRUCTIONS,
                response_mime_type="application/json",
                response_schema=CardDraft,
                thinking_config=thinking,
            ),
        )
        usage = getattr(response, "usage_metadata", None)
        with self._lock:  # write() runs in several threads
            self.input_tokens += getattr(usage, "prompt_token_count", 0) or 0
            self.output_tokens += (getattr(usage, "candidates_token_count", 0) or 0) + (
                getattr(usage, "thoughts_token_count", 0) or 0
            )
        return parse_card(response.text)


def write_many(
    write: Callable[[PaperRecord], CardDraft | None],
    records: list[PaperRecord],
    on_card: Callable[[PaperRecord, CardDraft | None], None],  # called in the calling thread
    workers: int = 8,
) -> int:  # how many papers got a valid card
    """Write cards for many papers in parallel; a failed paper is logged and skipped."""

    def attempt(record: PaperRecord) -> CardDraft | None:
        """One paper; an API error must not lose the other papers."""
        try:
            return write(record)
        except Exception:
            log.exception("Card failed for %s", record.arxiv_id)
            return None

    written = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, (record, card) in enumerate(
            zip(records, pool.map(attempt, records), strict=True), start=1
        ):
            on_card(record, card)
            written += card is not None
            if done % 50 == 0:
                log.info("Cards: %d of %d", done, len(records))
    return written
