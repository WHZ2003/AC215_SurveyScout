"""Typed, scoped memory and content-addressed evidence contracts."""

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from api.harness.contracts import EvidenceRef


def digest(value: str) -> str:
    """Stable UTF-8 content identity."""
    return hashlib.sha256(value.encode()).hexdigest()


def canonical(value: object) -> str:
    """Stable serialization for identities and selection."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def evidence(paper_id: str, entry: str) -> tuple[EvidenceRef, str]:
    """Extract only a real abstract section; otherwise label the mixed library entry."""
    match = re.search(r"^## Abstract\s*\n(.*?)(?=^## |\Z)", entry, re.M | re.S)
    text = match.group(1).strip() if match else entry
    kind = "abstract" if match else "library_entry"
    hashed = digest(text)
    return EvidenceRef(
        evidence_id=digest(paper_id + kind + hashed),
        paper_id=paper_id,
        source_type=kind,
        content_hash=hashed,
        locator=f"{kind}:characters:0-{len(text)}",
        source_kind="original" if match else "mixed",
    ), text


class Memory(BaseModel):
    """Versioned project data. Active and verified are independent properties."""

    memory_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    project_id: str = Field(min_length=1, max_length=128)
    origin_run_id: str | None = None
    origin_step_id: str | None = None
    memory_type: Literal["constraint", "finding", "decision", "procedure", "question"]
    content: str = Field(min_length=1, max_length=12000)
    scope: dict[str, str] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    source_kind: Literal[
        "original", "model_summary", "derived_summary", "model_inference", "user", "event"
    ]
    source_version: str = "unknown"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: Literal["active", "superseded", "revoked", "stale", "archived"] = "active"
    verification_status: Literal["unverified", "unresolved", "unsupported", "verified"] = (
        "unverified"
    )
    supersedes: str | None = None
    schema_version: int = Field(default=1, ge=1, le=2)
    revision: int = Field(default=1, ge=1)
    scope_kind: Literal["legacy", "question", "paper", "project"] = "legacy"
    dependency_refs: list[EvidenceRef] = Field(default_factory=list)
    parent_ids: list[str] = Field(default_factory=list)
    conflict_ids: list[str] = Field(default_factory=list)
    claim_key: str = ""
    quote: str = ""
    year: int | None = None
    categories: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_provenance(self) -> "Memory":
        """No automated path can promote a model statement to verified."""
        if self.verification_status == "verified":
            raise ValueError("Semantic verification is not implemented; verified is not writable")
        if self.memory_type == "finding" and not self.evidence_refs:
            raise ValueError("Findings require evidence references")
        if self.memory_type == "constraint" and self.source_kind != "user":
            raise ValueError("Constraints must be explicitly user provided")
        if self.memory_type == "constraint" and not self.scope.get("key"):
            raise ValueError("Constraints require a stable scope key")
        if self.memory_type == "decision" and not self.scope.get("question_hash"):
            raise ValueError("Decisions require question scope")
        if self.memory_type == "decision" and self.scope_kind in {"paper", "project"}:
            raise ValueError("Decisions cannot acquire reusable scope")
        if (
            self.schema_version >= 2
            and self.memory_type == "finding"
            and self.scope_kind not in {"paper", "question"}
        ):
            raise ValueError("New findings must explicitly use paper or question scope")
        if self.scope_kind == "paper":
            if self.memory_type != "finding" or not self.scope.get("paper_id"):
                raise ValueError("Paper scope requires a paper finding")
            if self.scope.get("question_hash") or not self.dependency_refs or not self.quote:
                raise ValueError("Reusable knowledge requires explicit evidence and a quote")
        if self.scope_kind == "question" and not self.scope.get("question_hash"):
            raise ValueError("Question scope requires a question hash")
        if self.memory_type == "procedure" and not self.scope.get("event_id"):
            raise ValueError("Procedures require an observed event")
        return self
