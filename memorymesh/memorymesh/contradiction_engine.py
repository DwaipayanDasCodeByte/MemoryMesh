"""Deterministic rule-based contradiction engine (R0-R11, no LLM)."""

from datetime import datetime, timezone
from typing import Optional

from memorymesh._compat import parse_date
from memorymesh.config import (
    CONFLICT_TIMESTAMP_TOLERANCE_SECONDS,
    CONFLICT_TRUST_DIFF_THRESHOLD,
    LOWER_TRUST_REJECT_THRESHOLD,
    is_multi_valued,
    normalize_attribute,
)
from memorymesh.models import Decision, Fact, MemoryRecord
from memorymesh.provenance import get_source_trust


def normalize_value(value: str) -> str:
    """Normalize a memory value for duplicate and equality checks."""
    return " ".join(value.strip().lower().split())


def parse_timestamp(ts: str) -> datetime:
    """Parse an ISO/date string into a naive UTC datetime for deterministic ordering."""
    dt = parse_date(ts)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _find_backfill_slot(
    new_ts: datetime,
    new_trust: float,
    historical_records: list[MemoryRecord],
) -> Optional[MemoryRecord]:
    """Return the succeeding record if new_ts falls strictly between two historical records with sufficient trust."""
    if len(historical_records) < 2:
        return None
    ordered = sorted(historical_records, key=lambda r: parse_timestamp(r.valid_from))
    earliest = parse_timestamp(ordered[0].valid_from)
    if new_ts <= earliest:
        return None
    for idx in range(len(ordered) - 1):
        prev_rec = ordered[idx]
        next_rec = ordered[idx + 1]
        prev_ts = parse_timestamp(prev_rec.valid_from)
        next_ts = parse_timestamp(next_rec.valid_from)
        if (
            prev_ts < new_ts < next_ts
            and prev_rec.status == "historical"
            and new_trust >= (prev_rec.source_trust - LOWER_TRUST_REJECT_THRESHOLD)
        ):
            return next_rec
    return None


def _wrap_manual_decision(
    dec: Decision,
    fact: Fact,
    timeline_rule: str,
) -> Decision:
    """Tag a timeline/conflict decision produced for a validated manual override with rule_id='MANUAL'."""
    dec.metadata = {
        **(dec.metadata or {}),
        "timeline_rule": timeline_rule,
        "decision_type": "manual_override",
        "force_replace": fact.force_replace,
    }
    dec.rule_id = "MANUAL"
    dec.extractor = "manual"
    dec.system_confidence = fact.system_confidence
    dec.asserted_by = fact.asserted_by
    dec.override_reason = fact.override_reason
    dec.force_replace = fact.force_replace
    if f"[MANUAL / {timeline_rule}]" not in dec.reason:
        dec.reason = f"[MANUAL / {timeline_rule}] {dec.reason}"
    return dec


def _decide_manual_before_r0(
    new_fact: Fact,
    candidates: list[MemoryRecord],
    historical_records: Optional[list[MemoryRecord]] = None,
) -> Decision:
    """Evaluate validated human manual override BEFORE R0 while preserving timeline & conflict safeguards."""
    if (
        not new_fact.entity
        or not new_fact.attribute
        or not new_fact.value
        or new_fact.entity.strip().lower() == "unknown"
        or not (new_fact.asserted_by and new_fact.asserted_by.strip())
        or not (new_fact.override_reason and new_fact.override_reason.strip())
    ):
        return Decision(
            action="REJECT",
            rule_id="MANUAL_INVALID",
            reason="Manual override rejected: entity, attribute, value, asserted_by, and reason are required.",
            extractor="manual",
            system_confidence=new_fact.system_confidence,
            asserted_by=new_fact.asserted_by,
            override_reason=new_fact.override_reason,
            force_replace=new_fact.force_replace,
        )

    attr = normalize_attribute(new_fact.attribute) or new_fact.attribute
    new_val_norm = normalize_value(new_fact.value)
    new_scope = (new_fact.scope or "global").strip().lower()
    new_ts_str = new_fact.timestamp or ""
    new_ts = parse_timestamp(new_ts_str)
    new_trust = 1.0  # SOURCE_TRUST["manual_override"]

    active = [m for m in candidates if m.status in ("current", "conflict")]
    same_scope = [m for m in active if m.scope.lower() == new_scope]

    if new_fact.force_replace and same_scope:
        # Equal-timestamp trust safeguard: even with force_replace, never silently replace
        # an existing conflicting memory with equal or higher trust at the same effective timestamp.
        for mem in same_scope:
            mem_ts = parse_timestamp(mem.valid_from)
            ts_diff_seconds = abs((new_ts - mem_ts).total_seconds())
            trust_diff = abs(new_trust - mem.source_trust)
            if (
                ts_diff_seconds <= CONFLICT_TIMESTAMP_TOLERANCE_SECONDS
                and (mem.source_trust >= new_trust or trust_diff < CONFLICT_TRUST_DIFF_THRESHOLD)
                and mem.value_normalized != new_val_norm
            ):
                return Decision(
                    action="FLAG_CONFLICT",
                    rule_id="MANUAL",
                    reason=(
                        f"Equal-timestamp trust safeguard prevented automatic replacement between "
                        f"memory #{mem.id} ('{mem.value}', ts={mem.valid_from}, trust={mem.source_trust:.2f}) "
                        f"and manual override '{new_fact.value}' (ts={new_ts_str}, trust={new_trust:.2f})."
                    ),
                    target_memory_id=mem.id,
                    close_old=False,
                    affected_memory_ids=[mem.id] if mem.id is not None else [],
                    extractor="manual",
                    system_confidence=new_fact.system_confidence,
                    asserted_by=new_fact.asserted_by,
                    override_reason=new_fact.override_reason,
                    force_replace=True,
                    metadata={
                        "timeline_rule": "R8",
                        "decision_type": "manual_override",
                        "force_replace": True,
                        "safeguard": "equal_timestamp_trust_conflict",
                    },
                )

        target = same_scope[0]
        if target.value_normalized != new_val_norm:
            return Decision(
                action="REPLACE",
                rule_id="MANUAL",
                reason=(
                    f"[MANUAL / FORCE_REPLACE] Force-replaced memory #{target.id} ('{target.value}', "
                    f"valid_from={target.valid_from}, trust={target.source_trust:.2f}) with human-asserted "
                    f"'{new_fact.value}' (ts={new_ts_str}, asserted_by={new_fact.asserted_by})."
                ),
                target_memory_id=target.id,
                close_old=True,
                affected_memory_ids=[target.id] if target.id is not None else [],
                extractor="manual",
                system_confidence=new_fact.system_confidence,
                asserted_by=new_fact.asserted_by,
                override_reason=new_fact.override_reason,
                force_replace=True,
                metadata={
                    "timeline_rule": "FORCE_REPLACE",
                    "decision_type": "manual_override",
                    "force_replace": True,
                },
            )

    # Continue through normal timeline & conflict-resolution logic (R1, R3-R11)
    # Bypass R0 extraction gating and R2 low-confidence/hedged gating for confirmed manual override.
    manual_normalized_fact = new_fact.model_copy(
        update={
            "hedged": False,
            "confidence": 1.0,
            "source": "manual_override",
            "extractor": "manual",
        }
    )
    timeline_decision = _decide_from_r1(
        manual_normalized_fact,
        candidates=candidates,
        source_trust=new_trust,
        historical_records=historical_records,
    )
    return _wrap_manual_decision(timeline_decision, manual_normalized_fact, timeline_decision.rule_id)


def decide(
    new_fact: Fact,
    candidates: list[MemoryRecord],
    source_trust: Optional[float] = None,
    historical_records: Optional[list[MemoryRecord]] = None,
) -> Decision:
    """Evaluate new_fact against candidate memories using deterministic rules (MANUAL, then R0-R11)."""
    # Security safeguard: automated facts may never impersonate manual_override
    if (
        not new_fact.is_manual_override
        and ((new_fact.source or "").strip().lower() == "manual_override" or new_fact.extractor == "manual")
    ):
        return Decision(
            action="REJECT",
            rule_id="SECURITY_REJECT",
            reason="Automated ingestion cannot impersonate manual_override source or manual extractor.",
            extractor=new_fact.extractor,
        )

    # MANUAL rule: evaluated strictly BEFORE R0 for validated human override requests
    if (
        new_fact.is_manual_override
        and new_fact.extractor == "manual"
        and (new_fact.source or "").strip().lower() == "manual_override"
    ):
        return _decide_manual_before_r0(
            new_fact,
            candidates=candidates,
            historical_records=historical_records,
        )

    # R0: No entity or attribute extracted -> REJECT "no extractable fact"
    if (
        not new_fact.entity
        or not new_fact.attribute
        or not new_fact.value
        or new_fact.entity.strip().lower() == "unknown"
    ):
        return Decision(
            action="REJECT",
            rule_id="R0",
            reason="no extractable fact: missing valid entity, attribute, or value.",
            extractor=new_fact.extractor,
        )

    return _decide_from_r1(
        new_fact,
        candidates=candidates,
        source_trust=source_trust,
        historical_records=historical_records,
    )


def _decide_from_r1(
    new_fact: Fact,
    candidates: list[MemoryRecord],
    source_trust: Optional[float] = None,
    historical_records: Optional[list[MemoryRecord]] = None,
) -> Decision:
    """Core deterministic timeline and conflict-resolution rules (R1-R11)."""
    attr = normalize_attribute(new_fact.attribute) or new_fact.attribute or ""
    new_val_norm = normalize_value(new_fact.value or "")
    new_scope = (new_fact.scope or "global").strip().lower()
    new_ts_str = new_fact.timestamp or ""
    new_ts = parse_timestamp(new_ts_str)
    new_trust = source_trust if source_trust is not None else get_source_trust(new_fact.source or "engineer_note")

    active = [m for m in candidates if m.status in ("current", "conflict")]
    same_scope = [m for m in active if m.scope.lower() == new_scope]
    global_active = [m for m in active if m.scope.lower() == "global"]

    # Check if new fact refines a global memory by adding a narrower scope with the same value
    global_refinement = next(
        (m for m in global_active if m.value_normalized == new_val_norm and new_scope != "global"),
        None,
    )

    # R2: Hedged -> store as PLAN (low confidence), never closes anything
    if new_fact.hedged:
        return Decision(
            action="PLAN",
            rule_id="R2",
            reason=(
                f"Hedged statement for {new_fact.entity}.{attr}='{new_fact.value}' "
                f"(ts={new_ts_str}, trust={new_trust:.2f}); stored as PLAN with low confidence."
            ),
            close_old=False,
            extractor=new_fact.extractor,
        )

    # R1: No existing memory for (entity, attribute, scope), and no current global memory this refines -> ADD
    if not active or (not same_scope and global_refinement is None and not active):
        return Decision(
            action="ADD",
            rule_id="R1",
            reason=(
                f"No existing memory for ({new_fact.entity}, {attr}, scope={new_scope}); "
                f"added '{new_fact.value}' (ts={new_ts_str}, trust={new_trust:.2f})."
            ),
            extractor=new_fact.extractor,
        )

    # R3: Same normalized value in same scope -> REJECT as duplicate + merge provenance
    for mem in same_scope:
        if mem.value_normalized == new_val_norm:
            return Decision(
                action="REJECT",
                rule_id="R3",
                reason=(
                    f"Duplicate value '{new_fact.value}' matches active memory #{mem.id} "
                    f"('{mem.value}', valid_from={mem.valid_from}, trust={mem.source_trust:.2f}); "
                    f"merged provenance from '{new_fact.source}' (trust={new_trust:.2f})."
                ),
                target_memory_id=mem.id,
                affected_memory_ids=[mem.id] if mem.id is not None else [],
                extractor=new_fact.extractor,
            )

    # Pick primary comparison target in same scope (or first active across scopes)
    target = same_scope[0] if same_scope else active[0]
    target_ts = parse_timestamp(target.valid_from)

    # R4: new.timestamp older than existing memory's valid_from (beyond conflict tolerance) -> REJECT or backfill
    if same_scope and (target_ts - new_ts).total_seconds() > CONFLICT_TIMESTAMP_TOLERANCE_SECONDS:
        next_rec = _find_backfill_slot(new_ts, new_trust, historical_records or [])
        if next_rec is not None:
            return Decision(
                action="ADD",
                rule_id="R4",
                reason=(
                    f"Out-of-order historical backfill: '{new_fact.value}' at ts={new_ts_str} "
                    f"(trust={new_trust:.2f}) falls between historical records and precedes "
                    f"memory #{next_rec.id} ('{next_rec.value}', valid_from={next_rec.valid_from}); "
                    f"stored as historical with valid_to={next_rec.valid_from}."
                ),
                target_memory_id=next_rec.id,
                affected_memory_ids=[next_rec.id] if next_rec.id is not None else [],
                extractor=new_fact.extractor,
            )
        return Decision(
            action="REJECT",
            rule_id="R4",
            reason=(
                f"Stale out-of-order fact: '{new_fact.value}' (ts={new_ts_str}, trust={new_trust:.2f}) "
                f"is older than current memory #{target.id} ('{target.value}', valid_from={target.valid_from}, "
                f"trust={target.source_trust:.2f})."
            ),
            target_memory_id=target.id,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R5: Attribute is multi-valued -> COEXIST
    if is_multi_valued(attr):
        return Decision(
            action="COEXIST",
            rule_id="R5",
            reason=(
                f"Attribute '{attr}' is multi-valued; '{new_fact.value}' (ts={new_ts_str}, "
                f"trust={new_trust:.2f}) coexists with existing value '{target.value}'."
            ),
            target_memory_id=target.id,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R7 (cross-scope refinement): same value with narrower scope added onto global memory -> MODIFY
    if global_refinement is not None:
        return Decision(
            action="MODIFY",
            rule_id="R7",
            reason=(
                f"Refined global memory #{global_refinement.id} ('{global_refinement.value}', "
                f"valid_from={global_refinement.valid_from}, trust={global_refinement.source_trust:.2f}) "
                f"with scoped detail '{new_fact.value}' in scope='{new_scope}' (ts={new_ts_str}, trust={new_trust:.2f})."
            ),
            target_memory_id=global_refinement.id,
            close_old=True,
            affected_memory_ids=[global_refinement.id] if global_refinement.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R6: Scope differs from every existing memory (e.g. staging vs global/prod) -> COEXIST
    if not same_scope and active:
        existing_scopes = ", ".join(sorted({m.scope for m in active}))
        return Decision(
            action="COEXIST",
            rule_id="R6",
            reason=(
                f"Scope '{new_scope}' differs from existing scope(s) [{existing_scopes}]; "
                f"'{new_fact.value}' (ts={new_ts_str}, trust={new_trust:.2f}) coexists with '{target.value}'."
            ),
            target_memory_id=target.id,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R7 (same-scope value refinement): new value extends/refines existing value in same scope -> MODIFY
    if target.value_normalized in new_val_norm and len(new_val_norm) > len(target.value_normalized):
        return Decision(
            action="MODIFY",
            rule_id="R7",
            reason=(
                f"Modified memory #{target.id}: '{new_fact.value}' (ts={new_ts_str}, trust={new_trust:.2f}) "
                f"refines '{target.value}' (valid_from={target.valid_from}, trust={target.source_trust:.2f})."
            ),
            target_memory_id=target.id,
            close_old=True,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    ts_diff_seconds = abs((new_ts - target_ts).total_seconds())
    trust_diff = abs(new_trust - target.source_trust)

    # R8: Same timestamp (within tolerance) AND trust diff below threshold AND values differ -> FLAG_CONFLICT
    if (
        ts_diff_seconds <= CONFLICT_TIMESTAMP_TOLERANCE_SECONDS
        and trust_diff < CONFLICT_TRUST_DIFF_THRESHOLD
        and new_val_norm != target.value_normalized
    ):
        return Decision(
            action="FLAG_CONFLICT",
            rule_id="R8",
            reason=(
                f"Conflict flagged between memory #{target.id} ('{target.value}', ts={target.valid_from}, "
                f"trust={target.source_trust:.2f}) and incoming '{new_fact.value}' (ts={new_ts_str}, "
                f"trust={new_trust:.2f}); equal-tier sources disagree at same timestamp."
            ),
            target_memory_id=target.id,
            close_old=False,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R9: Newer fact with trust >= existing (or within override tolerance) -> REPLACE
    if new_ts > target_ts and new_trust >= (target.source_trust - LOWER_TRUST_REJECT_THRESHOLD):
        return Decision(
            action="REPLACE",
            rule_id="R9",
            reason=(
                f"Replaced memory #{target.id} ('{target.value}', valid_from={target.valid_from}, "
                f"trust={target.source_trust:.2f}) with '{new_fact.value}' (ts={new_ts_str}, "
                f"trust={new_trust:.2f}); newer authoritative update."
            ),
            target_memory_id=target.id,
            close_old=True,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R10: Newer fact but source_trust is lower by more than threshold -> REJECT
    if new_ts > target_ts and (target.source_trust - new_trust) > LOWER_TRUST_REJECT_THRESHOLD:
        return Decision(
            action="REJECT",
            rule_id="R10",
            reason=(
                f"lower trust than existing: incoming '{new_fact.value}' from '{new_fact.source}' "
                f"(ts={new_ts_str}, trust={new_trust:.2f}) cannot replace memory #{target.id} "
                f"('{target.value}', valid_from={target.valid_from}, trust={target.source_trust:.2f})."
            ),
            target_memory_id=target.id,
            affected_memory_ids=[target.id] if target.id is not None else [],
            extractor=new_fact.extractor,
        )

    # R11: Otherwise -> REJECT with explanation
    return Decision(
        action="REJECT",
        rule_id="R11",
        reason=(
            f"Rejected '{new_fact.value}' (ts={new_ts_str}, trust={new_trust:.2f}) against "
            f"memory #{target.id} ('{target.value}', valid_from={target.valid_from}, "
            f"trust={target.source_trust:.2f}): does not satisfy replace or conflict criteria."
        ),
        target_memory_id=target.id,
        affected_memory_ids=[target.id] if target.id is not None else [],
        extractor=new_fact.extractor,
    )
