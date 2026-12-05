"""Entity resolution via strict normalization, borderline alias suggestions, and non-destructive merge."""

import difflib
import json
import logging
import re
import sqlite3
from typing import Any, Optional

from memorymesh.config import (
    ENTITY_FUZZY_THRESHOLD,
    ENTITY_SUGGESTION_MAX_SCORE,
    ENTITY_SUGGESTION_MIN_SCORE,
)
from memorymesh.db import add_entity_alias_suggestion, now_iso
from memorymesh.models import EntityType

logger = logging.getLogger(__name__)

_LEADING_ARTICLES = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)

_NON_PLURAL_WORDS = {
    "postgres",
    "redis",
    "status",
    "alias",
    "kubernetes",
    "jenkins",
    "prometheus",
    "nexus",
    "nodejs",
    "express",
    "ingress",
    "egress",
    "process",
    "access",
    "address",
    "success",
    "class",
    "analytics",
    "metrics",
    "ops",
    "devops",
    "secops",
    "sys",
    "linux",
    "macos",
    "windows",
    "https",
    "tls",
    "dns",
    "aws",
    "gcs",
    "k8s",
    "bus",
    "plus",
    "minus",
    "bias",
    "cors",
    "saas",
    "paas",
    "iaas",
    "ios",
}


def _singularize_word(word: str) -> str:
    """Apply conservative English plural->singular normalization to an entity token."""
    if word == "dbs":
        return "db"
    if word in _NON_PLURAL_WORDS or len(word) <= 3:
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "xes", "zes", "shes")):
        return word[:-2]
    if (
        word.endswith("s")
        and not word.endswith(("ss", "us", "is", "as", "os"))
        and not word[:-1].isdigit()
    ):
        return word[:-1]
    return word


def normalize_entity_name(name: str) -> str:
    """Normalize an entity string for deterministic canonical alias matching."""
    cleaned = name.strip().lower().replace("-", " ").replace("_", " ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = _LEADING_ARTICLES.sub("", cleaned).strip()
    if not cleaned:
        return ""
    tokens = [_singularize_word(tok) for tok in cleaned.split(" ") if tok]
    return " ".join(tokens)


def _follow_merged_entity(conn: sqlite3.Connection, entity_id: int) -> int:
    """Follow merged_into pointers safely to the active canonical entity ID."""
    curr = int(entity_id)
    visited: set[int] = set()
    while curr not in visited:
        visited.add(curr)
        row = conn.execute(
            "SELECT merged_into FROM entities WHERE id = ?",
            (curr,),
        ).fetchone()
        if row is None or row["merged_into"] is None:
            return curr
        curr = int(row["merged_into"])
    return curr


def find_entity_id(
    conn: sqlite3.Connection,
    name: str,
    fuzzy_threshold: float = ENTITY_FUZZY_THRESHOLD,  # kept for API compatibility; never fuzzy auto-merges
) -> Optional[int]:
    """Find an active entity ID strictly by exact or normalized alias match."""
    del fuzzy_threshold  # Fuzzy matching must never auto-merge distinct names
    target = normalize_entity_name(name)
    if not target:
        return None

    exact = conn.execute(
        """
        SELECT a.entity_id, e.merged_into
        FROM entity_aliases a
        JOIN entities e ON a.entity_id = e.id
        WHERE a.alias_normalized = ?
        ORDER BY CASE WHEN e.merged_into IS NULL THEN 0 ELSE 1 END, a.id ASC
        LIMIT 1
        """,
        (target,),
    ).fetchone()
    if exact is not None:
        return _follow_merged_entity(conn, int(exact["entity_id"]))

    # Fallback check against active entity canonical names if alias row was missing
    rows = conn.execute(
        "SELECT id, canonical_name FROM entities WHERE merged_into IS NULL"
    ).fetchall()
    for row in rows:
        if normalize_entity_name(str(row["canonical_name"])) == target:
            return int(row["id"])
    return None


def resolve_entity_with_details(
    conn: sqlite3.Connection,
    name: str,
    entity_type: EntityType = "other",
    min_suggestion_score: float = ENTITY_SUGGESTION_MIN_SCORE,
    max_suggestion_score: float = ENTITY_SUGGESTION_MAX_SCORE,
    commit: bool = True,
) -> tuple[int, dict[str, Any]]:
    """Resolve an entity deterministically, recording borderline suggestions and resolution trace."""
    canonical = re.sub(r"\s+", " ", name.strip())
    norm = normalize_entity_name(canonical)
    if not norm:
        raise ValueError("Entity name cannot be empty.")

    exact = conn.execute(
        """
        SELECT a.entity_id, a.alias_normalized
        FROM entity_aliases a
        JOIN entities e ON a.entity_id = e.id
        WHERE a.alias_normalized = ?
        ORDER BY CASE WHEN e.merged_into IS NULL THEN 0 ELSE 1 END, a.id ASC
        LIMIT 1
        """,
        (norm,),
    ).fetchone()

    if exact is not None:
        active_id = _follow_merged_entity(conn, int(exact["entity_id"]))
        ent_row = conn.execute(
            "SELECT canonical_name FROM entities WHERE id = ?",
            (active_id,),
        ).fetchone()
        matched_canonical = str(ent_row["canonical_name"]) if ent_row else canonical
        is_exact_raw = canonical.lower() == matched_canonical.lower()
        method = "exact" if is_exact_raw else "normalized"
        return active_id, {
            "input_name": canonical,
            "normalized_name": norm,
            "matched_entity": matched_canonical,
            "matched_entity_id": active_id,
            "matched_alias": str(exact["alias_normalized"]),
            "method": method,
            "similarity_score": 1.0,
            "suggested_entity": None,
        }

    # Check active entities directly in case an existing row had no alias entry
    active_rows = conn.execute(
        "SELECT id, canonical_name FROM entities WHERE merged_into IS NULL ORDER BY id ASC"
    ).fetchall()
    for row in active_rows:
        cand_name = str(row["canonical_name"])
        if normalize_entity_name(cand_name) == norm:
            eid = int(row["id"])
            conn.execute(
                "INSERT OR IGNORE INTO entity_aliases (entity_id, alias_normalized) VALUES (?, ?)",
                (eid, norm),
            )
            if commit:
                conn.commit()
            is_exact_raw = canonical.lower() == cand_name.lower()
            return eid, {
                "input_name": canonical,
                "normalized_name": norm,
                "matched_entity": cand_name,
                "matched_entity_id": eid,
                "matched_alias": norm,
                "method": "exact" if is_exact_raw else "normalized",
                "similarity_score": 1.0,
                "suggested_entity": None,
            }

    # Not matched: compute best fuzzy similarity against existing active entities/aliases
    best_score = 0.0
    best_candidate_id: Optional[int] = None
    best_candidate_name: Optional[str] = None

    candidate_rows = conn.execute(
        """
        SELECT e.id, e.canonical_name, a.alias_normalized
        FROM entities e
        LEFT JOIN entity_aliases a ON a.entity_id = e.id
        WHERE e.merged_into IS NULL
        ORDER BY e.id ASC
        """
    ).fetchall()
    for crow in candidate_rows:
        cand_norm = str(crow["alias_normalized"] or normalize_entity_name(str(crow["canonical_name"])))
        if not cand_norm:
            continue
        score = difflib.SequenceMatcher(None, norm, cand_norm).ratio()
        if score > best_score:
            best_score = score
            best_candidate_id = int(crow["id"])
            best_candidate_name = str(crow["canonical_name"])

    # Create a NEW entity (never auto-merge on fuzzy similarity)
    cur = conn.execute(
        "INSERT INTO entities (canonical_name, type, created_at, merged_into) VALUES (?, ?, ?, NULL)",
        (canonical, entity_type, now_iso()),
    )
    entity_id = int(cur.lastrowid)
    conn.execute(
        "INSERT OR IGNORE INTO entity_aliases (entity_id, alias_normalized) VALUES (?, ?)",
        (entity_id, norm),
    )

    method = "new"
    suggested_entity: Optional[str] = None
    if (
        best_candidate_id is not None
        and best_candidate_name is not None
        and min_suggestion_score <= best_score <= max_suggestion_score
    ):
        add_entity_alias_suggestion(
            conn,
            entity_id=entity_id,
            suggested_entity_id=best_candidate_id,
            score=best_score,
            commit=False,
        )
        method = "suggestion"
        suggested_entity = best_candidate_name

    if commit:
        conn.commit()

    return entity_id, {
        "input_name": canonical,
        "normalized_name": norm,
        "matched_entity": "new",
        "matched_entity_id": entity_id,
        "matched_alias": None,
        "method": method,
        "similarity_score": round(best_score, 4),
        "suggested_entity": suggested_entity,
    }


def resolve_entity(
    conn: sqlite3.Connection,
    name: str,
    entity_type: EntityType = "other",
    fuzzy_threshold: float = ENTITY_FUZZY_THRESHOLD,
    commit: bool = True,
) -> int:
    """Resolve an entity name to an existing ID or create a new entity + alias row."""
    del fuzzy_threshold
    entity_id, _ = resolve_entity_with_details(
        conn,
        name=name,
        entity_type=entity_type,
        commit=commit,
    )
    return entity_id


def _close_redundant_dependencies_after_merge(conn: sqlite3.Connection, target_id: int) -> None:
    """Close any self-loops or duplicate active dependencies created by merging entity IDs (without deleting rows)."""
    ts = now_iso()
    # Close any edge that became a self-loop after entity reassignment
    conn.execute(
        """
        UPDATE dependencies
        SET valid_to = ?
        WHERE valid_to IS NULL AND from_entity_id = to_entity_id
        """,
        (ts,),
    )
    # Deduplicate active edges sharing (from_entity_id, to_entity_id, relation)
    active_rows = conn.execute(
        """
        SELECT id, from_entity_id, to_entity_id, relation, compatibility_note
        FROM dependencies
        WHERE valid_to IS NULL AND (from_entity_id = ? OR to_entity_id = ?)
        ORDER BY id ASC
        """,
        (target_id, target_id),
    ).fetchall()
    seen: dict[tuple[int, int, str], int] = {}
    for row in active_rows:
        key = (int(row["from_entity_id"]), int(row["to_entity_id"]), str(row["relation"]))
        if key not in seen:
            seen[key] = int(row["id"])
        else:
            keep_id = seen[key]
            if row["compatibility_note"]:
                conn.execute(
                    "UPDATE dependencies SET compatibility_note = COALESCE(compatibility_note, ?) WHERE id = ?",
                    (row["compatibility_note"], keep_id),
                )
            conn.execute(
                "UPDATE dependencies SET valid_to = ? WHERE id = ?",
                (ts, row["id"]),
            )


def merge_aliases(
    conn: sqlite3.Connection,
    alias_name: str,
    target_canonical_name: str,
    commit: bool = True,
) -> int:
    """Non-destructively merge an alias or duplicate entity into target_canonical_name and log decision_log."""
    alias_norm = normalize_entity_name(alias_name)
    if not alias_norm:
        raise ValueError("Alias name cannot be empty.")

    target_id = resolve_entity(conn, target_canonical_name, commit=False)
    target_row = conn.execute(
        "SELECT canonical_name FROM entities WHERE id = ?",
        (target_id,),
    ).fetchone()
    target_canonical = str(target_row["canonical_name"]) if target_row else target_canonical_name.strip()

    existing_alias_id = find_entity_id(conn, alias_name)
    source_canonical: Optional[str] = None

    if existing_alias_id is not None and existing_alias_id != target_id:
        src_row = conn.execute(
            "SELECT canonical_name FROM entities WHERE id = ?",
            (existing_alias_id,),
        ).fetchone()
        source_canonical = str(src_row["canonical_name"]) if src_row else alias_name.strip()

        conn.execute(
            "UPDATE memories SET entity_id = ? WHERE entity_id = ?",
            (target_id, existing_alias_id),
        )
        conn.execute(
            "UPDATE dependencies SET from_entity_id = ? WHERE from_entity_id = ?",
            (target_id, existing_alias_id),
        )
        conn.execute(
            "UPDATE dependencies SET to_entity_id = ? WHERE to_entity_id = ?",
            (target_id, existing_alias_id),
        )
        _close_redundant_dependencies_after_merge(conn, target_id)

        conn.execute(
            "UPDATE conflicts SET entity_id = ? WHERE entity_id = ?",
            (target_id, existing_alias_id),
        )
        conn.execute(
            "UPDATE entity_aliases SET entity_id = ? WHERE entity_id = ?",
            (target_id, existing_alias_id),
        )

        # Resolve suggestions linking source <-> target, and reassign any others to target
        merged_ts = now_iso()
        conn.execute(
            """
            UPDATE entity_alias_suggestions
            SET status = 'merged', resolved_at = ?
            WHERE (entity_id = ? AND suggested_entity_id = ?)
               OR (entity_id = ? AND suggested_entity_id = ?)
            """,
            (merged_ts, existing_alias_id, target_id, target_id, existing_alias_id),
        )
        conn.execute(
            "UPDATE entity_alias_suggestions SET entity_id = ? WHERE entity_id = ?",
            (target_id, existing_alias_id),
        )
        conn.execute(
            "UPDATE entity_alias_suggestions SET suggested_entity_id = ? WHERE suggested_entity_id = ?",
            (target_id, existing_alias_id),
        )
        conn.execute(
            """
            UPDATE entity_alias_suggestions
            SET status = 'merged', resolved_at = ?
            WHERE entity_id = suggested_entity_id AND status = 'pending'
            """,
            (merged_ts,),
        )

        # Non-destructive merge: mark merged_into instead of DELETE FROM entities
        conn.execute(
            "UPDATE entities SET merged_into = ? WHERE id = ?",
            (target_id, existing_alias_id),
        )
        conn.execute(
            "UPDATE entities SET merged_into = ? WHERE merged_into = ?",
            (target_id, existing_alias_id),
        )

    conn.execute(
        "INSERT OR IGNORE INTO entity_aliases (entity_id, alias_normalized) VALUES (?, ?)",
        (target_id, alias_norm),
    )

    ts = now_iso()
    reason = (
        f"Merged entity '{source_canonical}' (#{existing_alias_id}) into '{target_canonical}' (#{target_id}); "
        "reassigned memories, aliases, dependencies, and conflicts without deleting entity rows."
        if existing_alias_id is not None and existing_alias_id != target_id
        else f"Bound alias '{alias_name}' (normalized '{alias_norm}') to entity '{target_canonical}' (#{target_id})."
    )
    conn.execute(
        """
        INSERT INTO decision_log (
            timestamp, input_text, action, rule_id, reason,
            memory_id, affected_memory_ids, extractor, warnings_json, metadata_json
        ) VALUES (?, ?, 'MODIFY', 'ALIAS_MERGE', ?, NULL, '[]', 'manual', '[]', ?)
        """,
        (
            ts,
            f"Merge alias '{alias_name}' -> '{target_canonical}'",
            reason,
            json.dumps(
                {
                    "decision_type": "entity_alias_merge",
                    "source_entity_id": existing_alias_id if existing_alias_id != target_id else None,
                    "source_entity_name": source_canonical,
                    "target_entity_id": target_id,
                    "target_entity_name": target_canonical,
                    "alias_name": alias_name,
                    "alias_normalized": alias_norm,
                }
            ),
        ),
    )

    if commit:
        conn.commit()
    logger.info("Merged alias '%s' into entity ID %s", alias_name, target_id)
    return target_id
