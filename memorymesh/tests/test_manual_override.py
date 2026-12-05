"""Comprehensive tests for Human Override / Human-in-the-Loop Memory Control."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.adapters import from_csv, from_json_config, from_log_line, from_text
from memorymesh.config import MANUAL_OVERRIDE_SOURCE, SOURCE_TRUST
from memorymesh.contradiction_engine import decide
from memorymesh.db import (
    SCHEMA_VERSION,
    get_all_decisions,
    get_connection,
    get_memory_by_id,
    init_db,
    migrate,
    verify_database_integrity,
)
from memorymesh.extractor import extract_rules
from memorymesh.models import Fact
from memorymesh.pipeline import ingest, manual_override, undo_manual_override
from memorymesh.temporal import get_current, get_history


@pytest.fixture
def conn(tmp_path: Path):
    db_file = tmp_path / "test_manual_override.db"
    c = get_connection(str(db_file))
    init_db(c)
    yield c
    c.close()


def test_1_automated_rejection_then_manual_override_store_anyway(conn: sqlite3.Connection) -> None:
    """Test 1: Automated rejection preserved; manual override stores fact with system_confidence preserved."""
    assert SOURCE_TRUST[MANUAL_OVERRIDE_SOURCE] == 1.0

    # Baseline authoritative config
    ingest(conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)

    # Low-trust claim gets rejected by R10
    rej_decs = ingest(
        conn,
        "Server A uses Python 3.11",
        source="chat_message",
        timestamp="2026-02-01T10:00:00",
        use_llm=False,
    )
    assert len(rej_decs) == 1
    rej = rej_decs[0]
    assert rej.action == "REJECT"
    assert rej.rule_id == "R10"
    assert rej.decision_id is not None

    # Also test R0 unparseable statement -> Store anyway
    r0_decs = ingest(
        conn,
        "Production box was upgraded yesterday",
        source="engineer_note",
        timestamp="2026-03-01T12:00:00",
        use_llm=False,
    )
    assert r0_decs[0].action == "REJECT"
    assert r0_decs[0].rule_id == "R0"

    # Human clicks "Store anyway" on the rejected claim
    ov = manual_override(
        conn,
        entity="Server A",
        attribute="python_version",
        value="3.11",
        scope="global",
        timestamp="2026-02-01T10:00:00",
        asserted_by="Alice Chen (SRE)",
        reason="Verified actual rollout in cluster telemetry",
        force_replace=False,
        system_confidence=0.35,
        original_decision_id=rej.decision_id,
        original_memory_id=rej.memory_id,
    )
    assert ov.action == "REPLACE"
    assert ov.rule_id == "MANUAL"
    assert ov.memory_id is not None

    stored = get_memory_by_id(conn, ov.memory_id)
    assert stored is not None
    assert stored.status == "current"
    assert stored.source == "manual_override"
    assert stored.source_trust == 1.0
    assert stored.confidence == 1.0
    assert stored.system_confidence == pytest.approx(0.35)
    assert stored.asserted_by == "Alice Chen (SRE)"
    assert stored.extractor == "manual"

    # Original rejected audit log entry remains untouched
    all_decs = get_all_decisions(conn)
    orig_row = next(d for d in all_decs if d["id"] == rej.decision_id)
    assert orig_row["action"] == "REJECT"
    assert orig_row["rule_id"] == "R10"

    manual_row = next(d for d in all_decs if d["id"] == ov.decision_id)
    assert manual_row["rule_id"] == "MANUAL"
    assert manual_row["metadata"]["original_decision_id"] == rej.decision_id
    assert manual_row["metadata"]["override_reason"] == "Verified actual rollout in cluster telemetry"

    integrity = verify_database_integrity(conn)
    assert integrity["ok"] is True


def test_2_older_timestamp_manual_entry_does_not_overwrite_newer_current(conn: sqlite3.Connection) -> None:
    """Test 2: With force_replace=False, an older manual entry follows timeline rules (does not replace newer active truth)."""
    ingest(conn, "Server A migrated to Python 3.12", source="deploy_log", timestamp="2026-06-10T10:00:00", use_llm=False)

    # Older manual entry than active 2026-06-10 current memory -> R4 rejects overwriting newer active state
    dec = manual_override(
        conn,
        entity="Server A",
        attribute="python_version",
        value="3.11",
        scope="global",
        timestamp="2026-03-01T10:00:00",
        asserted_by="Bob Lee",
        reason="Recorded interim March test version",
        force_replace=False,
    )
    assert dec.action == "REJECT"
    assert dec.rule_id == "MANUAL"
    assert dec.metadata["timeline_rule"] == "R4"

    current = get_current(conn, "Server A", "python_version", scope="global")
    assert len(current) == 1
    assert current[0]["value"] == "3.12"
    assert verify_database_integrity(conn)["ok"] is True


def test_3_force_replace_closes_active_preserves_history_and_warns_dependents(conn: sqlite3.Connection) -> None:
    """Test 3: force_replace=True closes current memory as historical, links supersedes_id, and warns dependents."""
    ingest(conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    ingest(conn, "Billing Service depends on Server A", source="architecture_doc", timestamp="2026-01-11T09:00:00", use_llm=False)

    cur_before = get_current(conn, "Server A", "python_version", scope="global")[0]

    # Even with an older/custom timestamp, force_replace closes active current record
    ov = manual_override(
        conn,
        entity="Server A",
        attribute="python_version",
        value="3.12",
        scope="global",
        timestamp="2026-06-15T14:00:00",
        asserted_by="Alice Chen",
        reason="Emergency rollback override verified on host",
        force_replace=True,
    )
    assert ov.action == "REPLACE"
    assert ov.rule_id == "MANUAL"
    assert any("Billing Service" in w for w in ov.warnings)

    old_rec = get_memory_by_id(conn, cur_before["id"])
    assert old_rec is not None
    assert old_rec.status == "historical"
    assert old_rec.valid_to == "2026-06-15T14:00:00"

    new_rec = get_memory_by_id(conn, ov.memory_id)  # type: ignore[arg-type]
    assert new_rec is not None
    assert new_rec.status == "current"
    assert new_rec.supersedes_id == old_rec.id
    assert new_rec.source == "manual_override"
    assert new_rec.confidence == 1.0

    hist = get_history(conn, "Server A", "python_version")
    assert len(hist) == 2
    assert verify_database_integrity(conn)["ok"] is True


def test_4_validation_rejects_missing_reason_or_asserted_by(conn: sqlite3.Connection) -> None:
    """Test 4: Missing reason or asserted_by fails validation cleanly without modifying DB."""
    with pytest.raises(ValueError, match="Asserted By"):
        manual_override(
            conn,
            entity="Server A",
            attribute="python_version",
            value="3.12",
            asserted_by="",
            reason="Valid reason",
        )

    with pytest.raises(ValueError, match="Reason for Override"):
        manual_override(
            conn,
            entity="Server A",
            attribute="python_version",
            value="3.12",
            asserted_by="Alice",
            reason="   ",
        )

    assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM decision_log").fetchone()[0] == 0


def test_5_automated_extractors_and_ingest_cannot_impersonate_manual_override(conn: sqlite3.Connection) -> None:
    """Test 5: Automated ingestion and extractors must never assign manual_override or extractor=manual."""
    with pytest.raises(ValueError, match="manual_override"):
        extract_rules("Server A uses Python 3.10", source="manual_override", ingest_timestamp="2026-01-10")
    with pytest.raises(ValueError, match="manual_override"):
        from_text("Server A uses Python 3.10", source="manual_override", timestamp="2026-01-10", use_llm=False)
    with pytest.raises(ValueError, match="manual_override"):
        from_json_config({"entity": "Server A", "python_version": "3.10"}, source="manual_override", timestamp="2026-01-10")
    with pytest.raises(ValueError, match="manual_override"):
        from_csv("entity,attribute,value\nServer A,python_version,3.10\n", source="manual_override", timestamp="2026-01-10")
    with pytest.raises(ValueError, match="manual_override"):
        from_log_line("2026-01-10 Server A upgraded python_version=3.10", source="manual_override")

    decs = ingest(conn, "Server A uses Python 3.10", source="manual_override", timestamp="2026-01-10T09:00:00", use_llm=False)
    assert len(decs) == 1
    assert decs[0].action == "REJECT"
    assert decs[0].rule_id == "SECURITY_REJECT"
    assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0

    # Also verify decide() rejects non-manual facts masquerading as manual_override
    spoofed = Fact(
        entity="Server A",
        attribute="python_version",
        value="3.12",
        timestamp="2026-01-10T09:00:00",
        source="manual_override",
        is_manual_override=False,
        extractor="rules",
    )
    sec_dec = decide(spoofed, [])
    assert sec_dec.action == "REJECT"
    assert sec_dec.rule_id == "SECURITY_REJECT"


def test_6_equal_timestamp_trust_conflict_safeguard_even_with_force_replace(conn: sqlite3.Connection) -> None:
    """Test 6: Equal timestamp + equal/higher source trust triggers FLAG_CONFLICT even if force_replace=True."""
    ingest(conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-06-10T10:00:00", use_llm=False)

    ov = manual_override(
        conn,
        entity="Server A",
        attribute="python_version",
        value="3.12",
        scope="global",
        timestamp="2026-06-10T10:00:00",
        asserted_by="Alice Chen",
        reason="Attempting override at exact same timestamp as config_file",
        force_replace=True,
    )
    assert ov.action == "FLAG_CONFLICT"
    assert ov.rule_id == "MANUAL"
    assert conn.execute("SELECT COUNT(*) FROM conflicts WHERE status = 'open'").fetchone()[0] == 1
    statuses = [r["status"] for r in conn.execute("SELECT status FROM memories ORDER BY id").fetchall()]
    assert statuses == ["conflict", "conflict"]
    assert verify_database_integrity(conn)["ok"] is True


def test_7_undo_manual_override_restores_prior_memory_safely(conn: sqlite3.Connection) -> None:
    """Test 7: Undo override closes manual record as historical and restores superseded record cleanly."""
    ingest(conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    orig = get_current(conn, "Server A", "python_version", scope="global")[0]

    ov = manual_override(
        conn,
        entity="Server A",
        attribute="python_version",
        value="3.12",
        scope="global",
        timestamp="2026-06-10T10:00:00",
        asserted_by="Alice Chen",
        reason="Manual upgrade override",
        force_replace=True,
    )
    assert ov.memory_id is not None

    undo_res = undo_manual_override(
        conn,
        memory_id=ov.memory_id,
        undone_by="Bob Lee",
        reason="Host is still on Python 3.10",
        effective_time="2026-06-11T08:00:00",
    )
    assert undo_res["ok"] is True
    assert undo_res["restored_memory_id"] == orig["id"]

    undone_mem = get_memory_by_id(conn, ov.memory_id)
    restored_mem = get_memory_by_id(conn, orig["id"])
    assert undone_mem is not None and undone_mem.status == "historical" and undone_mem.valid_to == "2026-06-11T08:00:00"
    assert restored_mem is not None and restored_mem.status == "current" and restored_mem.valid_to is None

    decs = get_all_decisions(conn)
    assert any(d["action"] == "UNDO" and d["rule_id"] == "MANUAL_UNDO" for d in decs)
    assert verify_database_integrity(conn)["ok"] is True


def test_8_unsafe_undo_blocked_and_logged(conn: sqlite3.Connection) -> None:
    """Test 8: Undo is blocked and logged as UNDO_BLOCKED if a newer memory superseded the manual override."""
    ingest(conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    ov = manual_override(
        conn,
        entity="Server A",
        attribute="python_version",
        value="3.11",
        scope="global",
        timestamp="2026-03-10T10:00:00",
        asserted_by="Alice Chen",
        reason="Interim override",
        force_replace=True,
    )
    # Later automated update supersedes the manual override
    ingest(conn, "Server A migrated to Python 3.12", source="deploy_log", timestamp="2026-06-10T10:00:00", use_llm=False)

    with pytest.raises(ValueError, match="Undo blocked"):
        undo_manual_override(
            conn,
            memory_id=ov.memory_id,  # type: ignore[arg-type]
            undone_by="Bob Lee",
            reason="Attempting unsafe undo",
        )

    decs = get_all_decisions(conn)
    assert any(d["action"] == "REJECT" and d["rule_id"] == "UNDO_BLOCKED" for d in decs)
    cur = get_current(conn, "Server A", "python_version", scope="global")
    assert len(cur) == 1 and cur[0]["value"] == "3.12"
    assert verify_database_integrity(conn)["ok"] is True


def test_9_system_confidence_zero_preserved_and_none_stays_null(conn: sqlite3.Connection) -> None:
    """Test 9: system_confidence=0.0 is stored explicitly as 0.0 (never coerced to NULL) and None stays NULL."""
    ov_zero = manual_override(
        conn,
        entity="Server B",
        attribute="python_version",
        value="3.11",
        asserted_by="Alice",
        reason="Zero automated confidence recovery",
        system_confidence=0.0,
    )
    mem_zero = get_memory_by_id(conn, ov_zero.memory_id)  # type: ignore[arg-type]
    assert mem_zero is not None
    assert mem_zero.system_confidence == 0.0
    assert mem_zero.confidence == 1.0

    ov_none = manual_override(
        conn,
        entity="Server C",
        attribute="python_version",
        value="3.12",
        asserted_by="Alice",
        reason="Direct manual entry",
        system_confidence=None,
    )
    mem_none = get_memory_by_id(conn, ov_none.memory_id)  # type: ignore[arg-type]
    assert mem_none is not None
    assert mem_none.system_confidence is None
    assert mem_none.confidence == 1.0


def test_10_idempotent_v1_to_v2_migration_and_integrity(tmp_path: Path) -> None:
    """Test 10: Backward-compatible v1 -> v2 schema migration preserves existing rows and passes all invariants."""
    db_file = tmp_path / "legacy_v1.db"
    c = get_connection(str(db_file))
    # Build v1 schema without schema_migrations, system_confidence, asserted_by, metadata_json
    c.executescript(
        """
        CREATE TABLE entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_name TEXT NOT NULL UNIQUE,
            type TEXT NOT NULL DEFAULT 'other',
            created_at TEXT NOT NULL
        );
        CREATE TABLE entity_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            alias_normalized TEXT NOT NULL UNIQUE
        );
        CREATE TABLE memories (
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
            source TEXT NOT NULL,
            source_trust REAL NOT NULL,
            extractor TEXT NOT NULL DEFAULT 'rules',
            supersedes_id INTEGER,
            raw_text TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE memory_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            source_trust REAL NOT NULL,
            timestamp TEXT NOT NULL,
            raw_text TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE dependencies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_entity_id INTEGER NOT NULL,
            to_entity_id INTEGER NOT NULL,
            relation TEXT NOT NULL DEFAULT 'depends_on',
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            source TEXT NOT NULL,
            compatibility_note TEXT
        );
        CREATE TABLE decision_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            input_text TEXT NOT NULL,
            action TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            memory_id INTEGER,
            affected_memory_ids TEXT NOT NULL DEFAULT '[]',
            extractor TEXT NOT NULL DEFAULT 'rules',
            warnings_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            attribute TEXT NOT NULL,
            scope TEXT NOT NULL,
            memory_id_a INTEGER NOT NULL,
            memory_id_b INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            resolution TEXT,
            resolved_at TEXT
        );
        INSERT INTO entities (id, canonical_name, type, created_at)
        VALUES (1, 'Server Legacy', 'server', '2026-01-01T00:00:00');
        INSERT INTO memories (id, entity_id, attribute, value, value_normalized, scope, valid_from, valid_to, recorded_at, status, confidence, source, source_trust, extractor)
        VALUES (1, 1, 'python_version', '3.10', '3.10', 'global', '2026-01-01T00:00:00', NULL, '2026-01-01T00:00:00', 'current', 0.95, 'config_file', 1.0, 'rules');
        INSERT INTO memory_sources (memory_id, source, source_trust, timestamp, raw_text)
        VALUES (1, 'config_file', 1.0, '2026-01-01T00:00:00', 'Server Legacy uses Python 3.10');
        INSERT INTO decision_log (timestamp, input_text, action, rule_id, reason, memory_id, affected_memory_ids, extractor)
        VALUES ('2026-01-01T00:00:00', 'Server Legacy uses Python 3.10', 'ADD', 'R1', 'Initial baseline', 1, '[1]', 'rules');
        """
    )
    c.commit()

    # Run init_db + migrate twice to prove idempotency
    init_db(c)
    migrate(c)

    versions = [r["version"] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
    assert versions == list(range(1, SCHEMA_VERSION + 1))

    mem_cols = {r["name"] for r in c.execute("PRAGMA table_info(memories)").fetchall()}
    assert {"system_confidence", "asserted_by"}.issubset(mem_cols)
    dl_cols = {r["name"] for r in c.execute("PRAGMA table_info(decision_log)").fetchall()}
    assert "metadata_json" in dl_cols

    legacy_row = get_memory_by_id(c, 1)
    assert legacy_row is not None
    assert legacy_row.value == "3.10"
    assert legacy_row.system_confidence is None
    assert legacy_row.asserted_by is None

    integrity = verify_database_integrity(c)
    assert integrity["ok"] is True
    assert len(integrity["checks"]) == 10
    c.close()
