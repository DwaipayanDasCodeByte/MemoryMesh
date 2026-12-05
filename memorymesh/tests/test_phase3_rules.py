"""Phase 3 tests: every decision rule R0-R11 in isolation and provenance merging."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.contradiction_engine import decide
from memorymesh.db import get_all_decisions, get_connection, get_memory_sources, init_db, insert_memory, now_iso
from memorymesh.models import Fact, MemoryRecord
from memorymesh.provenance import get_source_trust, log_decision, merge_provenance


def _mem(
    mem_id: int,
    attr: str = "python_version",
    val: str = "3.10",
    scope: str = "global",
    valid_from: str = "2026-01-10",
    valid_to: str | None = None,
    status: str = "current",
    trust: float = 1.0,
    source: str = "config_file",
) -> MemoryRecord:
    return MemoryRecord(
        id=mem_id,
        entity_id=1,
        entity_name="Server A",
        attribute=attr,
        value=val,
        value_normalized=val.lower(),
        scope=scope,
        valid_from=valid_from,
        valid_to=valid_to,
        recorded_at="2026-01-10T00:00:00",
        status=status,  # type: ignore[arg-type]
        confidence=0.9,
        source=source,
        source_trust=trust,
        extractor="rules",
    )


def test_r0_no_extractable_fact() -> None:
    d = decide(Fact(entity=None, attribute=None, value=None, timestamp="2026-01-10"), [])
    assert d.action == "REJECT"
    assert d.rule_id == "R0"
    assert "no extractable fact" in d.reason

    d_unknown = decide(Fact(entity="Unknown", attribute="note", value="ps5", timestamp="2026-01-10"), [])
    assert d_unknown.action == "REJECT"
    assert d_unknown.rule_id == "R0"


def test_r1_add_new_memory() -> None:
    fact = Fact(entity="Server A", attribute="python_version", value="3.10", timestamp="2026-01-10", source="config_file")
    d = decide(fact, [])
    assert d.action == "ADD"
    assert d.rule_id == "R1"


def test_r2_hedged_plan() -> None:
    fact = Fact(entity="Server A", attribute="python_version", value="3.13", timestamp="2026-07-05", hedged=True, source="meeting_notes")
    d = decide(fact, [_mem(1)])
    assert d.action == "PLAN"
    assert d.rule_id == "R2"
    assert d.close_old is False


def test_r3_duplicate_reject() -> None:
    fact = Fact(entity="Server A", attribute="python_version", value="3.10", timestamp="2026-02-01", source="engineer_note")
    d = decide(fact, [_mem(1, val="3.10")])
    assert d.action == "REJECT"
    assert d.rule_id == "R3"
    assert d.target_memory_id == 1


def test_r4_stale_and_backfill() -> None:
    # Stale rejection when older than only active record
    stale_fact = Fact(entity="Server A", attribute="python_version", value="3.9", timestamp="2026-01-01", source="chat_message")
    d_stale = decide(stale_fact, [_mem(1, val="3.10", valid_from="2026-01-10")])
    assert d_stale.action == "REJECT"
    assert d_stale.rule_id == "R4"

    # Historical backfill when falling between two historical/current records
    hist_1 = _mem(1, val="3.10", valid_from="2026-01-10", valid_to="2026-06-10", status="historical")
    curr_2 = _mem(2, val="3.12", valid_from="2026-06-10", status="current")
    backfill_fact = Fact(entity="Server A", attribute="python_version", value="3.11", timestamp="2026-03-15", source="deploy_log")
    d_backfill = decide(backfill_fact, [curr_2], historical_records=[hist_1, curr_2])
    assert d_backfill.action == "ADD"
    assert d_backfill.rule_id == "R4"
    assert "backfill" in d_backfill.reason.lower()


def test_r5_multi_valued_coexist() -> None:
    fact = Fact(entity="Server A", attribute="open_port", value="443", timestamp="2026-02-01", source="config_file")
    d = decide(fact, [_mem(1, attr="open_port", val="80")])
    assert d.action == "COEXIST"
    assert d.rule_id == "R5"


def test_r6_different_scope_coexist() -> None:
    fact = Fact(entity="Server A", attribute="python_version", value="3.10", scope="staging", timestamp="2026-07-01", source="engineer_note")
    d = decide(fact, [_mem(1, val="3.12", scope="global", valid_from="2026-06-10")])
    assert d.action == "COEXIST"
    assert d.rule_id == "R6"


def test_r7_modify_refinement() -> None:
    # Scoped refinement of a global value
    fact_scope = Fact(entity="Server A", attribute="python_version", value="3.12", scope="prod", timestamp="2026-07-01", source="config_file")
    d1 = decide(fact_scope, [_mem(1, val="3.12", scope="global", valid_from="2026-06-10")])
    assert d1.action == "MODIFY"
    assert d1.rule_id == "R7"
    assert d1.close_old is True

    # Value detail refinement in same scope
    fact_detail = Fact(entity="Server A", attribute="python_version", value="3.12 (venv)", scope="global", timestamp="2026-07-01", source="engineer_note")
    d2 = decide(fact_detail, [_mem(1, val="3.12", scope="global", valid_from="2026-06-10")])
    assert d2.action == "MODIFY"
    assert d2.rule_id == "R7"


def test_r8_flag_conflict() -> None:
    fact = Fact(entity="Server C", attribute="node_version", value="20", timestamp="2026-07-15T12:00:00", source="engineer_note")
    existing = _mem(5, attr="node_version", val="18", valid_from="2026-07-15T12:00:20", trust=0.6, source="engineer_note")
    d = decide(fact, [existing])
    assert d.action == "FLAG_CONFLICT"
    assert d.rule_id == "R8"
    assert d.close_old is False


def test_r9_replace() -> None:
    fact = Fact(entity="Server A", attribute="python_version", value="3.12", timestamp="2026-06-10", source="deploy_log")
    d = decide(fact, [_mem(1, val="3.10", valid_from="2026-01-10", trust=1.0)])
    assert d.action == "REPLACE"
    assert d.rule_id == "R9"
    assert d.close_old is True


def test_r10_reject_lower_trust() -> None:
    fact = Fact(entity="Server A", attribute="python_version", value="3.11", timestamp="2026-06-10", source="chat_message")
    d = decide(fact, [_mem(1, val="3.10", valid_from="2026-01-10", trust=1.0)])
    assert d.action == "REJECT"
    assert d.rule_id == "R10"
    assert "lower trust than existing" in d.reason


def test_r11_otherwise_reject() -> None:
    # Same timestamp, different trust (diff >= 0.15 so not conflict, not newer so not replace)
    fact = Fact(entity="Server A", attribute="python_version", value="3.11", timestamp="2026-01-10", source="chat_message")
    d = decide(fact, [_mem(1, val="3.10", valid_from="2026-01-10", trust=1.0)])
    assert d.action == "REJECT"
    assert d.rule_id == "R11"


def test_provenance_merge_and_log_decision() -> None:
    conn = get_connection(":memory:")
    init_db(conn)
    conn.execute(
        "INSERT INTO entities (canonical_name, type, created_at) VALUES (?, ?, ?)",
        ("Server A", "server", now_iso()),
    )
    eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    mem_id = insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="python_version",
            value="3.12",
            value_normalized="3.12",
            valid_from="2026-06-10",
            recorded_at=now_iso(),
            status="current",
            confidence=0.85,
            source="deploy_log",
            source_trust=get_source_trust("deploy_log"),
        ),
    )
    new_conf = merge_provenance(
        conn,
        memory_id=mem_id,
        source="config_file",
        source_trust=get_source_trust("config_file"),
        timestamp="2026-06-12",
        raw_text="Server A uses Python 3.12",
        current_confidence=0.85,
        existing_trust=0.9,
    )
    assert new_conf > 0.85
    assert len(get_memory_sources(conn, mem_id)) == 2

    log_decision(
        conn,
        timestamp="2026-06-12",
        input_text="Server A uses Python 3.12",
        action="REJECT",
        rule_id="R3",
        reason="Duplicate",
        memory_id=mem_id,
        affected_memory_ids=[mem_id],
        extractor="rules",
    )
    logs = get_all_decisions(conn)
    assert len(logs) == 1
    assert logs[0]["rule_id"] == "R3"
    assert logs[0]["affected_memory_ids"] == [mem_id]
    conn.close()
