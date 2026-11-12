"""Deterministic working-history compaction; original events are never modified."""

from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from api.storage import Storage

from api.harness.contracts import RunState
from api.memory import Memory, canonical, digest


def compact_history(
    state: RunState, memories: list[Memory], storage: "Storage"
) -> tuple[str, dict] | None:
    """Persist a bounded structured digest with exact event provenance and zero API cost."""
    if (
        not state.config.compaction_enabled
        or len(state.events) < state.config.compaction_event_threshold
    ):
        return None
    # Live coverage and pending state retain recent events; condense only older work.
    older = state.events[:-5]
    ids = [digest(canonical(e.model_dump(mode="json"))) for e in older]
    conflicts = sorted(
        m.memory_id
        for m in memories
        if m.status == "active" and m.verification_status == "unresolved"
    )
    input_state = {
        "events": ids,
        "coverage": [s.model_dump() for s in state.subtopics],
        "conflicts": {m.memory_id: m.revision for m in memories if m.memory_id in conflicts},
        "evidence": sorted({r.evidence_id for c in state.cards for r in c.evidence_refs}),
    }
    identity = "compaction:" + state.run_id + ":" + digest(canonical(input_state))
    saved = storage.artifact(identity)
    if saved:
        return identity, saved["projection"]
    counts = Counter(e.kind for e in older)
    searches = [e.data.get("query", "") for e in older if e.kind == "search"]
    projection = {
        "source_kind": "derived_summary",
        "verification_status": "unverified",
        "completed_work": dict(sorted(counts.items())),
        "recent_older_queries": searches[-6:],
        "older_query_count": len(searches),
        "coverage": [
            {"topic": s.id, "accepted": s.accepted, "candidates": s.retrieved}
            for s in state.subtopics
        ],
        "open_questions": [s.name for s in state.subtopics if s.accepted == 0],
        "unresolved_memory_ids": conflicts,
        "decisions": "Screening decisions remain scoped to their original run and topic.",
        "source_artifact": identity,
    }
    artifact = {
        "schema_version": 1,
        "policy": "structured-history-v1",
        "model": None,
        "prompt_version": None,
        "event_ids": ids,
        "event_range": [0, len(older)],
        "recent_events_preserved": 5,
        "memory_revisions": {m.memory_id: m.revision for m in memories if m.memory_id in conflicts},
        "evidence_ids": sorted({r.evidence_id for c in state.cards for r in c.evidence_refs}),
        "projection": projection,
        "budget": {"calls": 0, "input_tokens": 0, "output_tokens": 0},
        "omitted_details": (
            "Full search/event payloads remain in the original checkpoint; "
            "only six recent older query strings are projected."
        ),
    }
    storage.put_artifact(identity, artifact)
    return identity, projection
