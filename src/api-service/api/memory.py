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
    memory_type: Literal["constraint", "finding", "decision", "procedure"]
    content: str = Field(min_length=1, max_length=12000)
    scope: dict[str, str] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    source_kind: Literal[
        "original", "model_summary", "derived_summary", "model_inference", "user", "event"
    ]
    source_version: str = "unknown"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: Literal["active", "superseded", "revoked", "stale"] = "active"
    verification_status: Literal["unverified", "unresolved", "unsupported", "verified"] = (
        "unverified"
    )
    supersedes: str | None = None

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
        if self.memory_type == "procedure" and not self.scope.get("event_id"):
            raise ValueError("Procedures require an observed event")
        return self
