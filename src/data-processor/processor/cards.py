"""Paper cards: the first agent system maintains the library by summarizing each paper once.

Following the TF's advice, every paper gets a fixed-schema card when it enters the library, so
the review workflow later reads short cards instead of raw abstracts (context engineering, L07).
Four writers exist: two LLM writers (OpenAI structured output, and DeepSeek JSON mode, the
review's default provider), the card API (the Gemini model tuned in model-training, served by
card-service), and a heuristic writer that picks sentences by cue words; the heuristic needs
no key and makes the pipeline run offline.
"""

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from surveyscout_common.cards import CARD_INSTRUCTIONS, NOT_STATED, CardDraft, card_input
from surveyscout_common.records import PaperCard, PaperRecord

log = logging.getLogger(__name__)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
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
            input=card_input(record),
            text_format=CardDraft,
        )
        draft: CardDraft = response.output_parsed
        return PaperCard(arxiv_id=record.arxiv_id, **draft.model_dump(), generated_by=self.name)


OPENROUTER = "https://openrouter.ai/api/v1"
# The same endpoints the api-service accepts: nothing else ever receives the DeepSeek key
DEEPSEEK_ENDPOINTS = {"https://api.deepseek.com", "https://api.deepseek.com/v1", OPENROUTER}


class DeepSeekCardWriter:
    """Ask DeepSeek for a card: Chat Completions in JSON mode, validated by CardDraft.

    DeepSeek has no structured-output API, so the schema goes in the instructions and Pydantic
    checks the answer, as the api-service's DeepSeekLLM does. Reads DEEPSEEK_API_KEY and
    DEEPSEEK_BASE_URL; the OpenAI SDK retries rate limits and server errors.
    """

    def __init__(self, model: str, client: object | None = None) -> None:
        """Use an injected client in tests, or one for the configured DeepSeek endpoint."""
        self.base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        if self.base_url not in DEEPSEEK_ENDPOINTS:
            raise ValueError("DeepSeek base URL must be the official endpoint or OpenRouter")
        if client is None:
            key = os.environ.get("DEEPSEEK_API_KEY", "")
            if not key:
                raise ValueError("DEEPSEEK_API_KEY is required for CARD_PROVIDER=deepseek")
            from openai import OpenAI

            client = OpenAI(api_key=key, base_url=self.base_url, max_retries=3, timeout=90)
        self._client = client
        self.name = model
        schema = json.dumps(CardDraft.model_json_schema(), sort_keys=True)
        self._instructions = (
            f"{CARD_INSTRUCTIONS}\nReturn only a JSON object matching this JSON schema: {schema}"
        )

    def card(self, record: PaperRecord) -> PaperCard:
        """Write one card with the model; an answer that breaks the schema raises."""
        switch = (
            {"reasoning": {"enabled": False}}  # OpenRouter's switch for reasoning models
            if self.base_url == OPENROUTER
            else {"thinking": {"type": "disabled"}}
        )
        response = self._client.chat.completions.create(  # type: ignore[attr-defined]
            model=self.name,
            messages=[
                {"role": "system", "content": self._instructions},
                {"role": "user", "content": card_input(record)},
            ],
            response_format={"type": "json_object"},
            max_tokens=1024,
            extra_body=switch,
        )
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ValueError("DeepSeek card cut off at max_tokens")
        draft = CardDraft.model_validate_json(choice.message.content or "")
        return PaperCard(arxiv_id=record.arxiv_id, **draft.model_dump(), generated_by=self.name)


def post_json(url: str, body: dict, headers: dict[str, str], timeout: float) -> dict:
    """POST a JSON body and return the JSON answer; an error status raises HTTPError."""
    request = urllib.request.Request(  # noqa: S310 - the caller accepts http(s) URLs only
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.load(response)


class CardServiceWriter:
    """Ask the card API for a card: the Gemini model tuned in model-training (MS3).

    The API (src/card-service) builds the model request itself, with the prompt and the schema
    the model was tuned on, and returns only complete cards, so this writer sends the title and
    the abstract and nothing else. Reads CARD_SERVICE_URL, and CARD_SERVICE_ID_TOKEN when the
    service is private (a Google identity token, sent as a bearer token).
    """

    name = "card-service"
    RETRIED = (502, 503, 504)  # the model failed or the instance was starting: worth another try

    def __init__(
        self,
        url: str | None = None,  # the service's base URL; CARD_SERVICE_URL when omitted
        token: str | None = None,  # an identity token; CARD_SERVICE_ID_TOKEN when omitted
        post: Callable[[str, dict, dict[str, str], float], dict] = post_json,  # faked in tests
        attempts: int = 3,
        timeout: float = 60,
        wait: Callable[[float], None] = time.sleep,
    ) -> None:
        """Keep the endpoint; a missing or non-HTTP URL stops the pipeline before any call."""
        url = (url if url is not None else os.environ.get("CARD_SERVICE_URL", "")).rstrip("/")
        if not url:
            raise ValueError("CARD_SERVICE_URL is required for CARD_PROVIDER=service")
        if not url.startswith(("https://", "http://")):
            raise ValueError("CARD_SERVICE_URL must start with https:// or http://")
        token = token if token is not None else os.environ.get("CARD_SERVICE_ID_TOKEN", "")
        self._url = f"{url}/card"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._post = post
        self._attempts = attempts
        self._timeout = timeout
        self._wait = wait

    def card(self, record: PaperRecord) -> PaperCard:
        """Write one card with the tuned model; the card names the model version that wrote it."""
        body = {"arxiv_id": record.arxiv_id, "title": record.title, "abstract": record.abstract}
        for attempt in range(1, self._attempts + 1):
            try:
                answer = self._post(self._url, body, self._headers, self._timeout)
                break
            except urllib.error.HTTPError as error:
                if error.code not in self.RETRIED or attempt == self._attempts:
                    raise
            except urllib.error.URLError:  # no connection, or a timeout
                if attempt == self._attempts:
                    raise
            self._wait(2.0 * attempt)
        draft = CardDraft.model_validate(answer["card"])
        return PaperCard(
            arxiv_id=record.arxiv_id, **draft.model_dump(), generated_by=answer["model_version"]
        )


PROVIDERS = "heuristic, openai, deepseek, service or none"


def make_writer(
    provider: str, model: str, deepseek_model: str = "deepseek-flash"
) -> CardWriter | None:
    """The writer for a provider name: heuristic, openai, deepseek, service, or none."""
    if provider == "none":
        return None
    if provider == "heuristic":
        return HeuristicCardWriter()
    if provider == "openai":
        return OpenAICardWriter(model)
    if provider == "deepseek":
        return DeepSeekCardWriter(deepseek_model)
    if provider == "service":
        return CardServiceWriter()
    raise ValueError(f"Unknown card provider {provider!r}; use {PROVIDERS}")


def write_missing_cards(
    records: list[PaperRecord],
    existing: dict[str, PaperCard],
    writer: CardWriter,
    limit: int | None = None,  # at most this many new cards, to bound the cost of a model
    workers: int = 1,  # cards written at once; a model writer waits on the network
) -> dict[str, PaperCard]:  # existing cards plus the new ones
    """Card every paper without one; a model writer also replaces heuristic cards."""
    replace_heuristic = writer.name != HeuristicCardWriter.name
    todo = [
        r
        for r in records
        if r.arxiv_id not in existing
        or (replace_heuristic and existing[r.arxiv_id].generated_by == HeuristicCardWriter.name)
    ][:limit]

    def attempt(record: PaperRecord) -> PaperCard | None:
        """One card, or None when it failed: one failed card must not lose the others."""
        try:
            return writer.card(record)
        except Exception:
            log.exception("Card failed for %s", record.arxiv_id)
            return None

    cards = dict(existing)
    written = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        results = zip(todo, pool.map(attempt, todo), strict=True)
        for done, (record, card) in enumerate(results, start=1):
            if card is not None:
                cards[record.arxiv_id] = card
                written += 1
            if done % 50 == 0:
                log.info("Cards: %d of %d", done, len(todo))
    failed = len(todo) - written
    log.info(
        "Cards written by %s: %d new, %d failed, %d total", writer.name, written, failed, len(cards)
    )
    return cards
