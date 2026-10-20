import asyncio
import json
from types import SimpleNamespace

import pytest

from api.harness.carder import CardDraft
from api.harness.contracts import RunConfig, RunState, Verdict
from api.harness.llm import DeepSeekLLM, example, json_instructions
from api.harness.loop import Harness
from api.harness.planner import PlanDraft, ReplanDraft
from api.harness.relevance import Adjudication, LLMDecider, RelevanceJudgement
from api.harness.synthesizer import SectionDraft
from api.runs import make_decider, make_llm
from api.settings import Settings
from tests.fakes import FakeLibrary, FakeLLM

SCHEMAS = {
    s.__name__: s
    for s in (PlanDraft, ReplanDraft, CardDraft, SectionDraft, Adjudication, RelevanceJudgement)
}


class Completions:
    """chat.completions of a fake DeepSeek: scripted answers, or a function of the request."""

    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    async def create(self, **request):
        self.requests.append(request)
        if callable(self.answers):
            content = await self.answers(request)
        else:
            content = self.answers.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def deepseek(answers):
    completions = Completions(answers)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return DeepSeekLLM("deepseek-chat", client=client), completions


def ask(llm, schema=RelevanceJudgement):
    return asyncio.run(llm.parse("Judge the paper.", "Paper (2024): T", schema))


def test_a_valid_answer_is_parsed_and_the_request_uses_json_mode():
    llm, completions = deepseek(['{"probability": 0.8, "reason": "close"}'])
    assert ask(llm) == RelevanceJudgement(probability=0.8, reason="close")
    request = completions.requests[0]
    assert request["model"] == "deepseek-chat"
    assert request["response_format"] == {"type": "json_object"}
    assert request["max_tokens"] == 4096
    system, user = request["messages"]
    assert system["role"] == "system"
    assert system["content"].startswith("Judge the paper.")
    assert "JSON" in system["content"]  # DeepSeek's JSON mode needs the word in the prompt
    assert "probability" in system["content"]
    assert user == {"role": "user", "content": "Paper (2024): T"}


def test_an_empty_or_invalid_answer_is_asked_for_again():
    fenced = '```json\n{"probability": 0.4, "reason": "r"}\n```'
    llm, completions = deepseek(["", fenced])
    assert ask(llm).probability == 0.4
    retry = completions.requests[1]["messages"]
    assert [m["role"] for m in retry] == ["system", "user", "assistant", "user"]
    assert "empty answer" in retry[-1]["content"]
    llm, completions = deepseek(
        ['{"probability": 7, "reason": "r"}', '{"probability": 0.7, "reason": "r"}']
    )
    assert ask(llm).probability == 0.7
    assert "probability" in completions.requests[1]["messages"][-1]["content"]


def test_a_step_fails_after_its_tries():
    llm, completions = deepseek(["not json", ""])
    with pytest.raises(ValueError, match="RelevanceJudgement in 2 tries"):
        ask(llm)
    assert len(completions.requests) == 2


def test_the_example_shows_the_shape_of_nested_schemas():
    shape = PlanDraft.model_json_schema()
    sample = example(shape, shape["$defs"])
    assert set(sample["subtopics"][0]) == {"name", "description", "queries"}
    assert isinstance(sample["subtopics"][0]["queries"][0], str)
    verdict = Verdict.model_json_schema()
    assert example(verdict, {})["route"] == "accept"
    system = json_instructions("Plan it.", PlanDraft)
    schema_text = system.split("JSON schema:\n", 1)[1].split("\n\nFor example", 1)[0]
    assert json.loads(schema_text)["title"] == "PlanDraft"
    assert json.loads(system.rsplit("\n", 1)[1])["subtopics"]


async def like_fake_llm(request):
    """Answer each step as FakeLLM would, found from the schema in the system message."""
    system = request["messages"][0]["content"]
    shape = json.loads(system.split("JSON schema:\n", 1)[1].split("\n\nFor example", 1)[0])
    answer = await FakeLLM().parse("", request["messages"][1]["content"], SCHEMAS[shape["title"]])
    return answer.model_dump_json()


def test_a_whole_review_runs_on_deepseek():
    llm, completions = deepseek(like_fake_llm)
    state = RunState(
        run_id="d", config=RunConfig(question="How is long-context retrieval evaluated?")
    )
    state = asyncio.run(Harness(state, FakeLibrary(), llm, LLMDecider(llm)).run())
    assert state.status == "done", state.error
    assert state.report.written_by == "model"
    assert "9999.99999" in state.report.removed_citations  # the verifier still drops it
    assert {c.decided_by for c in state.cards} == {"llm:deepseek-chat"}
    assert state.budget.llm_calls == len(completions.requests)
    assert all(r["response_format"] == {"type": "json_object"} for r in completions.requests)


def test_settings_choose_deepseek_when_only_its_key_is_set(monkeypatch):
    for name in ("OPENAI_API_KEY", "TYPESAFE_API_KEY", "LLM_PROVIDER", "RELEVANCE_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-reasoner")
    settings = Settings.from_env()
    assert (settings.llm_provider, settings.relevance_provider) == ("deepseek", "llm")
    llm = make_llm(settings)
    assert isinstance(llm, DeepSeekLLM)
    assert llm.name == "deepseek-reasoner"
    assert make_decider(settings, llm).name == "llm:deepseek-reasoner"
    monkeypatch.setenv("TYPESAFE_API_KEY", "jev-key")
    assert Settings.from_env().relevance_provider == "jev"  # Jev judges, DeepSeek writes
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    assert Settings.from_env().llm_provider == "openai"  # auto keeps preferring OpenAI
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    assert Settings.from_env().llm_provider == "deepseek"


def test_deepseek_without_a_key_says_what_is_missing(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
        DeepSeekLLM()
