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
