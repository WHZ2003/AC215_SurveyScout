"""Issue 4: lifecycle, retrieval, compaction, consolidation and restart contracts."""

import asyncio
import json

import pytest

from api.harness.context import ContextBuilder
from api.harness.contracts import RunConfig, RunState, Subtopic
from api.harness.relevance import OfflineDecider
from api.harness.workflow import Harness
from api.memory import Memory, canonical, digest, evidence
from api.memory_compaction import compact_history
from api.memory_maintenance import Proposals, inspect_jobs, maintain
from api.memory_store import RevisionConflict
from api.storage import Storage
from tests.fakes import FakeLibrary, entry


def setup_db(url="sqlite://"):
    db = Storage(url)
    state = RunState(
        run_id="v2",
        project_id="p",
        memory_policy="improved",
        source_version="v1",
        config=RunConfig(
            question="Which benchmarks evaluate long context retrieval?", project_id="p"
        ),
    )
    db.create(state)
    ref, text = evidence("2401.00001", entry("2401.00001"))
    db.put_source(ref, text)
    m = Memory(
        project_id="p",
        origin_run_id="v2",
        memory_type="finding",
        schema_version=2,
        scope_kind="paper",
        scope={"paper_id": ref.paper_id},
        content=text,
        quote=text,
        evidence_refs=[ref],
        dependency_refs=[ref],
        source_kind="original",
        source_version="v1",
        claim_key=digest(text),
        year=2024,
        categories=["cs.CL"],
    )
    return db, state, ref, m


def context(db, state, ref, prompt="Current accepted paper", **kwargs):
    revision, candidates = db.memory_snapshot(state.project_id)
    task = {
        "goal": "Compare benchmarks",
        "instructions": "Write from evidence",
        "prompt": prompt,
        "evidence_refs": [ref],
        "evidence": [],
        "memory_revision": revision,
        "invalid_memory_ids": [m.memory_id for m in candidates if not db.evidence_valid(m)],
        **kwargs,
    }
    return ContextBuilder(candidates).build_context("synthesizer", state, task, 24000)


def test_paraphrased_question_reuses_only_explicit_paper_knowledge():
    db, s, ref, m = setup_db()
    m = db.write_memory(m)
    s.config.question = "How are long contexts benchmarked?"
    s.source_version = "unrelated-library-change"
    assert m.memory_id in context(db, s, ref).memory_ids
    scoped = m.model_copy(
        update={
            "memory_id": "question",
            "scope_kind": "question",
            "scope": {"paper_id": ref.paper_id, "question_hash": digest("different question")},
            "claim_key": "another",
            "content": "Question-specific benchmark conclusion",
        }
    )
    db.write_memory(scoped)
    assert "question" not in context(db, s, ref).memory_ids


def test_project_isolation_happens_before_ranking():
    db, s, ref, m = setup_db()
    db.write_memory(m)
    s.project_id = "other"
    assert not context(db, s, ref).memory_ids


@pytest.mark.parametrize("status", ["revoked", "stale", "archived", "unsupported"])
def test_next_boundary_excludes_tombstones_and_extraction_cannot_revive(status):
    db, s, ref, m = setup_db()
    saved = db.write_memory(m)
    before = context(db, s, ref)
    db.revoke("p", saved.memory_id, status)
    after = context(db, s, ref)
    assert saved.memory_id in before.memory_ids and saved.memory_id not in after.memory_ids
    assert after.memory_revision > before.memory_revision
    assert (
        db.write_memory(
            m.model_copy(update={"memory_id": "repeat", "source_version": "new"})
        ).memory_id
        == saved.memory_id
    )


def test_original_evidence_change_invalidates_only_dependencies_and_not_archival_replay():
    db, s, ref, m = setup_db()
    saved = db.write_memory(m)
    unrelated, text = evidence("other", "## Abstract\nOther paper.\n")
    db.put_source(unrelated, text)
    assert db.list_memories("p")[0].status == "active"
    new_ref, new_text = evidence(ref.paper_id, "## Abstract\nChanged benchmark abstract.\n")
    db.put_source(new_ref, new_text)
    assert db.list_memories("p")[0].status == "stale"
    db.put_source(ref, db.source(ref.evidence_id)["text"], observe=False)
    assert not db.evidence_valid(saved)
    assert db.source(ref.evidence_id)


def test_generated_entry_changes_do_not_invalidate_abstract_claim():
    db, s, ref, m = setup_db()
    saved = db.write_memory(m)
    from api.harness.contracts import EvidenceRef

    for text in ("generated card one", "generated card two"):
        mixed = EvidenceRef(
            evidence_id=digest(text),
            paper_id=ref.paper_id,
            source_type="library_entry",
            content_hash=digest(text),
            locator="entry",
            source_kind="mixed",
        )
        db.put_source(mixed, text)
    assert db.list_memories("p")[0].status == "active"
    assert db.evidence_valid(saved)


def test_audit_revisions_and_optimistic_edits():
    db, s, ref, m = setup_db()
    saved = db.write_memory(m)
    bundle = context(db, s, ref)
    revision = db.memory_revision("p")
    db.record_selection("p", "v2", "step", "context-id", bundle.model_dump())
    db.record_selection("p", "v2", "step", "context-id", bundle.model_dump())
    assert db.memory_revision("p") == revision
    db.revoke("p", saved.memory_id, expected_revision=1)
    assert [v["revision"] for v in db.memory_history("p", saved.memory_id)] == [1, 2]
    assert bundle.memory_revisions[saved.memory_id] == 1
    with pytest.raises(RevisionConflict):
        db.revoke("p", saved.memory_id, expected_revision=1)
    assert sum(e["kind"] == "selected" for e in db.memory_events("p")) == 1


def test_different_wording_is_not_automatically_conflict():
    db, s, ref, m = setup_db()
    db.write_memory(m)
    db.write_memory(
        m.model_copy(
            update={
                "memory_id": "complement",
                "claim_key": "other-claim",
                "content": "Another compatible benchmark description",
            }
        )
    )
    assert all(x.verification_status == "unverified" for x in db.list_memories("p"))


def test_rank_budget_and_current_card_deduplication():
    db, s, ref, m = setup_db()
    saved = db.write_memory(m)
    assert context(db, s, ref, prompt=m.content).omitted[0]["reason"] == "duplicate_current_card"
    s.config.memory_max_items = 1
    other = m.model_copy(
        update={
            "memory_id": "0000",
            "claim_key": "unrelated",
            "content": "Image compression methods",
            "quote": m.quote,
        }
    )
    db.write_memory(other)
    bundle = context(db, s, ref)
    assert bundle.memory_ids == [saved.memory_id]
    assert bundle.estimated_tokens <= bundle.input_token_budget
    assert bundle.ranking[0]["id"] == saved.memory_id


def test_disagreement_is_explicit_not_a_single_unqualified_claim():
    db, s, ref, m = setup_db()
    m.verification_status = "unresolved"
    m.conflict_ids = ["not-accessible"]
    db.write_memory(m)
    payload = json.loads(context(db, s, ref).messages[1]["content"])
    assert payload["disagreements"][0]["other_claims_unavailable"]
    assert not payload["historical_memories"]


def test_compaction_preserves_original_history_and_survives_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'compact.sqlite'}"
    db, s, ref, m = setup_db(url)
    s.subtopics = [Subtopic(id="s1", name="Unanswered benchmarks")]
    for i in range(35):
        s.log("search", "Search activity", query=f"benchmark {i}")
    original = canonical(s.events)
    identity, projection = compact_history(s, [], db)
    assert projection["open_questions"] == ["Unanswered benchmarks"]
    assert len(db.artifact(identity)["event_ids"]) == 30
    assert canonical(s.events) == original
    reopened = Storage(url)
    assert compact_history(s, [], reopened) == (identity, projection)
    assert reopened.artifact(identity)["budget"]["calls"] == 0


def test_maintenance_failure_is_isolated_and_success_is_idempotent():
    db, s, ref, m = setup_db()
    from api.harness.contracts import Card
    from api.harness.llm import attempt_observer

    s.cards = [
        Card(
            arxiv_id=ref.paper_id,
            title="Benchmark",
            subtopic_id="s1",
            relevance=0.9,
            decided_by="test",
            found_by="test",
            contribution="Benchmark",
            method="",
            key_result="",
            limitation="",
            card_source="test",
            evidence_refs=[ref],
        )
    ]
    s.status = "done"
    db.save(s)

    class Model:
        name = "fake"
        output_tokens = 100
        calls = 0

        async def parse(self, instructions, prompt, schema):
            self.calls += 1
            attempt_observer.get()({"event": "started"})
            return Proposals(
                proposals=[
                    {
                        "action": "add",
                        "content": m.content,
                        "quote": m.quote,
                        "evidence_id": ref.evidence_id,
                    }
                ]
            )

    model = Model()
    first = asyncio.run(maintain(s, db, model))
    second = asyncio.run(maintain(s, db, model))
    assert first["status"] == second["status"] == "done" and model.calls == 1
    assert inspect_jobs(db, "other") == []
    assert db.get(s.run_id).status == "done"
    assert all(x.verification_status == "unverified" for x in db.list_memories("p"))


def test_maintenance_bad_proposal_rolls_back_entire_batch():
    db, s, ref, m = setup_db()
    s.status = "done"
    db.save(s)

    class Model:
        name = "bad-proposal"
        output_tokens = 10

        async def parse(self, instructions, prompt, schema):
            return Proposals(
                proposals=[
                    {
                        "action": "add",
                        "content": "Unsupported",
                        "quote": "invented",
                        "evidence_id": ref.evidence_id,
                    }
                ]
            )

    result = asyncio.run(maintain(s, db, Model()))
    assert result["status"] == "failed"
    assert not db.list_memories("p")
    assert db.get(s.run_id).status == "done"


def test_new_call_boundary_refreshes_memories_without_reexecuting_completed_step():
    db, s, ref, m = setup_db()
    s.source_version = "unknown"
    h = Harness(s, FakeLibrary(), None, OfflineDecider(), db)
    asyncio.run(h.prepare_memory())
    saved = db.write_memory(m)
    asyncio.run(h.refresh_memory())
    assert saved.memory_id in h.state.memory_ids
    db.revoke("p", saved.memory_id)
    asyncio.run(h.refresh_memory())
    assert saved.memory_id not in h.state.memory_ids


def test_source_and_revision_survive_interrupted_transaction():
    db, s, ref, m = setup_db()
    with pytest.raises(RuntimeError), db.memory_transaction() as connection:
        db._write_memory(connection, m)
        raise RuntimeError("crash before commit")
    assert db.memory_revision("p") == 0 and not db.list_memories("p")
    assert db.memory_history("p", m.memory_id) == [] and db.memory_events("p") == []


def test_reusable_scope_requires_quote_and_decisions_stay_scoped():
    db, s, ref, m = setup_db()
    with pytest.raises(ValueError):
        db.write_memory(m.model_copy(update={"quote": "invented quote"}))
    with pytest.raises(ValueError):
        db.write_memory(m.model_copy(update={"memory_type": "decision"}))
    with pytest.raises(ValueError):
        db.write_memory(m.model_copy(update={"verification_status": "verified"}))


def add_card(s, ref):
    from api.harness.contracts import Card

    s.cards = [
        Card(
            arxiv_id=ref.paper_id,
            title="Benchmark",
            year=2024,
            subtopic_id="s1",
            relevance=0.9,
            decided_by="test",
            found_by="test",
            contribution="test",
            method="",
            key_result="",
            limitation="",
            card_source="test",
            evidence_refs=[ref],
        )
    ]
    s.status = "done"


def test_duplicate_against_original_evidence_is_omitted():
    db, s, ref, m = setup_db()
    m = db.write_memory(m)
    bundle = context(db, s, ref, evidence=[db.source(ref.evidence_id)])
    assert m.memory_id not in bundle.memory_ids
    assert any(o["reason"] == "duplicate_current_card" for o in bundle.omitted)


def test_planner_gets_inventory_without_old_screening_conclusions():
    db, s, ref, m = setup_db()
    m.scope["title"] = "Long context benchmark"
    db.write_memory(m)
    bundle = ContextBuilder(db.list_memories("p")).build_context(
        "planner", s, {"goal": "plan", "instructions": "plan", "prompt": "new question"}, 24000
    )
    body = json.loads(bundle.messages[1]["content"])
    assert body["historical_memories"][0]["content"]["paper_id"] == ref.paper_id
    assert "screen again" in body["historical_memories"][0]["content"]["instruction"]
    assert m.content not in bundle.messages[1]["content"]


def test_maintenance_interrupted_apply_reuses_persisted_proposal(monkeypatch):
    from api.harness.llm import attempt_observer

    db, s, ref, m = setup_db()
    add_card(s, ref)
    db.save(s)

    class Model:
        name = "test"
        output_tokens = 100
        calls = 0

        async def parse(self, instructions, prompt, schema):
            self.calls += 1
            attempt_observer.get()({"event": "started"})
            return Proposals(
                proposals=[
                    {
                        "action": "add",
                        "content": m.content,
                        "quote": m.quote,
                        "evidence_id": ref.evidence_id,
                    }
                ]
            )

    model = Model()
    original = db._write_memory

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("after write before commit")

    monkeypatch.setattr(db, "_write_memory", fail)
    first = asyncio.run(maintain(s, db, model))
    assert first["status"] == "failed" and not db.list_memories("p")
    assert db.memory_revision("p") == 0 and db.memory_events("p") == []
    monkeypatch.setattr(db, "_write_memory", original)
    second = asyncio.run(maintain(s, db, model))
    assert second["status"] == "done" and model.calls == 1 and second["attempts"] == 1
    assert db.get(s.run_id).status == "done"


@pytest.mark.parametrize("calls,tokens", [(0, 10000), (3, 0)])
def test_maintenance_rejects_call_before_spending_budget(calls, tokens):
    from api.harness.llm import attempt_observer

    db, s, ref, m = setup_db()
    add_card(s, ref)
    db.save(s)
    s.config.maintenance_max_calls = calls
    s.config.maintenance_token_budget = tokens

    class Model:
        name = "test"
        output_tokens = 100
        paid_calls = 0

        async def parse(self, instructions, prompt, schema):
            attempt_observer.get()({"event": "started"})
            self.paid_calls += 1
            return Proposals()

    model = Model()
    job = asyncio.run(maintain(s, db, model))
    assert job["status"] == "failed" and model.paid_calls == 0
    assert not db.list_memories("p")


def test_parent_invalidation_and_archived_versions_survive_reopen(tmp_path):
    db, s, ref, m = setup_db("sqlite:///" + str(tmp_path / "memory.db"))
    parent = db.write_memory(m)
    child = db.write_memory(
        m.model_copy(
            update={
                "memory_id": "derived",
                "content": "Related benchmark fact",
                "claim_key": "derived",
                "parent_ids": [parent.memory_id],
            }
        )
    )
    db.revoke("p", parent.memory_id, "unsupported")
    reopened = Storage("sqlite:///" + str(tmp_path / "memory.db"))
    assert (
        next(m for m in reopened.list_memories("p") if m.memory_id == child.memory_id).status
        == "stale"
    )
    assert len(reopened.memory_history("p", child.memory_id)) == 2


def test_memory_write_is_fenced_by_run_lease():
    db, s, ref, m = setup_db()
    assert db.acquire(s.run_id, "new-worker")
    with pytest.raises(ValueError, match="lease"):
        db.write_memory(m, owner="old-worker")
    assert not db.list_memories("p")
    db.write_memory(m, owner="new-worker")


def test_completed_model_call_does_not_refresh_or_reexecute():
    db, s, ref, m = setup_db()

    class Model:
        name = "test"
        provider = "test"
        output_tokens = 100
        calls = 0

        async def parse(self, instructions, prompt, schema):
            self.calls += 1
            return Proposals()

    model = Model()
    h = Harness(s, FakeLibrary(), model, OfflineDecider(), db)

    async def call():
        return await h.ask_for("planner", "same-step")("instructions", "prompt", Proposals)

    asyncio.run(call())
    before = list(s.context_ids)
    db.write_memory(m)
    asyncio.run(call())
    assert model.calls == 1 and s.context_ids == before


def test_compaction_failure_preserves_history_and_model_can_continue(monkeypatch):
    db, s, ref, m = setup_db()
    for i in range(35):
        s.log("search", "search", query=str(i))
    original = list(s.events)

    class Model:
        name = "test"
        provider = "test"
        output_tokens = 100

        async def parse(self, instructions, prompt, schema):
            return Proposals()

    def fail(*args):
        raise RuntimeError("injected compaction failure")

    monkeypatch.setattr("api.memory_compaction.compact_history", fail)
    h = Harness(s, FakeLibrary(), Model(), OfflineDecider(), db)
    asyncio.run(
        h.ask_for("planner", "after-compaction-failure")("instructions", "prompt", Proposals)
    )
    assert s.events[: len(original)] == original
    assert any(e.kind == "compaction_failure" for e in s.events)
    assert s.context_ids


def test_disabled_memory_does_not_invalidate_project_knowledge():
    db, s, ref, m = setup_db()
    m = db.write_memory(m)
    s.source_version = "unknown"
    s.memory_policy = "off"
    h = Harness(s, FakeLibrary(), None, OfflineDecider(), db)
    asyncio.run(h.prepare_memory())
    assert db.list_memories("p")[0].status == "active"
    assert h.memories == [] and s.memory_ids == []


def test_stale_worker_cannot_invalidate_sources():
    db, s, ref, m = setup_db()
    db.write_memory(m)
    db.acquire(s.run_id, "new-worker")
    changed, text = evidence(ref.paper_id, entry(ref.paper_id) + "changed text")
    with pytest.raises(ValueError, match="lease"):
        db.put_source(changed, text, owner="old-worker", run_id=s.run_id)
    assert db.list_memories("p")[0].status == "active"


def test_maintenance_evidence_based_question_is_allowed():
    from api.harness.llm import attempt_observer

    db, s, ref, m = setup_db()
    add_card(s, ref)
    db.save(s)

    class Model:
        name = "test"
        output_tokens = 100

        async def parse(self, instructions, prompt, schema):
            attempt_observer.get()({"event": "started"})
            return Proposals(
                proposals=[
                    {
                        "action": "add",
                        "kind": "question",
                        "content": "Which benchmarks need further evaluation?",
                        "evidence_id": ref.evidence_id,
                        "quote": m.quote,
                    }
                ]
            )

    job = asyncio.run(maintain(s, db, Model()))
    assert job["status"] == "done"
    item = db.list_memories("p")[0]
    assert item.memory_type == "question" and item.evidence_refs == [ref]
    assert item.verification_status == "unverified"


def test_maintenance_input_preserves_sources_before_optional_inventory():
    from api.memory_maintenance import _maintenance_input

    db, s, ref, m = setup_db()
    add_card(s, ref)
    for i in range(30):
        db.write_memory(
            Memory(
                project_id="p",
                memory_type="constraint",
                scope={"key": str(i)},
                content="User constraint. " * 100,
                source_kind="user",
            )
        )
    with db.engine.connect() as connection:
        payload = _maintenance_input(s, connection, None)
    assert payload["sources"] and len(payload["existing"]) < 30


def test_consolidation_keeps_provenance_and_prior_versions():
    from api.harness.llm import attempt_observer

    db, s, ref, m = setup_db()
    add_card(s, ref)
    db.save(s)
    left = db.write_memory(m)
    right = db.write_memory(
        m.model_copy(
            update={
                "memory_id": "paraphrase",
                "content": "Paraphrased benchmark description",
                "claim_key": "paraphrase",
            }
        )
    )

    class Model:
        name = "test"
        output_tokens = 100

        async def parse(self, instructions, prompt, schema):
            attempt_observer.get()({"event": "started"})
            return Proposals(
                proposals=[
                    {
                        "action": "archive",
                        "target_id": left.memory_id,
                        "other_id": right.memory_id,
                        "relation": "paraphrase",
                    }
                ]
            )

    result = asyncio.run(maintain(s, db, Model()))
    assert result["status"] == "done"
    items = {x.memory_id: x for x in db.list_memories("p")}
    assert items[left.memory_id].status == "archived" and items[right.memory_id].status == "active"
    assert len(db.memory_history("p", left.memory_id)) == 2
    assert any(e["kind"] == "relation_proposed" for e in db.memory_events("p"))


def test_memory_api_optimistic_edit_archive_and_history():
    from fastapi.testclient import TestClient

    from api.service import create_app
    from tests.test_api import SETTINGS

    app = create_app(SETTINGS)
    with TestClient(app) as client:
        item = client.post(
            "/api/v1/projects/manage/memories",
            json={
                "project_id": "manage",
                "memory_type": "constraint",
                "content": "Use abstracts",
                "scope": {"key": "evidence"},
                "source_kind": "user",
            },
        ).json()
        path = "/api/v1/projects/manage/memories/" + item["memory_id"]
        assert (
            client.patch(
                path, json={"content": "Use original abstracts", "expected_revision": 1}
            ).status_code
            == 200
        )
        assert (
            client.patch(path, json={"status": "archived", "expected_revision": 1}).status_code
            == 409
        )
        assert len(client.get(path + "/history").json()) == 2
        audit = client.get("/api/v1/projects/manage/memory-audit").json()
        assert audit["revision"] == 3 and audit["events"]
        assert (
            client.get("/api/v1/projects/other/memories/" + item["memory_id"] + "/history").json()
            == []
        )


def test_gemini_attempt_observer_and_maintenance_output_cap(monkeypatch):
    import httpx

    from api.harness.llm import GeminiLLM, attempt_observer, output_token_limit

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    telemetry = []

    def response(request):
        body = json.loads(request.content)
        assert body["generationConfig"]["maxOutputTokens"] == 256
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"proposals":[]}'}]}}],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 4},
            },
        )

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            observer = attempt_observer.set(telemetry.append)
            limit = output_token_limit.set(256)
            try:
                await GeminiLLM("test", client).parse("instruction", "input", Proposals)
            finally:
                attempt_observer.reset(observer)
                output_token_limit.reset(limit)

    asyncio.run(call())
    assert [e["event"] for e in telemetry] == ["started", "finished"]
    assert telemetry[-1]["usage"]["prompt_tokens"] == 20


def test_openai_metered_call_disables_hidden_retries_and_caps_output():
    from types import SimpleNamespace

    from api.harness.llm import OpenAILLM, attempt_observer, output_token_limit

    telemetry = []

    class Client:
        def __init__(self):
            self.responses = self
            self.retry_limit = None

        def with_options(self, **kwargs):
            self.retry_limit = kwargs["max_retries"]
            return self

        async def parse(self, **kwargs):
            assert kwargs["max_output_tokens"] == 256
            return SimpleNamespace(
                output_parsed=Proposals(), usage=SimpleNamespace(input_tokens=20, output_tokens=4)
            )

    client = Client()

    async def call():
        observer = attempt_observer.set(telemetry.append)
        limit = output_token_limit.set(256)
        try:
            await OpenAILLM("test", client).parse("instruction", "input", Proposals)
        finally:
            attempt_observer.reset(observer)
            output_token_limit.reset(limit)

    asyncio.run(call())
    assert client.retry_limit == 0 and [e["event"] for e in telemetry] == ["started", "finished"]


def test_shutdown_during_maintenance_keeps_completed_report(monkeypatch):
    from api.runs import RunStore

    async def exercise():
        reached = asyncio.Event()

        async def maintenance(*args):
            reached.set()
            await asyncio.Event().wait()

        monkeypatch.setattr("api.memory_maintenance.maintain", maintenance)
        store = RunStore()
        state = store.start(
            RunConfig(
                question="How is long context retrieval evaluated?", distillation_enabled=True
            ),
            {},
            FakeLibrary,
            None,
            OfflineDecider(),
        )
        await asyncio.wait_for(reached.wait(), timeout=10)
        workers = list(store._tasks)
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        assert store.get(state.run_id).status == "done"

    asyncio.run(exercise())
