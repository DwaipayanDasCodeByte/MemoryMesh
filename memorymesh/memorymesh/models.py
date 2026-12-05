"""Pydantic v2 data models for MemoryMesh facts, records, decisions, and conflicts."""

from typing import Any, Literal, Optional

from memorymesh._compat import BaseModel, Field

EntityType = Literal["server", "app", "service", "database", "cache", "person", "org", "device", "other"]
MemoryStatus = Literal["current", "historical", "rejected", "plan", "conflict"]
ExtractorKind = Literal["llm", "rules", "structured", "manual"]
DecisionAction = Literal[
    "ADD",
    "REPLACE",
    "MODIFY",
    "COEXIST",
    "REJECT",
    "FLAG_CONFLICT",
    "PLAN",
    "UNDO",
]
ConflictStatus = Literal["open", "resolved"]


class Fact(BaseModel):
    """Structured fact extracted from text, JSON config, CSV row, or log line."""

    entity: Optional[str] = None
    entity_type: EntityType = "other"
    attribute: Optional[str] = None
    value: Optional[str] = None
    scope: str = "global"
    timestamp: Optional[str] = None
    hedged: bool = False
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    system_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    asserted_by: Optional[str] = None
    override_reason: Optional[str] = None
    is_manual_override: bool = False
    force_replace: bool = False
    relation: Optional[str] = None
    compatibility_note: Optional[str] = None
    source: Optional[str] = None
    raw_text: str = ""
    extractor: ExtractorKind = "rules"


class MemoryRecord(BaseModel):
    """Persisted bitemporal memory row in SQLite."""

    id: Optional[int] = None
    entity_id: int
    entity_name: Optional[str] = None
    attribute: str
    value: str
    value_normalized: str
    scope: str = "global"
    valid_from: str
    valid_to: Optional[str] = None
    recorded_at: str
    status: MemoryStatus = "current"
    confidence: float = Field(ge=0.0, le=1.0)
    system_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    asserted_by: Optional[str] = None
    source: str
    source_trust: float = Field(ge=0.0, le=1.0)
    extractor: ExtractorKind = "rules"
    supersedes_id: Optional[int] = None
    raw_text: str = ""


class Decision(BaseModel):
    """Deterministic contradiction-engine outcome with audit metadata."""

    action: DecisionAction
    rule_id: str
    reason: str
    target_memory_id: Optional[int] = None
    close_old: bool = False
    warnings: list[str] = Field(default_factory=list)
    memory_id: Optional[int] = None
    decision_id: Optional[int] = None
    affected_memory_ids: list[int] = Field(default_factory=list)
    extractor: ExtractorKind = "rules"
    extracted_fact: Optional[dict[str, Any]] = None
    previous_value: Optional[str] = None
    previous_source: Optional[str] = None
    contradiction_detected: bool = False
    system_confidence: Optional[float] = None
    asserted_by: Optional[str] = None
    override_reason: Optional[str] = None
    force_replace: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConflictCase(BaseModel):
    """Open or resolved conflict linking two competing MemoryRecords."""

    id: Optional[int] = None
    entity_id: int
    entity_name: Optional[str] = None
    attribute: str
    scope: str
    memory_id_a: int
    memory_id_b: int
    status: ConflictStatus = "open"
    resolution: Optional[str] = None
    resolved_at: Optional[str] = None
