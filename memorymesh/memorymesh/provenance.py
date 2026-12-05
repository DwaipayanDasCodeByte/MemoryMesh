"""Provenance tracking: source trust scores, provenance merging, and decision audit logs."""

import json
import logging
import sqlite3
from typing import Optional

from memorymesh.config import (
    DEFAULT_SOURCE_TRUST,
    PROVENANCE_CONFIDENCE_BOOST,
    SOURCE_TRUST,
)
from memorymesh.db import update_memory_fields

logger = logging.getLogger(__name__)


def get_source_trust(source: str) -> float:
    """Return configured source trust score in [0.0, 1.0] for a source label."""
    return SOURCE_TRUST.get(source.strip().lower(), DEFAULT_SOURCE_TRUST)


def merge_provenance(
    conn: sqlite3.Connection,
    memory_id: int,
    source: str,
    source_trust: float,
    timestamp: str,
    raw_text: str,
    current_confidence: float,
    existing_trust: float,
    commit: bool = True,
) -> float:
    """Record corroborating provenance in memory_sources and optionally boost confidence."""
    duplicate_src = conn.execute(
        """
        SELECT id FROM memory_sources
        WHERE memory_id = ? AND source = ? AND timestamp = ? AND raw_text = ?
        """,
        (memory_id, source, timestamp, raw_text),
    ).fetchone()

    if duplicate_src is None:
        conn.execute(
            """
            INSERT INTO memory_sources (memory_id, source, source_trust, timestamp, raw_text)
            VALUES (?, ?, ?, ?, ?)
            """,
            (memory_id, source, source_trust, timestamp, raw_text),
        )

    new_confidence = current_confidence
    if source_trust > existing_trust or duplicate_src is None:
        boost = PROVENANCE_CONFIDENCE_BOOST if source_trust > existing_trust else PROVENANCE_CONFIDENCE_BOOST * 0.5
        new_confidence = round(min(1.0, current_confidence + boost), 4)
        update_memory_fields(conn, memory_id, commit=False, confidence=new_confidence)

    if commit:
        conn.commit()
    return new_confidence


def log_decision(
    conn: sqlite3.Connection,
    timestamp: str,
    input_text: str,
    action: str,
    rule_id: str,
    reason: str,
    memory_id: Optional[int] = None,
    affected_memory_ids: Optional[list[int]] = None,
    extractor: str = "rules",
    warnings: Optional[list[str]] = None,
    metadata: Optional[dict[str, object]] = None,
    commit: bool = True,
) -> int:
    """Persist an auditable decision_log entry with rule ID, reason, and affected memory IDs."""
    cur = conn.execute(
        """
        INSERT INTO decision_log (
            timestamp, input_text, action, rule_id, reason,
            memory_id, affected_memory_ids, extractor, warnings_json, metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            timestamp,
            input_text,
            action,
            rule_id,
            reason,
            memory_id,
            json.dumps(affected_memory_ids or []),
            extractor,
            json.dumps(warnings or []),
            json.dumps(metadata or {}),
        ),
    )
    if commit:
        conn.commit()
    logger.debug("Logged decision %s (%s): %s", action, rule_id, reason)
    return int(cur.lastrowid)
