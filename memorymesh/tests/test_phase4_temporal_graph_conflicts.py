"""Phase 4 tests: temporal queries, retrieval Q&A, dependency graph, and conflict resolution."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.conflicts import create_conflict_case, list_conflicts, resolve_conflict
from memorymesh.db import add_dependency, close_memory, get_connection, get_memory_by_id, init_db, insert_memory, now_iso
from memorymesh.entities import resolve_entity
from memorymesh.graph import check_compatibility_warnings, impact_of_change
from memorymesh.models import MemoryRecord
from memorymesh.retrieval import answer, query_memory
from memorymesh.temporal import get_as_of, get_current, get_history, timeline


@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = get_connection(":memory:")
    init_db(connection)
    yield connection
    connection.close()


def test_temporal_and_scoped_retrieval(conn: sqlite3.Connection) -> None:
    eid = resolve_entity(conn, "Server A", entity_type="server")
    m1 = insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="python_version",
            value="3.10",
            value_normalized="3.10",
            scope="global",
            valid_from="2026-01-10",
            recorded_at=now_iso(),
            status="current",
            confidence=0.95,
            source="config_file",
            source_trust=1.0,
        ),
    )
    close_memory(conn, m1, valid_to="2026-06-10", status="historical")
    insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="python_version",
            value="3.12",
            value_normalized="3.12",
            scope="global",
            valid_from="2026-06-10",
            recorded_at=now_iso(),
            status="current",
            confidence=0.9,
            source="deploy_log",
            source_trust=0.9,
            supersedes_id=m1,
        ),
    )
    insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="python_version",
            value="3.13",
            value_normalized="3.13",
            scope="global",
            valid_from="2026-07-05",
            recorded_at=now_iso(),
            status="plan",
            confidence=0.35,
            source="meeting_notes",
            source_trust=0.5,
        ),
    )
    insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="python_version",
            value="3.9",
            value_normalized="3.9",
            scope="global",
            valid_from="2026-02-01",
            valid_to="2026-02-01",
            recorded_at=now_iso(),
            status="rejected",
            confidence=0.8,
            source="chat_message",
            source_trust=0.3,
        ),
    )

    # Scope fallback: prod falls back to global
    curr = query_memory(conn, "Server A", "python_version", scope="prod")
    assert len(curr) == 1
    assert curr[0]["value"] == "3.12"

    # Point-in-time March
    march = get_as_of(conn, "Server A", "python_version", "2026-03-15")
    assert len(march) == 1
    assert march[0]["value"] == "3.10"

    # History excludes rejected by default, preserves supersedes chain
    hist = get_history(conn, "Server A", "python_version")
    assert [h["value"] for h in hist] == ["3.10", "3.12", "3.13"]
    assert len(timeline(conn, "Server A")) == 3

    # Natural language answer
    ans_now = answer(conn, "What does Server A run now?")
    assert ans_now["answers"][0]["value"] == "3.12"
    ans_march = answer(conn, "What did Server A run in March?")
    assert ans_march["answers"][0]["value"] == "3.10"


def test_graph_transitive_impact_and_compatibility(conn: sqlite3.Connection) -> None:
    srv_id = resolve_entity(conn, "Server A", entity_type="server")
    app_id = resolve_entity(conn, "App B", entity_type="app")
    rep_id = resolve_entity(conn, "Reports Service", entity_type="service")

    add_dependency(conn, app_id, srv_id, relation="depends_on", compatibility_note="requires python < 3.12")
    add_dependency(conn, rep_id, app_id, relation="depends_on")

    dependents = impact_of_change(conn, "Server A")
    assert dependents == ["App B", "Reports Service"]

    warnings = check_compatibility_warnings(conn, "Server A", "python_version", "3.10", "3.12", "REPLACE")
    assert any("App B" in w and "Reports Service" in w for w in warnings)
    assert any("Compatibility warning" in w for w in warnings)


def test_conflict_resolution_workflow(conn: sqlite3.Connection) -> None:
    eid = resolve_entity(conn, "Server C", entity_type="server")
    m_a = insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="node_version",
            value="18",
            value_normalized="18",
            scope="global",
            valid_from="2026-07-15T12:00:00",
            recorded_at=now_iso(),
            status="conflict",
            confidence=0.85,
            source="engineer_note",
            source_trust=0.6,
        ),
    )
    m_b = insert_memory(
        conn,
        MemoryRecord(
            entity_id=eid,
            attribute="node_version",
            value="20",
            value_normalized="20",
            scope="global",
            valid_from="2026-07-15T12:00:00",
            recorded_at=now_iso(),
            status="conflict",
            confidence=0.85,
            source="engineer_note",
            source_trust=0.6,
        ),
    )
    cid = create_conflict_case(conn, eid, "node_version", "global", m_a, m_b)
    assert len(list_conflicts(conn, status="open")) == 1

    # Question answering detects conflict
    q_res = answer(conn, "What node version does Server C run?")
    assert q_res["status"] == "conflict"
    assert q_res["summary"] == "conflict: needs review"
    assert len(q_res["answers"]) == 2

    resolve_conflict(conn, cid, "B")
    assert len(list_conflicts(conn, status="open")) == 0
    assert get_memory_by_id(conn, m_a).status == "historical"  # type: ignore[union-attr]
    assert get_memory_by_id(conn, m_b).status == "current"  # type: ignore[union-attr]
    assert get_current(conn, "Server C", "node_version")[0]["value"] == "20"
