"""End-to-end MemoryMesh ingestion pipeline orchestrator."""

import json
import logging
import re
import sqlite3
from typing import Any, Optional

from memorymesh._compat import parse_date

from memorymesh.adapters import LogLineOutcome, from_csv, from_json_config, from_log_line, from_text, parse_log_lines
from memorymesh.config import (
    MANUAL_OVERRIDE_SOURCE,
    PLAN_MAX_CONFIDENCE,
    is_multi_valued,
    normalize_attribute,
)
from memorymesh.conflicts import create_conflict_case
from memorymesh.contradiction_engine import decide, normalize_value
from memorymesh.db import (
    add_dependency,
    close_memory,
    get_candidate_memories,
    get_historical_memories,
    get_memory_by_id,
    insert_memory,
    now_iso,
    update_memory_fields,
)
from memorymesh.entities import (
    find_entity_id,
    normalize_entity_name,
    resolve_entity_with_details,
)
from memorymesh.extractor import infer_entity_type
from memorymesh.graph import check_compatibility_warnings, impact_of_change
from memorymesh.models import Decision, EntityType, Fact, MemoryRecord
from memorymesh.provenance import get_source_trust, log_decision, merge_provenance

logger = logging.getLogger(__name__)

_BARE_ENV_ENTITIES = {"staging", "prod", "production", "dev"}


def _resolve_contextual_entity(
    conn: sqlite3.Connection,
    fact: Fact,
) -> tuple[int, dict[str, Any]]:
    """Resolve entity ID, binding bare scope subjects (e.g. 'Staging') to contextual entity if present."""
    assert fact.entity is not None
    assert fact.attribute is not None

    if fact.entity.strip().lower() in _BARE_ENV_ENTITIES and fact.scope != "global":
        explicit_id = find_entity_id(conn, fact.entity)
        if explicit_id is None:
            row = conn.execute(
                """
                SELECT e.id, e.canonical_name
                FROM memories m
                JOIN entities e ON m.entity_id = e.id
                WHERE m.attribute = ? AND m.status = 'current' AND m.scope = 'global'
                  AND e.merged_into IS NULL
                ORDER BY m.valid_from DESC, m.id DESC
                LIMIT 1
                """,
                (fact.attribute,),
            ).fetchone()
            if row is not None:
                fact.entity = row["canonical_name"]
                cid = int(row["id"])
                return cid, {
                    "input_name": fact.entity,
                    "normalized_name": normalize_entity_name(fact.entity),
                    "matched_entity": row["canonical_name"],
                    "matched_entity_id": cid,
                    "matched_alias": normalize_entity_name(fact.entity),
                    "method": "exact",
                    "similarity_score": 1.0,
                    "suggested_entity": None,
                }

    return resolve_entity_with_details(conn, fact.entity, entity_type=fact.entity_type, commit=False)


def _check_idempotent_replay(
    conn: sqlite3.Connection,
    input_text: str,
    timestamp: str,
    source: str,
) -> Optional[Decision]:
    """Return previously recorded Decision if the exact same input+source+timestamp was already processed."""
    rows = conn.execute(
        """
        SELECT dl.*
        FROM decision_log dl
        LEFT JOIN memories m ON dl.memory_id = m.id
        WHERE dl.input_text = ? AND dl.timestamp = ?
          AND (m.source = ? OR dl.memory_id IS NULL)
        ORDER BY dl.id DESC LIMIT 1
        """,
        (input_text, timestamp, source),
    ).fetchall()
    if not rows:
        return None
    row = rows[0]
    return Decision(
        action=row["action"],
        rule_id=row["rule_id"],
        reason=f"[Idempotent replay] {row['reason']}",
        memory_id=row["memory_id"],
        affected_memory_ids=json.loads(row["affected_memory_ids"] or "[]"),
        extractor=row["extractor"],
        warnings=json.loads(row["warnings_json"] or "[]"),
        metadata=json.loads(row["metadata_json"] or "{}"),
    )


def _apply_decision_in_tx(
    conn: sqlite3.Connection,
    fact: Fact,
    entity_id: Optional[int],
    decision: Decision,
) -> Decision:
    """Persist memory updates, provenance, dependencies, conflicts, and decision_log atomically."""
    recorded_at = now_iso()
    fact_ts = fact.timestamp or recorded_at
    source = fact.source or "engineer_note"
    trust = get_source_trust(source)
    attr = fact.attribute or ""
    val = fact.value or ""
    val_norm = normalize_value(val)
    scope = (fact.scope or "global").strip().lower()
    raw_text = fact.raw_text or f"{fact.entity} {attr}={val}"

    created_memory_id: Optional[int] = None
    affected_ids = list(decision.affected_memory_ids)
    timeline_rule = str((decision.metadata or {}).get("timeline_rule") or decision.rule_id)

    # Record dependency edge for dependency facts when accepted
    if (
        entity_id is not None
        and attr == "depends_on"
        and decision.action in ("ADD", "COEXIST", "MODIFY", "REPLACE")
    ):
        pre_target_id = (decision.metadata or {}).get("dependency_target_entity_id")
        if pre_target_id is not None:
            target_id = int(pre_target_id)
        else:
            target_id, target_trace = resolve_entity_with_details(
                conn,
                val,
                entity_type=infer_entity_type(val),
                commit=False,
            )
            decision.metadata = dict(decision.metadata or {})
            decision.metadata["target_entity_resolution"] = target_trace
        if target_id != entity_id:
            add_dependency(
                conn,
                from_entity_id=entity_id,
                to_entity_id=target_id,
                relation=fact.relation or "depends_on",
                valid_from=fact_ts,
                source=source,
                compatibility_note=fact.compatibility_note,
                commit=False,
            )

    final_status = "rejected"
    if decision.action == "ADD" and timeline_rule == "R4" and entity_id is not None:
        # Historical backfill between two existing records
        next_rec = (
            get_memory_by_id(conn, decision.target_memory_id)
            if decision.target_memory_id is not None
            else None
        )
        valid_to = next_rec.valid_from if next_rec else None
        final_status = "historical"
        created_memory_id = insert_memory(
            conn,
            MemoryRecord(
                entity_id=entity_id,
                attribute=attr,
                value=val,
                value_normalized=val_norm,
                scope=scope,
                valid_from=fact_ts,
                valid_to=valid_to,
                recorded_at=recorded_at,
                status="historical",
                confidence=fact.confidence,
                system_confidence=fact.system_confidence,
                asserted_by=fact.asserted_by,
                source=source,
                source_trust=trust,
                extractor=fact.extractor,
                raw_text=raw_text,
            ),
            commit=False,
        )

    elif decision.action in ("ADD", "COEXIST") and entity_id is not None:
        final_status = "current"
        created_memory_id = insert_memory(
            conn,
            MemoryRecord(
                entity_id=entity_id,
                attribute=attr,
                value=val,
                value_normalized=val_norm,
                scope=scope,
                valid_from=fact_ts,
                valid_to=None,
                recorded_at=recorded_at,
                status="current",
                confidence=fact.confidence,
                system_confidence=fact.system_confidence,
                asserted_by=fact.asserted_by,
                source=source,
                source_trust=trust,
                extractor=fact.extractor,
                raw_text=raw_text,
            ),
            commit=False,
        )

    elif decision.action == "PLAN" and entity_id is not None:
        final_status = "plan"
        created_memory_id = insert_memory(
            conn,
            MemoryRecord(
                entity_id=entity_id,
                attribute=attr,
                value=val,
                value_normalized=val_norm,
                scope=scope,
                valid_from=fact_ts,
                valid_to=None,
                recorded_at=recorded_at,
                status="plan",
                confidence=min(fact.confidence, PLAN_MAX_CONFIDENCE),
                system_confidence=fact.system_confidence,
                asserted_by=fact.asserted_by,
                source=source,
                source_trust=trust,
                extractor=fact.extractor,
                raw_text=raw_text,
            ),
            commit=False,
        )

    elif decision.action in ("REPLACE", "MODIFY") and entity_id is not None:
        final_status = "current"
        old_rec = (
            get_memory_by_id(conn, decision.target_memory_id)
            if decision.target_memory_id is not None
            else None
        )
        if decision.close_old and decision.target_memory_id is not None:
            close_memory(
                conn,
                decision.target_memory_id,
                valid_to=fact_ts,
                status="historical",
                commit=False,
            )
        created_memory_id = insert_memory(
            conn,
            MemoryRecord(
                entity_id=entity_id,
                attribute=attr,
                value=val,
                value_normalized=val_norm,
                scope=scope,
                valid_from=fact_ts,
                valid_to=None,
                recorded_at=recorded_at,
                status="current",
                confidence=fact.confidence,
                system_confidence=fact.system_confidence,
                asserted_by=fact.asserted_by,
                source=source,
                source_trust=trust,
                extractor=fact.extractor,
                supersedes_id=decision.target_memory_id,
                raw_text=raw_text,
            ),
            commit=False,
        )
        if decision.action == "REPLACE" and fact.entity:
            if fact.is_manual_override and fact.force_replace:
                dependents = impact_of_change(conn, fact.entity)
                if dependents:
                    decision.warnings.append(
                        f"Replacing this memory may affect {len(dependents)} dependent record"
                        f"{'s' if len(dependents) != 1 else ''} connected to {fact.entity}: {', '.join(dependents)}."
                    )
            for w in check_compatibility_warnings(
                conn,
                entity=fact.entity,
                attribute=attr,
                old_value=old_rec.value if old_rec else None,
                new_value=val,
                action="REPLACE",
            ):
                if w not in decision.warnings:
                    decision.warnings.append(w)

    elif decision.action == "FLAG_CONFLICT" and entity_id is not None:
        final_status = "conflict"
        old_rec = (
            get_memory_by_id(conn, decision.target_memory_id)
            if decision.target_memory_id is not None
            else None
        )
        if decision.target_memory_id is not None:
            update_memory_fields(conn, decision.target_memory_id, commit=False, status="conflict")
        created_memory_id = insert_memory(
            conn,
            MemoryRecord(
                entity_id=entity_id,
                attribute=attr,
                value=val,
                value_normalized=val_norm,
                scope=scope,
                valid_from=fact_ts,
                valid_to=None,
                recorded_at=recorded_at,
                status="conflict",
                confidence=fact.confidence,
                system_confidence=fact.system_confidence,
                asserted_by=fact.asserted_by,
                source=source,
                source_trust=trust,
                extractor=fact.extractor,
                raw_text=raw_text,
            ),
            commit=False,
        )
        if decision.target_memory_id is not None:
            create_conflict_case(
                conn,
                entity_id=entity_id,
                attribute=attr,
                scope=scope,
                memory_id_a=decision.target_memory_id,
                memory_id_b=created_memory_id,
                commit=False,
            )
        if fact.entity:
            decision.warnings.extend(
                check_compatibility_warnings(
                    conn,
                    entity=fact.entity,
                    attribute=attr,
                    old_value=old_rec.value if old_rec else None,
                    new_value=val,
                    action="FLAG_CONFLICT",
                )
            )

    elif decision.action == "REJECT":
        if timeline_rule == "R3" and decision.target_memory_id is not None:
            target = get_memory_by_id(conn, decision.target_memory_id)
            if target is not None:
                merge_provenance(
                    conn,
                    memory_id=target.id,  # type: ignore[arg-type]
                    source=source,
                    source_trust=trust,
                    timestamp=fact_ts,
                    raw_text=raw_text,
                    current_confidence=target.confidence,
                    existing_trust=target.source_trust,
                    commit=False,
                )
                final_status = target.status
            created_memory_id = decision.target_memory_id
        elif decision.rule_id not in ("R0", "MANUAL_INVALID", "SECURITY_REJECT") and entity_id is not None:
            final_status = "rejected"
            created_memory_id = insert_memory(
                conn,
                MemoryRecord(
                    entity_id=entity_id,
                    attribute=attr,
                    value=val,
                    value_normalized=val_norm,
                    scope=scope,
                    valid_from=fact_ts,
                    valid_to=fact_ts,
                    recorded_at=recorded_at,
                    status="rejected",
                    confidence=fact.confidence,
                    system_confidence=fact.system_confidence,
                    asserted_by=fact.asserted_by,
                    source=source,
                    source_trust=trust,
                    extractor=fact.extractor,
                    raw_text=raw_text,
                ),
                commit=False,
            )

    if created_memory_id is not None and created_memory_id not in affected_ids:
        affected_ids.insert(0, created_memory_id)

    decision.memory_id = created_memory_id
    decision.affected_memory_ids = affected_ids
    decision.extracted_fact = {
        "entity": fact.entity,
        "entity_type": fact.entity_type,
        "attribute": attr or fact.attribute,
        "value": val or fact.value,
        "scope": scope,
        "confidence": fact.confidence,
        "system_confidence": fact.system_confidence,
        "asserted_by": fact.asserted_by,
        "hedged": fact.hedged,
        "timestamp": fact_ts,
        "source": source,
    }
    if decision.target_memory_id is not None:
        prev_mem = get_memory_by_id(conn, decision.target_memory_id)
        if prev_mem is not None:
            decision.previous_value = prev_mem.value
            decision.previous_source = prev_mem.source
    decision.contradiction_detected = decision.action in ("REPLACE", "FLAG_CONFLICT") or (
        decision.action == "REJECT"
        and (decision.rule_id in ("R4", "R10", "R11") or timeline_rule in ("R4", "R10", "R11"))
    )

    audit_metadata = dict(decision.metadata or {})
    audit_metadata.setdefault("source", source)
    if fact.is_manual_override:
        audit_metadata.update(
            {
                "decision_type": "manual_override",
                "manual_action": decision.action,
                "new_memory_id": created_memory_id,
                "superseded_memory_id": decision.target_memory_id if decision.close_old else None,
                "entity": fact.entity,
                "attribute": attr or fact.attribute,
                "previous_value": decision.previous_value,
                "new_value": val or fact.value,
                "effective_date": fact_ts,
                "asserted_by": fact.asserted_by,
                "override_reason": fact.override_reason,
                "source_trust": trust,
                "system_confidence": fact.system_confidence,
                "final_confidence": fact.confidence,
                "force_replace": fact.force_replace,
                "dependency_warnings": list(decision.warnings),
                "final_status": final_status,
                "operation_timestamp": recorded_at,
            }
        )
        decision.metadata = audit_metadata

    decision.decision_id = log_decision(
        conn,
        timestamp=fact_ts,
        input_text=raw_text,
        action=decision.action,
        rule_id=decision.rule_id,
        reason=decision.reason,
        memory_id=created_memory_id,
        affected_memory_ids=affected_ids,
        extractor=decision.extractor,
        warnings=decision.warnings,
        metadata=audit_metadata,
        commit=False,
    )
    return decision


def _build_log_batch_summary(
    outcomes: list[LogLineOutcome],
    decisions: list[Decision],
) -> tuple[str, dict[str, Any]]:
    action_counts: dict[str, int] = {}
    stored_count = 0
    for dec in decisions:
        if dec.action in ("ADD", "REPLACE", "MODIFY", "COEXIST", "PLAN", "FLAG_CONFLICT"):
            stored_count += 1
            action_counts[dec.action] = action_counts.get(dec.action, 0) + 1
    skipped_count = sum(1 for o in outcomes if o.status == "skipped")
    no_fact_count = sum(1 for o in outcomes if o.status == "no_fact")
    error_outcomes = [o for o in outcomes if o.status == "error"]

    action_detail = ", ".join(f"{cnt} {act}" for act, cnt in action_counts.items())
    parts = [f"{len(outcomes)} line{'s' if len(outcomes) != 1 else ''} processed:"]
    parts.append(f"  {stored_count} stored ({action_detail})" if action_detail else f"  {stored_count} stored")
    if no_fact_count:
        parts.append(f"  {no_fact_count} skipped (no extractable fact)")
    if skipped_count:
        parts.append(f"  {skipped_count} ignored (DEBUG filtered)")
    if error_outcomes:
        err_preview = "; ".join(o.error_message or f"Line {o.line_number}" for o in error_outcomes)
        parts.append(f"  {len(error_outcomes)} failed validation ({err_preview})")

    counts = {
        "total_lines": len(outcomes),
        "stored": stored_count,
        "no_fact": no_fact_count,
        "skipped_debug": skipped_count,
        "errors": len(error_outcomes),
        "actions": action_counts,
    }
    return "\n".join(parts), counts


def _ingest_log_batch(
    conn: sqlite3.Connection,
    raw_str: str,
    source: str,
    timestamp: str,
    use_llm: bool,
) -> list[Decision]:
    """Process single or multi-line deployment/application logs line by line cleanly."""
    try:
        outcomes = parse_log_lines(
            raw_str,
            source=source,
            fallback_timestamp=timestamp,
            use_llm=use_llm,
        )
    except Exception as exc:  # noqa: BLE001
        is_security = "manual_override" in str(exc).lower()
        err_decision = Decision(
            action="REJECT",
            rule_id="SECURITY_REJECT" if is_security else "INPUT_ERROR",
            reason=str(exc) if is_security else f"Malformed log input: {exc}",
            extractor="rules",
        )
        err_decision.decision_id = log_decision(
            conn,
            timestamp=timestamp,
            input_text=raw_str,
            action=err_decision.action,
            rule_id=err_decision.rule_id,
            reason=err_decision.reason,
            extractor=err_decision.extractor,
            metadata={"source": source, "input_type": "log"},
        )
        return [err_decision]

    decisions: list[Decision] = []
    trust = get_source_trust(source)
    try:
        conn.execute("BEGIN")
        for outcome in outcomes:
            line_ts = outcome.timestamp or timestamp

            if outcome.status == "error":
                err_msg = outcome.error_message or f"Line {outcome.line_number}: Invalid log line"
                err_meta: dict[str, Any] = {
                    "input_type": "log",
                    "source": source,
                    "line_number": outcome.line_number,
                    "log_status": "error",
                }
                err_dec = Decision(
                    action="REJECT",
                    rule_id="INPUT_ERROR",
                    reason=err_msg,
                    extractor=outcome.extractor,
                    metadata=err_meta,
                )
                err_dec.decision_id = log_decision(
                    conn,
                    timestamp=timestamp,
                    input_text=outcome.raw_line,
                    action=err_dec.action,
                    rule_id=err_dec.rule_id,
                    reason=err_dec.reason,
                    extractor=err_dec.extractor,
                    metadata=err_meta,
                    commit=False,
                )
                decisions.append(err_dec)
                continue

            if outcome.status in ("skipped", "no_fact"):
                replay = _check_idempotent_replay(conn, outcome.raw_line, line_ts, source)
                if replay is not None:
                    decisions.append(replay)
                    continue

                empty_fact = Fact(
                    entity=None,
                    attribute=None,
                    value=None,
                    scope="global",
                    timestamp=line_ts,
                    hedged=False,
                    confidence=0.0,
                    source=source,
                    raw_text=outcome.raw_line,
                    extractor=outcome.extractor,
                )
                dec = decide(empty_fact, [])
                note = outcome.note or (
                    f"Line {outcome.line_number}: Skipped DEBUG log line"
                    if outcome.status == "skipped"
                    else "No fact in log message"
                )
                dec.reason = f"{note} (Timestamp taken from log line)"
                dec.metadata = {
                    **(dec.metadata or {}),
                    "input_type": "log",
                    "line_number": outcome.line_number,
                    "log_status": outcome.status,
                    "log_level": outcome.level,
                    "timestamp_source": "Timestamp taken from log line",
                }
                decisions.append(_apply_decision_in_tx(conn, empty_fact, None, dec))
                continue

            # outcome.status == "fact"
            replay = _check_idempotent_replay(conn, outcome.raw_line, line_ts, source)
            if replay is not None:
                decisions.append(replay)
                continue

            for fact in outcome.facts:
                if (
                    (fact.source or "").strip().lower() == MANUAL_OVERRIDE_SOURCE
                    or fact.extractor == "manual"
                    or fact.is_manual_override
                ):
                    raise ValueError("Automated extraction attempted to produce a manual_override record.")

                fact.source = source
                fact.is_manual_override = False
                fact.timestamp = fact.timestamp or line_ts
                fact.raw_text = outcome.raw_line
                if fact.attribute:
                    fact.attribute = normalize_attribute(fact.attribute)

                if (
                    not fact.entity
                    or not fact.attribute
                    or not fact.value
                    or fact.entity.strip().lower() == "unknown"
                ):
                    dec = decide(fact, [])
                    dec.reason = f"{outcome.note or 'No fact in log message'} (Timestamp taken from log line)"
                    dec.metadata = {
                        **(dec.metadata or {}),
                        "input_type": "log",
                        "line_number": outcome.line_number,
                        "log_status": "no_fact",
                        "log_level": outcome.level,
                        "timestamp_source": "Timestamp taken from log line",
                    }
                    decisions.append(_apply_decision_in_tx(conn, fact, None, dec))
                    continue

                entity_id, entity_trace = _resolve_contextual_entity(conn, fact)
                candidates = get_candidate_memories(conn, entity_id=entity_id, attribute=fact.attribute)
                historical = get_historical_memories(
                    conn,
                    entity_id=entity_id,
                    attribute=fact.attribute,
                    scope=(fact.scope or "global").lower(),
                )

                old_mismatch_warning: Optional[str] = None
                if outcome.old_value:
                    cur_scope = (fact.scope or "global").lower()
                    cur_candidates = [
                        c
                        for c in candidates
                        if c.status == "current" and (c.scope or "global").lower() == cur_scope
                    ]
                    if cur_candidates:
                        old_norm = normalize_value(outcome.old_value.lstrip("vV") if outcome.old_value[:1].lower() == "v" and outcome.old_value[1:2].isdigit() else outcome.old_value)
                        if all(c.value_normalized != old_norm for c in cur_candidates):
                            old_mismatch_warning = (
                                f"Log states old value {outcome.old_value}, but memory had {cur_candidates[0].value}"
                            )

                dec = decide(fact, candidates, source_trust=trust, historical_records=historical)
                if old_mismatch_warning and old_mismatch_warning not in dec.warnings:
                    dec.warnings.append(old_mismatch_warning)
                if "Timestamp taken from log line" not in dec.reason:
                    dec.reason = f"{dec.reason} (Timestamp taken from log line)"

                dec.metadata = {
                    **(dec.metadata or {}),
                    "input_type": "log",
                    "line_number": outcome.line_number,
                    "log_level": outcome.level,
                    "log_status": "fact",
                    "timestamp_source": "Timestamp taken from log line",
                    "entity_resolution": entity_trace,
                }
                if outcome.old_value:
                    dec.metadata["stated_old_value"] = outcome.old_value

                decisions.append(_apply_decision_in_tx(conn, fact, entity_id, dec))

        summary_text, summary_counts = _build_log_batch_summary(outcomes, decisions)
        if decisions:
            decisions[0].metadata = {
                **(decisions[0].metadata or {}),
                "log_summary": summary_text,
                "log_summary_counts": summary_counts,
                "log_batch_total_lines": len(outcomes),
            }
            if decisions[0].decision_id is not None:
                conn.execute(
                    "UPDATE decision_log SET metadata_json = ? WHERE id = ?",
                    (json.dumps(decisions[0].metadata, default=str), decisions[0].decision_id),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return decisions


def ingest(
    conn: sqlite3.Connection,
    raw_input: str | dict[str, Any],
    source: str,
    timestamp: str,
    input_type: str = "text",
    use_llm: bool = True,
) -> list[Decision]:
    """Ingest raw input, extract facts, decide actions, and commit transactionally."""
    raw_str = json.dumps(raw_input) if isinstance(raw_input, dict) else str(raw_input)
    err_extractor = "structured" if input_type in ("json", "csv") else "rules"

    # Security rule: automated ingestion may never impersonate manual_override
    if (source or "").strip().lower() == MANUAL_OVERRIDE_SOURCE:
        sec_decision = Decision(
            action="REJECT",
            rule_id="SECURITY_REJECT",
            reason="Automated ingestion cannot impersonate 'manual_override'. Use the dedicated Manual Entry workflow.",
            extractor=err_extractor,
        )
        sec_decision.decision_id = log_decision(
            conn,
            timestamp=now_iso(),
            input_text=raw_str,
            action=sec_decision.action,
            rule_id=sec_decision.rule_id,
            reason=sec_decision.reason,
            extractor=sec_decision.extractor,
            metadata={"security_blocked_source": source},
        )
        return [sec_decision]

    try:
        parse_date(timestamp)
    except (ValueError, TypeError) as exc:
        err_decision = Decision(
            action="REJECT",
            rule_id="INPUT_ERROR",
            reason=f"Malformed timestamp '{timestamp}': {exc}",
            extractor=err_extractor,
        )
        err_decision.decision_id = log_decision(
            conn,
            timestamp=now_iso(),
            input_text=raw_str,
            action=err_decision.action,
            rule_id=err_decision.rule_id,
            reason=err_decision.reason,
            extractor=err_decision.extractor,
            metadata={"source": source, "input_type": input_type},
        )
        return [err_decision]

    if input_type == "log" and not isinstance(raw_input, dict):
        return _ingest_log_batch(
            conn=conn,
            raw_str=raw_str,
            source=source,
            timestamp=timestamp,
            use_llm=use_llm,
        )

    try:
        if input_type == "json" or isinstance(raw_input, dict):
            facts = from_json_config(raw_input, source=source, timestamp=timestamp)
        elif input_type == "csv":
            facts = from_csv(raw_str, source=source, timestamp=timestamp)
        elif input_type == "log":
            facts = from_log_line(raw_str, source=source, fallback_timestamp=timestamp, use_llm=use_llm)
        elif input_type == "text":
            facts = from_text(raw_str, source=source, timestamp=timestamp, use_llm=use_llm)
        else:
            raise ValueError(
                f"Unsupported input format '{input_type}'. Supported formats: text, log, json, csv."
            )
    except Exception as exc:  # noqa: BLE001
        is_security = "manual_override" in str(exc).lower()
        err_decision = Decision(
            action="REJECT",
            rule_id="SECURITY_REJECT" if is_security else "INPUT_ERROR",
            reason=(
                str(exc)
                if is_security
                else f"Malformed {input_type} input: {exc}"
            ),
            extractor=err_extractor,
        )
        err_decision.decision_id = log_decision(
            conn,
            timestamp=timestamp,
            input_text=raw_str,
            action=err_decision.action,
            rule_id=err_decision.rule_id,
            reason=err_decision.reason,
            extractor=err_decision.extractor,
            metadata={"source": source, "input_type": input_type},
        )
        return [err_decision]

    if not facts:
        facts = [Fact(entity=None, attribute=None, value=None, timestamp=timestamp, source=source, raw_text=raw_str)]

    # Exact replay idempotency check (for single-fact or structured inputs)
    if len(facts) == 1:
        replay = _check_idempotent_replay(conn, raw_str, facts[0].timestamp or timestamp, source)
        if replay is not None:
            return [replay]

    decisions: list[Decision] = []
    try:
        conn.execute("BEGIN")
        for fact in facts:
            if (fact.source or "").strip().lower() == MANUAL_OVERRIDE_SOURCE or fact.extractor == "manual" or fact.is_manual_override:
                raise ValueError("Automated extraction attempted to produce a manual_override record.")

            fact.source = source
            fact.is_manual_override = False
            fact.timestamp = fact.timestamp or timestamp
            fact.raw_text = fact.raw_text or raw_str
            if fact.attribute:
                fact.attribute = normalize_attribute(fact.attribute)

            # R0 guard: never create "Unknown" or junk entity rows
            if (
                not fact.entity
                or not fact.attribute
                or not fact.value
                or fact.entity.strip().lower() == "unknown"
            ):
                dec = decide(fact, [])
                if fact.compatibility_note:
                    dec.reason = fact.compatibility_note
                dec.metadata = dict(dec.metadata or {})
                dec.metadata["input_type"] = input_type
                decisions.append(_apply_decision_in_tx(conn, fact, None, dec))
                continue

            # Self-dependency guard BEFORE resolving or creating entities when names are literally identical
            if fact.attribute == "depends_on":
                from_clean = re.sub(r"\s+", " ", fact.entity.strip())
                to_clean = re.sub(r"\s+", " ", fact.value.strip())
                if from_clean.lower() == to_clean.lower():
                    self_dec = Decision(
                        action="REJECT",
                        rule_id="R0",
                        reason=f"self-dependency ignored: '{from_clean}' cannot depend on itself.",
                        extractor=fact.extractor,
                        metadata={
                            "input_type": input_type,
                            "self_dependency": True,
                            "entity_resolution": {
                                "input_name": from_clean,
                                "normalized_name": normalize_entity_name(from_clean),
                                "matched_entity": "rejected_self_loop",
                                "method": "new",
                                "similarity_score": 1.0,
                            },
                        },
                    )
                    decisions.append(_apply_decision_in_tx(conn, fact, None, self_dec))
                    continue

            entity_id, entity_trace = _resolve_contextual_entity(conn, fact)
            resolutions_list: list[dict[str, Any]] = [entity_trace]
            target_entity_id: Optional[int] = None

            if fact.attribute == "depends_on":
                to_clean = re.sub(r"\s+", " ", fact.value.strip())
                target_entity_id, target_trace = resolve_entity_with_details(
                    conn,
                    to_clean,
                    entity_type=infer_entity_type(to_clean),
                    commit=False,
                )
                resolutions_list.append(target_trace)
                if target_entity_id == entity_id:
                    matched_canonical = str(entity_trace.get("matched_entity") or fact.entity)
                    matched_alias = str(
                        target_trace.get("matched_alias")
                        or entity_trace.get("matched_alias")
                        or normalize_entity_name(to_clean)
                    )
                    warn_msg = (
                        f"Both '{fact.entity}' and '{fact.value}' resolved to canonical entity "
                        f"'{matched_canonical}' via matched alias '{matched_alias}'; "
                        "self-dependency edge was ignored."
                    )
                    alias_self_dec = Decision(
                        action="REJECT",
                        rule_id="R0",
                        reason=(
                            f"self-dependency ignored: '{fact.entity}' and '{fact.value}' "
                            f"resolved to the same entity '{matched_canonical}' (matched alias: '{matched_alias}')."
                        ),
                        warnings=[warn_msg],
                        extractor=fact.extractor,
                        metadata={
                            "input_type": input_type,
                            "self_dependency": True,
                            "matched_alias": matched_alias,
                            "entity_resolution": entity_trace,
                            "target_entity_resolution": target_trace,
                            "entity_resolutions": resolutions_list,
                        },
                    )
                    decisions.append(_apply_decision_in_tx(conn, fact, None, alias_self_dec))
                    continue

            candidates = get_candidate_memories(conn, entity_id=entity_id, attribute=fact.attribute)
            historical = get_historical_memories(
                conn,
                entity_id=entity_id,
                attribute=fact.attribute,
                scope=(fact.scope or "global").lower(),
            )
            trust = get_source_trust(source)
            dec = decide(fact, candidates, source_trust=trust, historical_records=historical)
            dec.metadata = dict(dec.metadata or {})
            dec.metadata["input_type"] = input_type
            dec.metadata["entity_resolution"] = entity_trace
            if fact.attribute == "depends_on" and target_entity_id is not None:
                dec.metadata["dependency_target_entity_id"] = target_entity_id
                dec.metadata["target_entity_resolution"] = resolutions_list[1]
                dec.metadata["entity_resolutions"] = resolutions_list
            decisions.append(_apply_decision_in_tx(conn, fact, entity_id, dec))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return decisions


def manual_override(
    conn: sqlite3.Connection,
    entity: str,
    attribute: str,
    value: str,
    scope: str = "global",
    timestamp: Optional[str] = None,
    asserted_by: str = "",
    reason: str = "",
    force_replace: bool = False,
    system_confidence: Optional[float] = None,
    original_decision_id: Optional[int] = None,
    original_memory_id: Optional[int] = None,
    entity_type: Optional[EntityType] = None,
) -> Decision:
    """Apply a validated human-asserted manual entry or override transactionally."""
    cleaned_entity = (entity or "").strip()
    cleaned_attr = normalize_attribute(attribute)
    cleaned_value = (value or "").strip()
    cleaned_scope = (scope or "global").strip().lower() or "global"
    cleaned_asserted_by = (asserted_by or "").strip()
    cleaned_reason = (reason or "").strip()

    if not cleaned_entity or cleaned_entity.lower() == "unknown":
        raise ValueError("A valid entity name is required for manual entry.")
    if not cleaned_attr:
        raise ValueError("A valid attribute is required for manual entry.")
    if not cleaned_value:
        raise ValueError("A non-empty value is required for manual entry.")
    if not cleaned_asserted_by:
        raise ValueError("'Asserted By' (human identity) is required for manual override.")
    if not cleaned_reason:
        raise ValueError("'Reason for Override' is mandatory for manual override.")

    ts = (timestamp or "").strip() or now_iso()
    try:
        parse_date(ts)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Malformed effective timestamp '{ts}': {exc}") from exc

    preserved_sys_conf: Optional[float] = None
    if system_confidence is not None:
        preserved_sys_conf = float(system_confidence)
        if not (0.0 <= preserved_sys_conf <= 1.0):
            raise ValueError("system_confidence must be between 0.0 and 1.0.")

    fact = Fact(
        entity=cleaned_entity,
        entity_type=entity_type or infer_entity_type(cleaned_entity),
        attribute=cleaned_attr,
        value=cleaned_value,
        scope=cleaned_scope,
        timestamp=ts,
        hedged=False,
        confidence=1.0,
        system_confidence=preserved_sys_conf,
        asserted_by=cleaned_asserted_by,
        override_reason=cleaned_reason,
        is_manual_override=True,
        force_replace=bool(force_replace),
        source=MANUAL_OVERRIDE_SOURCE,
        raw_text=f"[Manual Override by {cleaned_asserted_by}] {cleaned_entity} {cleaned_attr}={cleaned_value} ({cleaned_scope}): {cleaned_reason}",
        extractor="manual",
    )

    try:
        conn.execute("BEGIN")
        entity_id, entity_trace = resolve_entity_with_details(
            conn,
            cleaned_entity,
            entity_type=fact.entity_type,
            commit=False,
        )
        candidates = get_candidate_memories(conn, entity_id=entity_id, attribute=cleaned_attr)
        historical = get_historical_memories(
            conn,
            entity_id=entity_id,
            attribute=cleaned_attr,
            scope=cleaned_scope,
        )
        dec = decide(
            fact,
            candidates=candidates,
            source_trust=get_source_trust(MANUAL_OVERRIDE_SOURCE),
            historical_records=historical,
        )
        dec.metadata = {
            **(dec.metadata or {}),
            "original_decision_id": original_decision_id,
            "original_memory_id": original_memory_id,
            "entity_resolution": entity_trace,
        }
        applied = _apply_decision_in_tx(conn, fact, entity_id, dec)
        conn.commit()
        return applied
    except Exception:
        conn.rollback()
        raise


def undo_manual_override(
    conn: sqlite3.Connection,
    memory_id: int,
    undone_by: str = "System Administrator",
    reason: str = "Manual override reversed",
    effective_time: Optional[str] = None,
) -> dict[str, Any]:
    """Safely reverse a manual_override memory without deleting history or breaking invariants."""
    actor = (undone_by or "").strip() or "System Administrator"
    undo_reason = (reason or "").strip() or "Manual override reversed"
    undo_ts = (effective_time or "").strip() or now_iso()

    mem = get_memory_by_id(conn, memory_id)
    if mem is None:
        raise ValueError(f"Memory #{memory_id} not found.")
    if mem.source != MANUAL_OVERRIDE_SOURCE and mem.extractor != "manual":
        raise ValueError(f"Memory #{memory_id} is not a manual_override record and cannot be undone.")

    orig_dl = conn.execute(
        "SELECT id FROM decision_log WHERE memory_id = ? AND rule_id = 'MANUAL' ORDER BY id DESC LIMIT 1",
        (memory_id,),
    ).fetchone()
    orig_decision_id = int(orig_dl["id"]) if orig_dl else None

    def _log_blocked_undo(block_reason: str) -> None:
        log_decision(
            conn,
            timestamp=undo_ts,
            input_text=f"Undo override attempted on memory #{memory_id} by {actor}",
            action="REJECT",
            rule_id="UNDO_BLOCKED",
            reason=block_reason,
            memory_id=memory_id,
            affected_memory_ids=[memory_id],
            extractor="manual",
            metadata={
                "decision_type": "undo_blocked",
                "original_override_memory_id": memory_id,
                "original_override_decision_id": orig_decision_id,
                "undone_by": actor,
                "undo_reason": undo_reason,
                "effective_time": undo_ts,
            },
            commit=True,
        )

    # Check if already undone or superseded
    later_superseding = conn.execute(
        "SELECT id, value, valid_from FROM memories WHERE supersedes_id = ? ORDER BY id DESC LIMIT 1",
        (memory_id,),
    ).fetchone()
    if later_superseding is not None:
        msg = (
            f"Undo blocked for memory #{memory_id}: a newer memory #{later_superseding['id']} "
            f"('{later_superseding['value']}', valid_from={later_superseding['valid_from']}) "
            f"already superseded this override."
        )
        _log_blocked_undo(msg)
        raise ValueError(msg)

    if mem.status != "current":
        msg = (
            f"Undo blocked for memory #{memory_id}: current status is '{mem.status}', "
            f"so reversing it now could violate timeline integrity."
        )
        _log_blocked_undo(msg)
        raise ValueError(msg)

    # Check if another current memory exists for single-valued (entity, attribute, scope)
    other_current = conn.execute(
        """
        SELECT id, value FROM memories
        WHERE entity_id = ? AND attribute = ? AND scope = ? AND status = 'current' AND id != ?
        """,
        (mem.entity_id, mem.attribute, mem.scope, memory_id),
    ).fetchall()
    if other_current and not is_multi_valued(mem.attribute):
        msg = (
            f"Undo blocked for memory #{memory_id}: another active memory #{other_current[0]['id']} "
            f"already exists for ({mem.entity_name}, {mem.attribute}, {mem.scope})."
        )
        _log_blocked_undo(msg)
        raise ValueError(msg)

    superseded_mem: Optional[MemoryRecord] = None
    if mem.supersedes_id is not None:
        superseded_mem = get_memory_by_id(conn, mem.supersedes_id)
        if superseded_mem is None or superseded_mem.status == "rejected":
            msg = (
                f"Undo blocked for memory #{memory_id}: superseded memory #{mem.supersedes_id} "
                f"cannot be safely restored."
            )
            _log_blocked_undo(msg)
            raise ValueError(msg)

    try:
        conn.execute("BEGIN")
        # 1. Close manual override memory permanently as historical
        close_memory(conn, memory_id, valid_to=undo_ts, status="historical", commit=False)

        restored_id: Optional[int] = None
        affected = [memory_id]
        if superseded_mem is not None and superseded_mem.id is not None:
            # Verify restoring superseded_mem leaves strictly <= 1 current value for single-valued scope
            remaining_current = conn.execute(
                """
                SELECT COUNT(*) FROM memories
                WHERE entity_id = ? AND attribute = ? AND scope = ? AND status = 'current'
                """,
                (superseded_mem.entity_id, superseded_mem.attribute, superseded_mem.scope),
            ).fetchone()[0]
            if remaining_current > 0 and not is_multi_valued(superseded_mem.attribute):
                raise ValueError(
                    f"Undo blocked: restoring memory #{superseded_mem.id} would violate the single-current-value invariant."
                )
            update_memory_fields(
                conn,
                superseded_mem.id,
                commit=False,
                status="current",
                valid_to=None,
            )
            restored_id = superseded_mem.id
            affected.append(restored_id)

        undo_summary = (
            f"Undid manual override #{memory_id} ('{mem.value}') by {actor}: restored memory #{restored_id} "
            f"('{superseded_mem.value}') as current. Reason: {undo_reason}"
            if superseded_mem is not None
            else f"Undid manual override #{memory_id} ('{mem.value}') by {actor}: closed manual memory as historical (no prior record to restore). Reason: {undo_reason}"
        )

        undo_decision_id = log_decision(
            conn,
            timestamp=undo_ts,
            input_text=f"Undo override #{memory_id} by {actor}: {undo_reason}",
            action="UNDO",
            rule_id="MANUAL_UNDO",
            reason=undo_summary,
            memory_id=restored_id or memory_id,
            affected_memory_ids=affected,
            extractor="manual",
            metadata={
                "decision_type": "undo_override",
                "original_override_memory_id": memory_id,
                "original_override_decision_id": orig_decision_id,
                "restored_memory_id": restored_id,
                "undone_by": actor,
                "undo_reason": undo_reason,
                "effective_time": undo_ts,
                "entity": mem.entity_name,
                "attribute": mem.attribute,
                "previous_value": mem.value,
                "new_value": superseded_mem.value if superseded_mem else None,
            },
            commit=False,
        )
        conn.commit()
        return {
            "ok": True,
            "undone_memory_id": memory_id,
            "restored_memory_id": restored_id,
            "original_override_decision_id": orig_decision_id,
            "undo_decision_id": undo_decision_id,
            "reason": undo_summary,
            "effective_time": undo_ts,
            "undone_by": actor,
        }
    except Exception:
        conn.rollback()
        raise
