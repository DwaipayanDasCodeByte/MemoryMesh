"""Conflict queue listing and human-in-the-loop conflict resolution."""

import sqlite3
from typing import Any, Literal, Optional

from memorymesh.db import close_memory, get_memory_by_id, now_iso, update_memory_fields
from memorymesh.provenance import log_decision

ResolutionChoice = Literal["A", "B", "both_valid_different_scopes"]


def list_conflicts(
    conn: sqlite3.Connection,
    status: str = "open",
) -> list[dict[str, Any]]:
    """Return conflicts joined with entity names and candidate memory records A and B."""
    rows = conn.execute(
        """
        SELECT c.*, e.canonical_name AS entity_name
        FROM conflicts c
        JOIN entities e ON c.entity_id = e.id
        WHERE c.status = ?
        ORDER BY c.id DESC
        """,
        (status,),
    ).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        mem_a = get_memory_by_id(conn, row["memory_id_a"])
        mem_b = get_memory_by_id(conn, row["memory_id_b"])
        results.append(
            {
                "id": row["id"],
                "entity_id": row["entity_id"],
                "entity_name": row["entity_name"],
                "attribute": row["attribute"],
                "scope": row["scope"],
                "status": row["status"],
                "resolution": row["resolution"],
                "resolved_at": row["resolved_at"],
                "memory_a": mem_a.model_dump() if mem_a else None,
                "memory_b": mem_b.model_dump() if mem_b else None,
            }
        )
    return results


def create_conflict_case(
    conn: sqlite3.Connection,
    entity_id: int,
    attribute: str,
    scope: str,
    memory_id_a: int,
    memory_id_b: int,
    commit: bool = True,
) -> int:
    """Insert an open conflict record between two competing memory IDs."""
    cur = conn.execute(
        """
        INSERT INTO conflicts (entity_id, attribute, scope, memory_id_a, memory_id_b, status)
        VALUES (?, ?, ?, ?, ?, 'open')
        """,
        (entity_id, attribute, scope, memory_id_a, memory_id_b),
    )
    if commit:
        conn.commit()
    return int(cur.lastrowid)


def resolve_conflict(
    conn: sqlite3.Connection,
    conflict_id: int,
    choice: ResolutionChoice,
    scope_a: Optional[str] = None,
    scope_b: Optional[str] = None,
) -> dict[str, Any]:
    """Resolve an open conflict by selecting A, B, or splitting into separate scopes."""
    row = conn.execute("SELECT * FROM conflicts WHERE id = ?", (conflict_id,)).fetchone()
    if row is None:
        raise ValueError(f"Conflict #{conflict_id} not found.")
    if row["status"] == "resolved":
        raise ValueError(f"Conflict #{conflict_id} is already resolved.")

    mem_a = get_memory_by_id(conn, row["memory_id_a"])
    mem_b = get_memory_by_id(conn, row["memory_id_b"])
    if mem_a is None or mem_b is None:
        raise ValueError(f"Conflict #{conflict_id} references missing memory records.")

    resolved_at = now_iso()

    if choice in ("A", "B"):
        winner, loser = (mem_a, mem_b) if choice == "A" else (mem_b, mem_a)
        close_memory(conn, loser.id, valid_to=resolved_at, status="historical", commit=False)
        update_memory_fields(conn, winner.id, commit=False, status="current", valid_to=None)
        resolution_label = f"Selected memory #{winner.id} ('{winner.value}') over #{loser.id} ('{loser.value}')"
        affected_ids = [winner.id, loser.id]
        log_memory_id = winner.id
        action = "REPLACE"
    elif choice == "both_valid_different_scopes":
        new_scope_a = (scope_a or "scope_a").strip().lower()
        new_scope_b = (scope_b or "scope_b").strip().lower()
        if new_scope_a == new_scope_b:
            new_scope_a = f"{new_scope_a}_1"
            new_scope_b = f"{new_scope_b}_2"
        update_memory_fields(conn, mem_a.id, commit=False, status="current", scope=new_scope_a)
        update_memory_fields(conn, mem_b.id, commit=False, status="current", scope=new_scope_b)
        resolution_label = (
            f"Scoped split: #{mem_a.id} ('{mem_a.value}') -> {new_scope_a}; "
            f"#{mem_b.id} ('{mem_b.value}') -> {new_scope_b}"
        )
        affected_ids = [mem_a.id, mem_b.id]
        log_memory_id = mem_a.id
        action = "COEXIST"
    else:
        raise ValueError(f"Unsupported conflict resolution choice: {choice}")

    conn.execute(
        """
        UPDATE conflicts
        SET status = 'resolved', resolution = ?, resolved_at = ?
        WHERE id = ?
        """,
        (resolution_label, resolved_at, conflict_id),
    )
    log_decision(
        conn,
        timestamp=resolved_at,
        input_text=f"resolve_conflict #{conflict_id} ({choice})",
        action=action,
        rule_id="HUMAN_RESOLVE",
        reason=resolution_label,
        memory_id=log_memory_id,
        affected_memory_ids=affected_ids,
        extractor="structured",
        commit=False,
    )
    conn.commit()
    return {
        "conflict_id": conflict_id,
        "status": "resolved",
        "resolution": resolution_label,
        "resolved_at": resolved_at,
    }
