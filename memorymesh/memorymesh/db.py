"""SQLite schema, migrations, reset(), and CRUD helpers for MemoryMesh."""

import json
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from memorymesh.config import DEFAULT_DB_PATH, is_multi_valued
from memorymesh.models import MemoryRecord

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 4

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL DEFAULT 'other',
    created_at TEXT NOT NULL,
    merged_into INTEGER REFERENCES entities(id)
);

CREATE TABLE IF NOT EXISTS entity_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL,
    alias_normalized TEXT NOT NULL UNIQUE,
    FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS entity_alias_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL,
    suggested_entity_id INTEGER NOT NULL,
    score REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE,
    FOREIGN KEY (suggested_entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL,
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    value_normalized TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'global',
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    recorded_at TEXT NOT NULL,
    status TEXT NOT NULL,
    confidence REAL NOT NULL,
    system_confidence REAL,
    asserted_by TEXT,
    source TEXT NOT NULL,
    source_trust REAL NOT NULL,
    extractor TEXT NOT NULL DEFAULT 'rules',
    supersedes_id INTEGER,
    raw_text TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE,
    FOREIGN KEY (supersedes_id) REFERENCES memories(id)
);

CREATE TABLE IF NOT EXISTS memory_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    source_trust REAL NOT NULL,
    timestamp TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (memory_id) REFERENCES memories(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS dependencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_entity_id INTEGER NOT NULL,
    to_entity_id INTEGER NOT NULL,
    relation TEXT NOT NULL DEFAULT 'depends_on',
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    source TEXT NOT NULL,
    compatibility_note TEXT,
    FOREIGN KEY (from_entity_id) REFERENCES entities(id) ON DELETE CASCADE,
    FOREIGN KEY (to_entity_id) REFERENCES entities(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS decision_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    input_text TEXT NOT NULL,
    action TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    memory_id INTEGER,
    affected_memory_ids TEXT NOT NULL DEFAULT '[]',
    extractor TEXT NOT NULL DEFAULT 'rules',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (memory_id) REFERENCES memories(id)
);

CREATE TABLE IF NOT EXISTS conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id INTEGER NOT NULL,
    attribute TEXT NOT NULL,
    scope TEXT NOT NULL,
    memory_id_a INTEGER NOT NULL,
    memory_id_b INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    resolution TEXT,
    resolved_at TEXT,
    FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE,
    FOREIGN KEY (memory_id_a) REFERENCES memories(id),
    FOREIGN KEY (memory_id_b) REFERENCES memories(id)
);

CREATE TABLE IF NOT EXISTS ai_evaluation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_uid TEXT NOT NULL UNIQUE,
    model_id TEXT NOT NULL,
    comparison_model_id TEXT,
    dataset_version TEXT NOT NULL,
    dataset_selection TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    repetitions INTEGER NOT NULL DEFAULT 1,
    test_case_count INTEGER NOT NULL,
    successful_requests INTEGER NOT NULL,
    failed_requests INTEGER NOT NULL,
    timeout_count INTEGER NOT NULL DEFAULT 0,
    execution_mode TEXT NOT NULL DEFAULT 'fallback_only',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    report_json TEXT NOT NULL DEFAULT '{}',
    executed_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with row factory and foreign keys enabled."""
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r["name"]) for r in rows}


def migrate(conn: sqlite3.Connection) -> None:
    """Apply initial schema and forward migrations idempotently without altering existing rows."""
    conn.executescript(SCHEMA_SQL)

    applied_versions = {
        int(r["version"])
        for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    if 1 not in applied_versions:
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (1, now_iso()),
        )

    if 2 not in applied_versions:
        mem_cols = _table_columns(conn, "memories")
        if "system_confidence" not in mem_cols:
            conn.execute("ALTER TABLE memories ADD COLUMN system_confidence REAL")
        if "asserted_by" not in mem_cols:
            conn.execute("ALTER TABLE memories ADD COLUMN asserted_by TEXT")

        dl_cols = _table_columns(conn, "decision_log")
        if "metadata_json" not in dl_cols:
            conn.execute(
                "ALTER TABLE decision_log ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
            )

        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (2, now_iso()),
        )

    if 3 not in applied_versions:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_evaluation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_uid TEXT NOT NULL UNIQUE,
                model_id TEXT NOT NULL,
                comparison_model_id TEXT,
                dataset_version TEXT NOT NULL,
                dataset_selection TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                repetitions INTEGER NOT NULL DEFAULT 1,
                test_case_count INTEGER NOT NULL,
                successful_requests INTEGER NOT NULL,
                failed_requests INTEGER NOT NULL,
                timeout_count INTEGER NOT NULL DEFAULT 0,
                execution_mode TEXT NOT NULL DEFAULT 'fallback_only',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                report_json TEXT NOT NULL DEFAULT '{}',
                executed_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (3, now_iso()),
        )
    if 4 not in applied_versions:
        ent_cols = _table_columns(conn, "entities")
        if "merged_into" not in ent_cols:
            conn.execute("ALTER TABLE entities ADD COLUMN merged_into INTEGER REFERENCES entities(id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entity_alias_suggestions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entity_id INTEGER NOT NULL,
                suggested_entity_id INTEGER NOT NULL,
                score REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                FOREIGN KEY (entity_id) REFERENCES entities(id) ON DELETE CASCADE,
                FOREIGN KEY (suggested_entity_id) REFERENCES entities(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (4, now_iso()),
        )
    conn.commit()


def init_db(conn: sqlite3.Connection) -> None:
    """Initialize and migrate the MemoryMesh SQLite database."""
    migrate(conn)


def reset(conn: sqlite3.Connection) -> None:
    """Drop all MemoryMesh tables and reinitialize a clean schema."""
    logger.info("Resetting MemoryMesh SQLite database")
    conn.executescript(
        """
        PRAGMA foreign_keys = OFF;
        DROP TABLE IF EXISTS ai_evaluation_runs;
        DROP TABLE IF EXISTS entity_alias_suggestions;
        DROP TABLE IF EXISTS conflicts;
        DROP TABLE IF EXISTS decision_log;
        DROP TABLE IF EXISTS dependencies;
        DROP TABLE IF EXISTS memory_sources;
        DROP TABLE IF EXISTS memories;
        DROP TABLE IF EXISTS entity_aliases;
        DROP TABLE IF EXISTS entities;
        DROP TABLE IF EXISTS schema_migrations;
        PRAGMA foreign_keys = ON;
        """
    )
    migrate(conn)


def row_to_memory(row: sqlite3.Row) -> MemoryRecord:
    """Convert a SQLite row into a MemoryRecord instance."""
    keys = row.keys()
    return MemoryRecord(
        id=row["id"],
        entity_id=row["entity_id"],
        entity_name=row["entity_name"] if "entity_name" in keys else None,
        attribute=row["attribute"],
        value=row["value"],
        value_normalized=row["value_normalized"],
        scope=row["scope"],
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        recorded_at=row["recorded_at"],
        status=row["status"],
        confidence=row["confidence"],
        system_confidence=row["system_confidence"] if "system_confidence" in keys else None,
        asserted_by=row["asserted_by"] if "asserted_by" in keys else None,
        source=row["source"],
        source_trust=row["source_trust"],
        extractor=row["extractor"],
        supersedes_id=row["supersedes_id"],
        raw_text=row["raw_text"],
    )


def insert_memory(conn: sqlite3.Connection, record: MemoryRecord, commit: bool = True) -> int:
    """Insert a MemoryRecord and create its initial memory_sources provenance row."""
    cur = conn.execute(
        """
        INSERT INTO memories (
            entity_id, attribute, value, value_normalized, scope,
            valid_from, valid_to, recorded_at, status, confidence,
            system_confidence, asserted_by,
            source, source_trust, extractor, supersedes_id, raw_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record.entity_id,
            record.attribute,
            record.value,
            record.value_normalized,
            record.scope,
            record.valid_from,
            record.valid_to,
            record.recorded_at,
            record.status,
            record.confidence,
            record.system_confidence,
            record.asserted_by,
            record.source,
            record.source_trust,
            record.extractor,
            record.supersedes_id,
            record.raw_text,
        ),
    )
    memory_id = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO memory_sources (memory_id, source, source_trust, timestamp, raw_text)
        VALUES (?, ?, ?, ?, ?)
        """,
        (memory_id, record.source, record.source_trust, record.valid_from, record.raw_text),
    )
    if commit:
        conn.commit()
    return memory_id


def close_memory(
    conn: sqlite3.Connection,
    memory_id: int,
    valid_to: str,
    status: str = "historical",
    commit: bool = True,
) -> None:
    """Close an active memory by setting valid_to and status without deleting it."""
    conn.execute(
        "UPDATE memories SET valid_to = ?, status = ? WHERE id = ?",
        (valid_to, status, memory_id),
    )
    if commit:
        conn.commit()


def update_memory_fields(
    conn: sqlite3.Connection,
    memory_id: int,
    commit: bool = True,
    **fields: Any,
) -> None:
    """Update allowed fields on a memory row."""
    allowed = {"scope", "status", "confidence", "valid_to", "value", "value_normalized"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    assignments = ", ".join(f"{col} = ?" for col in updates)
    conn.execute(
        f"UPDATE memories SET {assignments} WHERE id = ?",
        (*updates.values(), memory_id),
    )
    if commit:
        conn.commit()


def get_memory_by_id(conn: sqlite3.Connection, memory_id: int) -> Optional[MemoryRecord]:
    """Fetch a single MemoryRecord by ID."""
    row = conn.execute(
        """
        SELECT m.*, e.canonical_name AS entity_name
        FROM memories m
        JOIN entities e ON m.entity_id = e.id
        WHERE m.id = ?
        """,
        (memory_id,),
    ).fetchone()
    return row_to_memory(row) if row is not None else None


def get_candidate_memories(
    conn: sqlite3.Connection,
    entity_id: int,
    attribute: str,
    statuses: tuple[str, ...] = ("current", "plan", "conflict"),
) -> list[MemoryRecord]:
    """Fetch candidate memories for the same entity and attribute across all scopes."""
    placeholders = ", ".join("?" for _ in statuses)
    rows = conn.execute(
        f"""
        SELECT m.*, e.canonical_name AS entity_name
        FROM memories m
        JOIN entities e ON m.entity_id = e.id
        WHERE m.entity_id = ? AND m.attribute = ? AND m.status IN ({placeholders})
        ORDER BY m.valid_from DESC, m.id DESC
        """,
        (entity_id, attribute, *statuses),
    ).fetchall()
    return [row_to_memory(r) for r in rows]


def get_historical_memories(
    conn: sqlite3.Connection,
    entity_id: int,
    attribute: str,
    scope: str,
) -> list[MemoryRecord]:
    """Fetch historical memories for backfill ordering checks."""
    rows = conn.execute(
        """
        SELECT m.*, e.canonical_name AS entity_name
        FROM memories m
        JOIN entities e ON m.entity_id = e.id
        WHERE m.entity_id = ? AND m.attribute = ? AND m.scope = ?
          AND m.status IN ('current', 'historical')
        ORDER BY m.valid_from ASC, m.id ASC
        """,
        (entity_id, attribute, scope),
    ).fetchall()
    return [row_to_memory(r) for r in rows]


def get_memory_sources(conn: sqlite3.Connection, memory_id: int) -> list[dict[str, Any]]:
    """Return all provenance rows linked to a memory."""
    rows = conn.execute(
        "SELECT * FROM memory_sources WHERE memory_id = ? ORDER BY id ASC",
        (memory_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def add_dependency(
    conn: sqlite3.Connection,
    from_entity_id: int,
    to_entity_id: int,
    relation: str = "depends_on",
    valid_from: Optional[str] = None,
    source: str = "architecture_doc",
    compatibility_note: Optional[str] = None,
    commit: bool = True,
) -> int:
    """Add or update an active dependency edge between two entities."""
    if int(from_entity_id) == int(to_entity_id):
        raise ValueError("self-dependency ignored: from_entity_id cannot equal to_entity_id.")

    existing = conn.execute(
        """
        SELECT id FROM dependencies
        WHERE from_entity_id = ? AND to_entity_id = ? AND relation = ? AND valid_to IS NULL
        """,
        (from_entity_id, to_entity_id, relation),
    ).fetchone()
    if existing is not None:
        if compatibility_note:
            conn.execute(
                "UPDATE dependencies SET compatibility_note = ? WHERE id = ?",
                (compatibility_note, existing["id"]),
            )
            if commit:
                conn.commit()
        return int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO dependencies (
            from_entity_id, to_entity_id, relation, valid_from, valid_to, source, compatibility_note
        ) VALUES (?, ?, ?, ?, NULL, ?, ?)
        """,
        (
            from_entity_id,
            to_entity_id,
            relation,
            valid_from or now_iso(),
            source,
            compatibility_note,
        ),
    )
    if commit:
        conn.commit()
    return int(cur.lastrowid)


def get_all_entities(conn: sqlite3.Connection, include_merged: bool = False) -> list[dict[str, Any]]:
    """Return canonical entities (active only by default) with their normalized aliases."""
    where_clause = "" if include_merged else "WHERE e.merged_into IS NULL"
    rows = conn.execute(
        f"""
        SELECT e.id, e.canonical_name, e.type, e.created_at, e.merged_into,
               COALESCE(GROUP_CONCAT(a.alias_normalized, ', '), '') AS aliases
        FROM entities e
        LEFT JOIN entity_aliases a ON a.entity_id = e.id
        {where_clause}
        GROUP BY e.id
        ORDER BY e.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_all_dependencies(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return active dependency edges joined with active canonical entity names."""
    rows = conn.execute(
        """
        SELECT d.*, e_from.canonical_name AS from_name, e_to.canonical_name AS to_name
        FROM dependencies d
        JOIN entities e_from ON d.from_entity_id = e_from.id
        JOIN entities e_to ON d.to_entity_id = e_to.id
        WHERE d.valid_to IS NULL
          AND e_from.merged_into IS NULL
          AND e_to.merged_into IS NULL
          AND d.from_entity_id != d.to_entity_id
        ORDER BY d.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def add_entity_alias_suggestion(
    conn: sqlite3.Connection,
    entity_id: int,
    suggested_entity_id: int,
    score: float,
    commit: bool = True,
) -> Optional[int]:
    """Record a borderline duplicate suggestion unless already resolved or present."""
    if int(entity_id) == int(suggested_entity_id):
        return None
    existing = conn.execute(
        """
        SELECT id, status, score FROM entity_alias_suggestions
        WHERE (entity_id = ? AND suggested_entity_id = ?)
           OR (entity_id = ? AND suggested_entity_id = ?)
        ORDER BY id DESC LIMIT 1
        """,
        (entity_id, suggested_entity_id, suggested_entity_id, entity_id),
    ).fetchone()
    if existing is not None:
        if existing["status"] in ("dismissed", "merged"):
            return None
        if float(score) > float(existing["score"]):
            conn.execute(
                "UPDATE entity_alias_suggestions SET score = ? WHERE id = ?",
                (round(float(score), 4), existing["id"]),
            )
            if commit:
                conn.commit()
        return int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO entity_alias_suggestions (
            entity_id, suggested_entity_id, score, status, created_at, resolved_at
        ) VALUES (?, ?, ?, 'pending', ?, NULL)
        """,
        (entity_id, suggested_entity_id, round(float(score), 4), now_iso()),
    )
    if commit:
        conn.commit()
    return int(cur.lastrowid)


def list_entity_alias_suggestions(
    conn: sqlite3.Connection,
    status: str = "pending",
) -> list[dict[str, Any]]:
    """List entity alias suggestions joined with active entity metadata."""
    rows = conn.execute(
        """
        SELECT s.id, s.entity_id, s.suggested_entity_id, s.score, s.status, s.created_at, s.resolved_at,
               e1.canonical_name AS entity_name, e1.type AS entity_type,
               e2.canonical_name AS suggested_entity_name, e2.type AS suggested_entity_type
        FROM entity_alias_suggestions s
        JOIN entities e1 ON s.entity_id = e1.id
        JOIN entities e2 ON s.suggested_entity_id = e2.id
        WHERE s.status = ? AND e1.merged_into IS NULL AND e2.merged_into IS NULL
        ORDER BY s.score DESC, s.id DESC
        """,
        (status,),
    ).fetchall()
    return [dict(r) for r in rows]


def dismiss_entity_alias_suggestion(
    conn: sqlite3.Connection,
    suggestion_id: int,
    commit: bool = True,
) -> dict[str, Any]:
    """Dismiss a pending entity alias suggestion ('Keep separate') and log audit trail."""
    row = conn.execute(
        """
        SELECT s.*, e1.canonical_name AS entity_name, e2.canonical_name AS suggested_entity_name
        FROM entity_alias_suggestions s
        JOIN entities e1 ON s.entity_id = e1.id
        JOIN entities e2 ON s.suggested_entity_id = e2.id
        WHERE s.id = ?
        """,
        (suggestion_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Alias suggestion #{suggestion_id} not found.")

    resolved_ts = now_iso()
    conn.execute(
        "UPDATE entity_alias_suggestions SET status = 'dismissed', resolved_at = ? WHERE id = ?",
        (resolved_ts, suggestion_id),
    )
    conn.execute(
        """
        INSERT INTO decision_log (
            timestamp, input_text, action, rule_id, reason,
            memory_id, affected_memory_ids, extractor, warnings_json, metadata_json
        ) VALUES (?, ?, 'REJECT', 'ALIAS_KEEP_SEPARATE', ?, NULL, '[]', 'manual', '[]', ?)
        """,
        (
            resolved_ts,
            f"Keep separate: '{row['entity_name']}' vs '{row['suggested_entity_name']}'",
            f"Kept '{row['entity_name']}' and '{row['suggested_entity_name']}' as separate entities (similarity={float(row['score']):.2f}).",
            json.dumps(
                {
                    "decision_type": "alias_suggestion_dismissed",
                    "suggestion_id": suggestion_id,
                    "entity_name": row["entity_name"],
                    "suggested_entity_name": row["suggested_entity_name"],
                    "score": float(row["score"]),
                }
            ),
        ),
    )
    if commit:
        conn.commit()
    return {
        "id": suggestion_id,
        "status": "dismissed",
        "entity_name": row["entity_name"],
        "suggested_entity_name": row["suggested_entity_name"],
    }


def update_entity_type(
    conn: sqlite3.Connection,
    entity_name: str,
    entity_type: str,
    commit: bool = True,
) -> dict[str, Any]:
    """Manually override an entity's type and record an audit log entry."""
    valid_types = ("server", "app", "service", "database", "cache", "person", "org", "device", "other")
    cleaned_type = (entity_type or "").strip().lower()
    if cleaned_type not in valid_types:
        raise ValueError(f"Invalid entity type '{entity_type}'. Allowed: {', '.join(valid_types)}.")

    from memorymesh.entities import find_entity_id

    eid = find_entity_id(conn, entity_name)
    if eid is None:
        raise ValueError(f"Entity '{entity_name}' not found.")

    row = conn.execute(
        "SELECT id, canonical_name, type FROM entities WHERE id = ? AND merged_into IS NULL",
        (eid,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Active entity '{entity_name}' not found.")

    old_type = str(row["type"])
    canonical_name = str(row["canonical_name"])
    conn.execute("UPDATE entities SET type = ? WHERE id = ?", (cleaned_type, eid))
    conn.execute(
        """
        INSERT INTO decision_log (
            timestamp, input_text, action, rule_id, reason,
            memory_id, affected_memory_ids, extractor, warnings_json, metadata_json
        ) VALUES (?, ?, 'MODIFY', 'ENTITY_TYPE_OVERRIDE', ?, NULL, '[]', 'manual', '[]', ?)
        """,
        (
            now_iso(),
            f"Override entity type: {canonical_name} -> {cleaned_type}",
            f"Updated entity type for '{canonical_name}' from '{old_type}' to '{cleaned_type}'.",
            json.dumps(
                {
                    "decision_type": "entity_type_override",
                    "entity_id": eid,
                    "entity": canonical_name,
                    "previous_type": old_type,
                    "new_type": cleaned_type,
                }
            ),
        ),
    )
    if commit:
        conn.commit()
    return {
        "entity_id": eid,
        "canonical_name": canonical_name,
        "previous_type": old_type,
        "type": cleaned_type,
    }


def get_all_decisions(
    conn: sqlite3.Connection,
    limit: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Return decision_log rows newest-first with joined memory context and metadata."""
    sql = """
        SELECT dl.id, dl.timestamp, dl.input_text, dl.action, dl.rule_id,
               dl.reason, dl.memory_id, dl.affected_memory_ids, dl.extractor,
               dl.warnings_json, dl.metadata_json,
               e.canonical_name AS entity_name, m.attribute, m.value, m.scope,
               m.source, m.status, m.confidence, m.system_confidence,
               m.asserted_by, m.source_trust, m.valid_from, m.valid_to, m.supersedes_id
        FROM decision_log dl
        LEFT JOIN memories m ON dl.memory_id = m.id
        LEFT JOIN entities e ON m.entity_id = e.id
        ORDER BY dl.id DESC
    """
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    rows = conn.execute(sql).fetchall()
    results: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["affected_memory_ids"] = json.loads(item["affected_memory_ids"] or "[]")
        item["warnings"] = json.loads(item["warnings_json"] or "[]")
        item["metadata"] = json.loads(item.get("metadata_json") or "{}")
        results.append(item)
    return results


def verify_database_integrity(conn: sqlite3.Connection) -> dict[str, Any]:
    """Verify all 10 database and human-override integrity invariants."""
    violations: list[str] = []

    # 1. Exactly at most one current memory per single-valued (entity_id, attribute, scope)
    current_rows = conn.execute(
        """
        SELECT entity_id, attribute, scope, COUNT(*) AS cnt
        FROM memories
        WHERE status = 'current'
        GROUP BY entity_id, attribute, scope
        HAVING cnt > 1
        """
    ).fetchall()
    for r in current_rows:
        if not is_multi_valued(r["attribute"]):
            violations.append(
                f"Multiple current memories for single-valued ({r['entity_id']}, {r['attribute']}, {r['scope']})"
            )

    # 2 & 9. Valid supersedes_id pointers (no dangling references or self-cycles)
    bad_supersedes = conn.execute(
        """
        SELECT m.id, m.supersedes_id
        FROM memories m
        LEFT JOIN memories prev ON m.supersedes_id = prev.id
        WHERE m.supersedes_id IS NOT NULL AND (prev.id IS NULL OR prev.id = m.id)
        """
    ).fetchall()
    for r in bad_supersedes:
        violations.append(f"Invalid supersedes_id {r['supersedes_id']} on memory #{r['id']}")

    # 3. Every memory row has a corresponding decision_log entry (either primary memory_id or in affected_memory_ids)
    mem_rows = conn.execute("SELECT id, status, source, confidence, system_confidence, asserted_by, supersedes_id FROM memories").fetchall()
    dl_rows = conn.execute("SELECT id, action, rule_id, memory_id, affected_memory_ids, metadata_json FROM decision_log").fetchall()
    logged_mem_ids: set[int] = set()
    manual_log_by_mem: dict[int, dict[str, Any]] = {}
    for dl in dl_rows:
        if dl["memory_id"] is not None:
            logged_mem_ids.add(int(dl["memory_id"]))
        for aid in json.loads(dl["affected_memory_ids"] or "[]"):
            logged_mem_ids.add(int(aid))
        if dl["rule_id"] == "MANUAL" and dl["memory_id"] is not None:
            manual_log_by_mem[int(dl["memory_id"])] = dict(dl)

    for m in mem_rows:
        mid = int(m["id"])
        if mid not in logged_mem_ids:
            violations.append(f"Memory #{mid} has no corresponding decision_log entry")

        # 4, 5, 6. Manual override invariants
        if m["source"] == "manual_override":
            if not (m["asserted_by"] and str(m["asserted_by"]).strip()):
                violations.append(f"Manual override memory #{mid} missing asserted_by")
            if float(m["confidence"]) != 1.0:
                violations.append(f"Manual override memory #{mid} confidence is {m['confidence']} != 1.0")
            if m["system_confidence"] is not None and not (0.0 <= float(m["system_confidence"]) <= 1.0):
                violations.append(f"Manual override memory #{mid} has invalid system_confidence {m['system_confidence']}")
            dl_entry = manual_log_by_mem.get(mid)
            if dl_entry is None:
                violations.append(f"Manual override memory #{mid} missing MANUAL decision_log entry")
            else:
                meta = json.loads(dl_entry.get("metadata_json") or "{}")
                if not str(meta.get("override_reason") or "").strip():
                    violations.append(f"Manual override memory #{mid} missing mandatory reason in decision_log")

    # 7. Superseded records remain preserved as historical with valid_to when current replacement exists
    sup_pairs = conn.execute(
        """
        SELECT cur.id AS cur_id, cur.status AS cur_status, prev.id AS prev_id, prev.status AS prev_status, prev.valid_to AS prev_valid_to
        FROM memories cur
        JOIN memories prev ON cur.supersedes_id = prev.id
        """
    ).fetchall()
    for p in sup_pairs:
        if p["cur_status"] == "current" and (p["prev_status"] != "historical" or not p["prev_valid_to"]):
            violations.append(
                f"Superseded memory #{p['prev_id']} for current #{p['cur_id']} is not historical with valid_to"
            )

    # 8. Every undo preserves the undone manual memory as historical with valid_to
    for dl in dl_rows:
        if dl["rule_id"] == "MANUAL_UNDO":
            meta = json.loads(dl["metadata_json"] or "{}")
            undone_id = meta.get("original_override_memory_id")
            if undone_id is not None:
                undone_mem = get_memory_by_id(conn, int(undone_id))
                if undone_mem is None or undone_mem.status != "historical" or not undone_mem.valid_to:
                    violations.append(f"Undone manual memory #{undone_id} is not preserved as closed historical")

    # 10. NetworkX dependency graph matches active dependencies table
    from memorymesh.graph import build_graph

    graph = build_graph(conn)
    active_deps = get_all_dependencies(conn)
    if graph.number_of_edges() != len(active_deps):
        violations.append(
            f"Dependency graph edge count ({graph.number_of_edges()}) != DB active dependencies ({len(active_deps)})"
        )

    # 11. No active self-loop dependencies or active links to merged entities
    self_deps = conn.execute(
        "SELECT id FROM dependencies WHERE valid_to IS NULL AND from_entity_id = to_entity_id"
    ).fetchall()
    for sd in self_deps:
        violations.append(f"Active self-loop dependency #{sd['id']} in dependencies table")

    dangling_merged = conn.execute(
        """
        SELECT m.id FROM memories m
        JOIN entities e ON m.entity_id = e.id
        WHERE e.merged_into IS NOT NULL
        """
    ).fetchall()
    for dm in dangling_merged:
        violations.append(f"Memory #{dm['id']} points to merged entity instead of canonical target")

    checks = [
        "single_current_per_scope",
        "valid_supersedes_pointers",
        "memory_decision_log_linkage",
        "manual_override_asserted_by",
        "manual_override_confidence_and_system_confidence",
        "manual_override_decision_log_reason",
        "superseded_records_closed_historical",
        "undone_records_closed_historical",
        "no_self_referential_supersedes",
        "dependency_graph_matches_db",
    ]
    return {"ok": len(violations) == 0, "violations": violations, "checks": checks}
