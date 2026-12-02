import http.server
import json
import threading
from types import SimpleNamespace

import pytest

from processor import cards
from tests.conftest import PAPERS


def test_heuristic_card_picks_sentences_by_cue():
    card = cards.HeuristicCardWriter().card(PAPERS[0])
    assert card.contribution.startswith("We introduce a benchmark")
    assert card.method.startswith("We introduce")
    assert card.setting.startswith("We evaluate twelve models")
    assert card.key_result.startswith("Results show")
    assert card.limitation.startswith("However")
    assert card.generated_by == "heuristic"


def test_heuristic_card_says_when_the_abstract_is_silent():
    card = cards.HeuristicCardWriter().card(PAPERS[2])
    assert card.limitation == cards.NOT_STATED


class FakeResponses:
    def __init__(self):
        self.calls = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        draft = cards.CardDraft(
            contribution="c", method="m", setting="s", key_result="k", limitation="l"
        )
        return SimpleNamespace(output_parsed=draft)


def test_openai_writer_uses_structured_output():
    responses = FakeResponses()
    writer = cards.OpenAICardWriter("gpt-test", client=SimpleNamespace(responses=responses))
    card = writer.card(PAPERS[1])
    assert (card.contribution, card.generated_by) == ("c", "gpt-test")
    call = responses.calls[0]
    assert call["text_format"] is cards.CardDraft
    assert "Graph Retrieval for Agents" in call["input"]


def test_model_writer_replaces_heuristic_cards_but_keeps_model_cards():
    heuristic = cards.HeuristicCardWriter()
    existing = {p.arxiv_id: heuristic.card(p) for p in PAPERS[:2]}
    existing["2401.00002"] = existing["2401.00002"].model_copy(update={"generated_by": "gpt-old"})
    writer = cards.OpenAICardWriter("gpt-test", client=SimpleNamespace(responses=FakeResponses()))
    result = cards.write_missing_cards(PAPERS, existing, writer, limit=None)
    assert {k: v.generated_by for k, v in result.items()} == {
        "2401.00001": "gpt-test",
        "2401.00002": "gpt-old",
        "2401.00003": "gpt-test",
    }


def test_limit_and_failures_do_not_lose_cards():
    class Flaky:
        name = "flaky"

        def card(self, record):
            raise RuntimeError("model down")

    assert cards.write_missing_cards(PAPERS, {}, Flaky(), limit=1) == {}


def test_make_writer():
    assert cards.make_writer("none", "m") is None
    assert isinstance(cards.make_writer("heuristic", "m"), cards.HeuristicCardWriter)
    with pytest.raises(ValueError, match="Unknown card provider"):
        cards.make_writer("claude", "m")


SERVICE_ANSWER = {
    "arxiv_id": "2401.00002",
    "card": {
        "contribution": "c",
        "method": "m",
        "setting": "s",
        "key_result": "k",
        "limitation": cards.NOT_STATED,
    },
    "model_version": "gemini-3.5-flash-lite-cards-e3-r8",
    "input_tokens": 382,
    "output_tokens": 142,
}


class FakeCardService:
    """Stands in for the card API: records each request, then answers or raises in order."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [SERVICE_ANSWER]
        self.calls = []

    def __call__(self, url, body, headers, timeout):
        self.calls.append({"url": url, "body": body, "headers": headers})
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def status(code):
    return cards.urllib.error.HTTPError("http://cards/card", code, "error", None, None)


def service_writer(post, **options):
    return cards.CardServiceWriter("http://cards/", post=post, wait=lambda _: None, **options)


def test_service_writer_sends_title_and_abstract_and_names_the_model_version():
    post = FakeCardService()
    card = service_writer(post).card(PAPERS[1])
    assert post.calls == [
        {
            "url": "http://cards/card",
            "body": {
                "arxiv_id": PAPERS[1].arxiv_id,
                "title": PAPERS[1].title,
                "abstract": PAPERS[1].abstract,
            },
            "headers": {},
        }
    ]
    assert (card.arxiv_id, card.contribution) == (PAPERS[1].arxiv_id, "c")
    assert card.limitation == cards.NOT_STATED
    assert card.generated_by == "gemini-3.5-flash-lite-cards-e3-r8"


def test_service_writer_sends_an_identity_token_to_a_private_service():
    post = FakeCardService()
    service_writer(post, token="id-token").card(PAPERS[0])
    assert post.calls[0]["headers"] == {"Authorization": "Bearer id-token"}


def test_service_writer_tries_again_when_the_model_or_the_network_fails():
    post = FakeCardService(status(502), cards.urllib.error.URLError("timed out"), SERVICE_ANSWER)
    assert service_writer(post).card(PAPERS[0]).contribution == "c"
    assert len(post.calls) == 3


def test_service_writer_gives_up_after_its_attempts_and_never_repeats_a_bad_request():
    always_failing = FakeCardService(status(502))
    with pytest.raises(cards.urllib.error.HTTPError):
        service_writer(always_failing, attempts=2).card(PAPERS[0])
    assert len(always_failing.calls) == 2

    unreachable = FakeCardService(cards.urllib.error.URLError("refused"))
    with pytest.raises(cards.urllib.error.URLError):
        service_writer(unreachable, attempts=2).card(PAPERS[0])

    rejected = FakeCardService(status(422))  # an input the API refuses stays refused
    with pytest.raises(cards.urllib.error.HTTPError):
        service_writer(rejected).card(PAPERS[0])
    assert len(rejected.calls) == 1


def test_service_writer_rejects_an_answer_that_is_not_a_card():
    post = FakeCardService({"card": {"contribution": "c"}, "model_version": "v"})
    with pytest.raises(ValueError, match="method"):
        service_writer(post).card(PAPERS[0])


def test_service_cards_replace_heuristic_cards():
    existing = {PAPERS[0].arxiv_id: cards.HeuristicCardWriter().card(PAPERS[0])}
    result = cards.write_missing_cards(PAPERS[:1], existing, service_writer(FakeCardService()))
    assert result[PAPERS[0].arxiv_id].generated_by == "gemini-3.5-flash-lite-cards-e3-r8"


def test_service_writer_needs_an_http_url(monkeypatch):
    monkeypatch.delenv("CARD_SERVICE_URL", raising=False)
    with pytest.raises(ValueError, match="CARD_SERVICE_URL is required"):
        cards.make_writer("service", "m")
    with pytest.raises(ValueError, match="https:// or http://"):
        cards.CardServiceWriter("file:///etc/passwd")
    monkeypatch.setenv("CARD_SERVICE_URL", "https://cards.example/")
    monkeypatch.setenv("CARD_SERVICE_ID_TOKEN", "from-env")
    writer = cards.make_writer("service", "m")
    assert isinstance(writer, cards.CardServiceWriter)
    post = FakeCardService()
    writer._post = post
    writer.card(PAPERS[0])
    assert post.calls[0]["url"] == "https://cards.example/card"
    assert post.calls[0]["headers"] == {"Authorization": "Bearer from-env"}


def test_post_json_sends_json_and_reads_the_answer():
    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            received["body"] = json.loads(self.rfile.read(length))
            received["type"] = self.headers["Content-Type"]
            received["auth"] = self.headers["Authorization"]
            payload = json.dumps(SERVICE_ANSWER).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/card"
        answer = cards.post_json(url, {"title": "t"}, {"Authorization": "Bearer x"}, 5)
    finally:
        server.server_close()
    assert answer == SERVICE_ANSWER
    assert received == {"body": {"title": "t"}, "type": "application/json", "auth": "Bearer x"}
