"""Project-scoped BM25 retrieval and role-specific, evidence-preserving projections."""

import json
import math
import re
from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from api.harness.context import ContextBundle

from api.harness.contracts import RunState
from api.memory import Memory, canonical, digest

POLICY = "scoped-bm25-v2"
ROLE_LIMITS = {"planner": 4, "replanner": 4, "relevance": 0, "carder": 4, "synthesizer": 6}


def tokens(text: str) -> list[str]:
    """Tokenize Latin identifiers and Chinese characters/bigrams without dropping negation."""
    result = re.findall(r"[a-z0-9]+", text.lower())
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        result.extend(run)
        result.extend(run[i : i + 2] for i in range(len(run) - 1))
    return result


def rank(candidates: list[Memory], query: str, paper_id: str = "") -> list[tuple[Memory, float]]:
    """Score only eligible candidates so other projects cannot affect IDF statistics."""
    documents = [Counter(tokens(m.content + " " + m.scope.get("title", ""))) for m in candidates]
    lengths = [sum(d.values()) for d in documents]
    average = sum(lengths) / len(lengths) if lengths else 1
    terms = set(tokens(query))
    frequency = {t: sum(t in d for d in documents) for t in terms}
    scored = []
    for m, doc, length in zip(candidates, documents, lengths, strict=True):
        score = 0.0
        for t in terms:
            tf = doc.get(t, 0)
            if tf:
                idf = math.log(1 + (len(documents) - frequency[t] + 0.5) / (frequency[t] + 0.5))
                score += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * length / max(average, 1)))
        if paper_id and m.scope.get("paper_id") == paper_id:
            score += 2
        scored.append((m, round(score, 6)))
    return sorted(scored, key=lambda item: (-item[1], item[0].memory_id))


def exclusion(m: Memory, role: str, state: RunState, task: dict) -> str | None:
    """Enforce scope/lifecycle before ranking; finding references never imply acceptance."""
    if m.project_id != state.project_id:
        return "different_project"
    if m.status != "active":
        return m.status
    if m.verification_status == "unsupported":
        return "unsupported"
    if m.memory_id in task.get("invalid_memory_ids", []):
        return "evidence_unavailable_or_changed"
    if m.scope.get("question_hash") and m.scope["question_hash"] != digest(state.config.question):
        return "different_question"
    if m.memory_type == "constraint":
        return "constraint_frozen_in_run_configuration"
    if m.memory_type == "decision" and (
        m.origin_run_id != state.run_id or m.scope.get("subtopic") != task.get("subtopic_id")
    ):
        return "different_subtopic_or_run"
    if m.scope_kind == "legacy" and m.source_version != state.source_version:
        return "different_source_version"
    if (
        state.config.year_max is not None
        and m.memory_type == "finding"
        and (m.year is None or m.year > state.config.year_max)
    ):
        return "year_filter"
    if (
        state.config.categories
        and m.memory_type == "finding"
        and not set(state.config.categories).intersection(m.categories)
    ):
        return "category_filter"
    paper_ids = {r.paper_id for r in m.dependency_refs or m.evidence_refs}
    if role == "relevance":
        return "fresh_screening_uses_original_evidence"
    if role == "carder" and paper_ids != {task.get("paper_id")}:
        return "different_paper"
    if role == "synthesizer" and m.memory_type == "finding":
        allowed = {r.paper_id for r in task.get("evidence_refs", [])}
        if not paper_ids or not paper_ids.issubset(allowed):
            return "not_in_current_accepted_evidence"
    return None


def duplicate(m: Memory, prompt: str) -> bool:
    """Compare claims against current task content, not just other memory records."""
    normalized = " ".join(tokens(prompt))
    try:
        value = json.loads(m.content)
    except (ValueError, TypeError):
        value = None
    claims = (
        [str(v) for k, v in value.items() if k != "title"]
        if isinstance(value, dict)
        else [m.content]
    )
    return bool(claims) and all(" ".join(tokens(claim)) in normalized for claim in claims)


def build_context(
    memories: list[Memory], role: str, state: RunState, task: dict, budget: int
) -> "ContextBundle":
    """Build auditable messages with optional memories and whole required evidence."""
    from api.harness.context import BOUNDARY, ContextBundle, estimate_tokens

    if role not in ROLE_LIMITS:
        raise ValueError("Unsupported context role")
    refs = {r.evidence_id: r for r in task.get("evidence_refs", [])}
    material = {
        "question": state.config.question,
        "constraints": {
            **state.config.constraints,
            "year_max": state.config.year_max,
            "categories": state.config.categories,
        },
        "step_goal": task["goal"],
        "task_material": task["prompt"],
        "evidence": list({canonical(e): e for e in task.get("evidence", [])}.values()),
        "historical_memories": [],
        "disagreements": [],
    }
    instructions = BOUNDARY + "\n" + task["instructions"] + task.get("schema_instructions", "")

    def count() -> int:
        return estimate_tokens(instructions) + estimate_tokens(canonical(material))

    mandatory = count()
    optional_limit = min(budget, mandatory + state.config.memory_token_budget)
    omitted, eligible, used = [], [], []
    by_id = {m.memory_id: m for m in memories}
    for m in memories:
        reason = exclusion(m, role, state, task)
        if (
            reason == "constraint_frozen_in_run_configuration"
            and state.config.constraints.get(m.scope.get("key", "")) == m.content
        ):
            used.append(m.memory_id)
        elif reason:
            omitted.append({"id": m.memory_id, "reason": reason})
        else:
            eligible.append(m)
    query = state.config.question + " " + task.get("retrieval_query", task["goal"])
    ranking = rank(eligible, query, task.get("paper_id", ""))
    scores = [{"id": m.memory_id, "score": score} for m, score in ranking]
    eligible_ids = {m.memory_id for m in eligible}
    handled, fingerprints = set(), set()
    admitted = 0
    for m, score in ranking:
        if m.memory_id in handled:
            continue
        group = [m]
        if m.verification_status == "unresolved":
            group += [by_id[i] for i in m.conflict_ids if i in eligible_ids and i != m.memory_id]
        handled.update(x.memory_id for x in group)
        fingerprint = (
            "inventory:" + m.scope.get("paper_id", m.memory_id)
            if role in {"planner", "replanner"} and m.memory_type == "finding"
            else digest(m.content)
        )
        reason = None
        if score <= 0:
            reason = "no_lexical_match"
        elif admitted + len(group) > min(state.config.memory_max_items, ROLE_LIMITS[role]):
            reason = "role_item_limit"
        elif m.verification_status != "unresolved" and duplicate(
            m, task["prompt"] + canonical(task.get("evidence", []))
        ):
            reason = "duplicate_current_card"
        elif fingerprint in fingerprints:
            reason = "duplicate_memory"
        projections = [
            {
                "id": x.memory_id,
                "content": (
                    {
                        "paper_id": x.scope.get("paper_id"),
                        "title": x.scope.get("title", ""),
                        "instruction": (
                            "Historical paper inventory; screen again for this question."
                        ),
                    }
                    if role in {"planner", "replanner"} and x.memory_type == "finding"
                    else x.content
                ),
                "kind": x.source_kind,
                "memory_type": x.memory_type,
                "verification": x.verification_status,
                "evidence_ids": [r.evidence_id for r in x.dependency_refs or x.evidence_refs],
            }
            for x in group
        ]
        field = "disagreements" if m.verification_status == "unresolved" else "historical_memories"
        item = (
            {
                "status": "unresolved",
                "claims": projections,
                "other_claims_unavailable": any(i not in eligible_ids for i in m.conflict_ids),
            }
            if field == "disagreements"
            else projections[0]
        )
        if not reason:
            material[field].append(item)
            if count() > optional_limit:
                material[field].pop()
                reason = "optional_material_exceeds_budget"
        if reason:
            omitted.extend({"id": x.memory_id, "reason": reason} for x in group)
            if field == "disagreements" and score > 0:
                notice = {"status": "unresolved_not_expanded", "ids": [x.memory_id for x in group]}
                material[field].append(notice)
                if count() > optional_limit:
                    material[field].pop()
                    # Do not silently deliver a context that hides a relevant disagreement.
                    mandatory = max(mandatory, budget + 1)
        else:
            admitted += len(group)
            for x in group:
                used.append(x.memory_id)
                fingerprints.add(fingerprint if x is m else digest(x.content))
                refs.update({r.evidence_id: r for r in x.dependency_refs or x.evidence_refs})
    compact_ids = []
    if task.get("working_summary") and role in {"planner", "replanner"}:
        material["working_summary"] = task["working_summary"]
        if count() > optional_limit:
            material.pop("working_summary")
            omitted.append({"id": task["working_summary_id"], "reason": "summary_exceeds_budget"})
        else:
            compact_ids.append(task["working_summary_id"])
    return ContextBundle(
        role=role,
        messages=[
            {"role": "system", "content": instructions},
            {"role": "user", "content": canonical(material)},
        ],
        memory_ids=used,
        evidence_refs=list(refs.values()),
        state_version=state.state_version,
        estimated_tokens=count(),
        input_token_budget=budget,
        omitted=omitted,
        status="needs_split" if mandatory > budget else "ready",
        memory_revision=task.get("memory_revision", 0),
        memory_revisions={i: by_id[i].revision for i in used},
        selection_policy=POLICY,
        ranking=scores,
        compaction_ids=compact_ids,
    )
