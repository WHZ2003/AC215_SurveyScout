"""Allowlisted, versioned instructions with immutable per-run snapshots."""

import hashlib
from pathlib import Path

from api.harness.contracts import RunState
from api.harness.llm import ProviderError

SKILL_ID = "research_question_expansion"
ROOT = Path(__file__).parent
REGISTRY = {
    SKILL_ID: {
        "id": SKILL_ID,
        "version": "1.0.0",
        "description": "Clarify research intent and expand retrieval expressions within user scope",
        "allowed_roles": ["planner"],
        "enabled": True,
        "content_path": "research_question_expansion/SKILL.md",
        "input_schema_version": "1",
        "output_schema_version": "1",
        "prompt_token_budget": 800,
    },
}


class SkillConfigurationError(ProviderError):
    """An explicit pre-dispatch configuration error; no implicit legacy fallback."""


def load_skill(skill_id: str, role: str = "planner", *, version: str | None = None) -> dict:
    """Only registered IDs can resolve a path; no model-selected filenames."""
    entry = REGISTRY.get(skill_id)
    if not entry or not entry["enabled"] or role not in entry["allowed_roles"]:
        raise SkillConfigurationError("Required skill is missing, disabled or unavailable to role")
    if version in {"2.0.0", "2.1.0"}:
        entry = {
            **entry,
            "version": version,
            "output_schema_version": "3" if version == "2.1.0" else "2",
            "content_path": "research_question_expansion/COMPACT_FILTERS.md"
            if version == "2.1.0"
            else "research_question_expansion/COMPACT.md",
            "prompt_token_budget": 300,
        }
    elif version not in {None, "1.0.0"}:
        raise SkillConfigurationError("Unsupported skill version")
    try:
        content = (ROOT / entry["content_path"]).read_text(encoding="utf-8")
    except OSError as error:
        raise SkillConfigurationError("Required skill content is unavailable") from error
    # Approximation only; the full system prompt and schema still pass ContextBuilder's
    # more conservative byte-based mandatory-input budget before any paid request.
    if not content.strip() or len(content.encode("utf-8")) > entry["prompt_token_budget"] * 4:
        raise SkillConfigurationError("Required skill is empty or exceeds its prompt budget")
    return {
        **entry,
        "content": content,
        "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
    }


def list_skills() -> list[dict]:
    """Inspect the implemented registry without advertising future capabilities."""
    return [
        {
            **{k: v for k, v in load_skill(key).items() if k != "content"},
            "experimental_versions": [
                {k: v for k, v in load_skill(key, version=version).items() if k != "content"}
                for version in ["2.0.0", "2.1.0"]
            ],
        }
        for key in REGISTRY
    ]


def pin_skill(state: RunState) -> dict:
    """Reuse a saved snapshot even if the installed skill changes or disappears."""
    if not state.skill_snapshot:
        state.skill_snapshot = (
            load_skill(SKILL_ID, version="2.1.0")
            if state.planning_revision == "compact-v2.1"
            else load_skill(SKILL_ID, version="2.0.0")
            if state.planning_revision == "compact-v2"
            else load_skill(SKILL_ID)
        )
    saved = state.skill_snapshot
    if (
        saved.get("id") != SKILL_ID
        or saved.get("output_schema_version") not in {"1", "2", "3"}
        or saved.get("input_schema_version") != "1"
        or not saved.get("version")
        or "planner" not in saved.get("allowed_roles", [])
        or saved.get("content_hash")
        != hashlib.sha256(saved.get("content", "").encode("utf-8")).hexdigest()
    ):
        raise SkillConfigurationError(
            "Saved skill snapshot is corrupt or has an unsupported schema"
        )
    return saved
