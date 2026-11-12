"""Follow-up policy boundaries and language-sensitive evidence verification."""

import asyncio

import pytest

from api.harness import scope
from api.memory import canonical
from tests.test_scope_policy import Model, setup


class V2Model(Model):
    async def parse(self, instructions, prompt, schema):
        base = (
            scope.ScopedBatchAdjudication
            if "Adjudication" in schema.__name__
            else scope.ScopedBatchScreen
        )
        result = await super().parse(instructions, prompt, base)
        value = result.model_dump()
        for paper in value["papers"]:
            if paper["scope"]:
                paper["scope"]["reason_code"] = (
                    "supported_aspect"
                    if paper["scope"]["status"] == "pass"
                    else "insufficient_evidence"
                )
        return schema.model_validate(value)


@pytest.mark.parametrize(
    "statuses,expected",
    [(("pass",), True), (("fail",), False), (("uncertain", "pass"), True), (("uncertain",), False)],
)
@pytest.mark.parametrize("batch", [True, False])
def test_v2_shared_gate(statuses, expected, batch):
    h, papers = setup(V2Model(statuses))
    h.state.scope_revision = "v2"
    asyncio.run(scope.screen(h, [(p, h.state.subtopics) for p in papers[: 2 if batch else 1]]))
    assert all(d["include"] == expected for d in h.state.decisions.values())
    assert all(d["admitted"] == expected for d in h.state.screening_diagnostics.values())
    assert h.state.scope_policy_snapshot["schema_version"] == "3"
    before = h.llm.calls
    asyncio.run(scope.screen(h, [(p, h.state.subtopics) for p in papers[: 2 if batch else 1]]))
    assert h.llm.calls == before


def test_cjk_quotes_and_frozen_policy():
    h, papers = setup(V2Model())
    h.state.scope_revision = "v2"
    p = papers[0].model_copy(
        update={"snippet": "使用精确匹配率衡量长文档中语言模型的证据检索准确性。"}
    )
    assert scope.evidence_matches(h, "精确匹配率衡量长文档中语言模型", p)
    assert not scope.evidence_matches(h, "精确匹配率衡量图像分类准确性", p)
    assert not scope.evidence_matches(h, "精确", p)
    h.state.scope_revision = "v1"
    assert scope.pin_policy(h.state)["schema_version"] == "3"


def test_unicode_only_revision_keeps_original_prompt_and_schema():
    h, papers = setup(V2Model())
    old = scope.pin_policy(h.state).copy()
    h.state.scope_policy_snapshot = {}
    h.state.scope_revision = "v1.3"
    new = scope.pin_policy(h.state)
    assert new["instructions"] == old["instructions"]
    assert new["adjudicate"] == old["adjudicate"]
    assert new["schema_version"] == old["schema_version"] == "2"
    p = papers[0].model_copy(update={"snippet": "使用精确匹配率衡量语言模型的检索准确性"})
    assert scope.evidence_matches(h, "精确匹配率衡量语言模型的检索准确性", p)
    assert not scope.evidence_matches(h, "精确匹配率衡量图像分类的准确性", p)
    h.state.scope_policy_snapshot = old
    assert not scope.evidence_matches(h, "精确匹配率衡量语言模型的检索准确性", p)


def test_pass_without_topic_is_diagnostic_not_admission():
    h, papers = setup(V2Model(topic=False), max_scope_adjudications=0)
    h.state.scope_revision = "v2"
    asyncio.run(scope.screen(h, [(papers[0], h.state.subtopics)]))
    assert h.state.screening_diagnostics["p1"]["scope_pass_without_topic"]
    assert not h.state.decisions[canonical(["s1", "p1"])]["include"]


@pytest.mark.parametrize(
    "match,anchor,expected",
    [
        ("pass", "retrieval", "pass"),
        ("fail", "retrieval", "fail"),
        ("uncertain", "retrieval", "uncertain"),
        ("pass", "invented task", "uncertain"),
    ],
)
def test_task_applicability_is_required_separately(match, anchor, expected):
    from tests.test_scope_policy import QUOTE

    h, papers = setup(V2Model())
    h.state.scope_revision = "v3"
    result = scope.ScopedPaperScreenV3(
        paper_id="p1",
        probabilities={"s1": 0.99},
        reason="topic fit",
        scope=scope.ScopeJudgementV3(
            status="pass",
            reason="partial dimension",
            aspect="metric",
            evidence=QUOTE,
            reason_code="supported_aspect",
            object_task_match=match,
            question_anchor=anchor,
        ),
    )
    checked = scope.checked_scope(result, papers[0], question=h.config.question)
    assert checked.status == expected
    h.state.scope_results["p1"] = {**checked.model_dump(), **scope.binding(h, papers[0])}
    assert scope.scope_passes(h, papers[0]) == (expected == "pass")
