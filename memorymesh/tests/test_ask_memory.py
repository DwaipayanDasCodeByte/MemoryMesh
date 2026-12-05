"""Comprehensive unit and integration tests for MemoryMesh Ask Memory question answering."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh import retrieval
from memorymesh.db import get_connection, init_db
from memorymesh.pipeline import ingest
from memorymesh.retrieval import answer
from memorymesh.temporal import parse_as_of_date


@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = get_connection(":memory:")
    init_db(connection)
    yield connection
    connection.close()


def _seed_ask_memory_data(conn: sqlite3.Connection) -> None:
    ingest(
        conn,
        "Server A runs Python 3.12",
        source="chat_message",
        timestamp="2026-03-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "Server A migrated to Python 3.13",
        source="chat_message",
        timestamp="2026-06-15T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "Server A uses PostgreSQL 15.4 in prod",
        source="chat_message",
        timestamp="2026-07-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        {
            "server": "Server B",
            "environment": "production",
            "python": "3.12",
            "open_port": ["80", "443"],
        },
        source="config_file",
        timestamp="2026-07-01T10:00:00",
        input_type="json",
        use_llm=False,
    )
    ingest(
        conn,
        "App B depends on Server A",
        source="chat_message",
        timestamp="2026-07-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "localhost owner is Platform Team",
        source="chat_message",
        timestamp="2026-07-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "localhost runs Ubuntu 22.04",
        source="chat_message",
        timestamp="2026-07-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "We might upgrade Server A to Python 3.14",
        source="chat_message",
        timestamp="2026-07-05T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        {"entity": "Frontend", "react_version": "19.0"},
        source="config_file",
        timestamp="2026-07-06T10:00:00",
        input_type="json",
        use_llm=False,
    )
    ingest(
        conn,
        {"entity": "Server C", "python": "3.11", "postgres": "16.1"},
        source="config_file",
        timestamp="2026-07-07T10:00:00",
        input_type="json",
        use_llm=False,
    )


def test_current_temporal_and_history_queries(conn: sqlite3.Connection) -> None:
    _seed_ask_memory_data(conn)

    cur = answer(conn, "Which Python version does Server A currently use?", use_llm=False)
    assert cur["status"] == "ok"
    assert cur["intent"] == "current"
    assert cur["answers"][0]["value"] == "3.13"
    assert "Previous version: Python 3.12" in cur["narrative"]

    # Month name, Month Year, YYYY-MM, and Month DD, YYYY
    assert parse_as_of_date(conn, "2026-03").strftime("%Y-%m-%d") == "2026-03-31"
    assert parse_as_of_date(conn, "March 2026").strftime("%Y-%m-%d") == "2026-03-31"
    assert parse_as_of_date(conn, "June 10, 2026").strftime("%Y-%m-%d") == "2026-06-10"

    for q in (
        "What did Server A run in March?",
        "What did Server A run in March 2026?",
        "What did Server A run in 2026-03?",
        "What did Server A run on June 10, 2026?",
    ):
        res = answer(conn, q, use_llm=False)
        assert res["status"] == "ok", q
        assert res["intent"] == "as_of", q
        assert res["answers"][0]["value"] == "3.12", q

    hist = answer(conn, "Show the history of Server A", use_llm=False)
    assert hist["status"] == "ok"
    assert hist["intent"] == "history"
    assert [a["value"] for a in hist["answers"]] == ["3.12", "3.13", "15.4"]
    assert "Earliest recorded value was Python 3.12" in hist["narrative"]
    assert "latest state is PostgreSQL 15.4" in hist["narrative"]


def test_dependency_direction_and_impact_queries(conn: sqlite3.Connection) -> None:
    _seed_ask_memory_data(conn)

    # Upstream dependency of App B
    up = answer(conn, "What does App B depend on?", use_llm=False)
    assert up["status"] == "ok"
    assert up["intent"] == "current"
    assert up["attribute"] == "depends_on"
    assert up["answers"][0]["value"] == "Server A"

    # Downstream impact of Server A
    for q in (
        "What breaks if Server A changes?",
        "What depends on Server A?",
        "What happens if Server A goes down?",
    ):
        down = answer(conn, q, use_llm=False)
        assert down["status"] == "ok", q
        assert down["intent"] == "impact", q
        assert "App B" in down["dependents"], q


def test_word_boundary_attribute_entity_and_plans(conn: sqlite3.Connection) -> None:
    _seed_ask_memory_data(conn)

    # 'localhost' contains 'os' as a substring; must match owner, not os
    owner_ans = answer(conn, "Who is the owner of localhost?", use_llm=False)
    assert owner_ans["status"] == "ok"
    assert owner_ans["entity"] == "localhost"
    assert owner_ans["attribute"] == "owner"
    assert owner_ans["answers"][0]["value"] == "Platform Team"

    # Possessive / hyphenated entity reference
    alias_ans = answer(conn, "What is Server-A's PostgreSQL version in production?", scope="prod", use_llm=False)
    assert alias_ans["status"] == "ok"
    assert alias_ans["entity"] == "Server A"
    assert alias_ans["answers"][0]["value"] == "15.4"

    # Plans must be clearly labeled tentative and respect include_plans
    plan_ans = answer(conn, "What might Server A upgrade to?", include_plans=True, use_llm=False)
    assert plan_ans["status"] == "ok"
    assert "tentative" in plan_ans["narrative"].lower()
    assert plan_ans["answers"][0]["status"] == "plan"
    assert plan_ans["answers"][0]["value"] == "3.14"


def test_multivalued_reverse_lookup_dynamic_attrs_and_overview(conn: sqlite3.Connection) -> None:
    _seed_ask_memory_data(conn)

    ports = answer(conn, "What open ports does Server B have in production?", scope="prod", use_llm=False)
    assert ports["status"] == "ok"
    assert ports["attribute"] == "open_port"
    assert {a["value"] for a in ports["answers"]} == {"80", "443"}
    assert "80" in ports["narrative"] and "443" in ports["narrative"]

    # Reverse lookup matching a specific version across scopes
    py312 = answer(conn, "Which servers use Python 3.12?", use_llm=False)
    assert py312["status"] == "ok"
    assert py312["intent"] == "lookup"
    assert [a["entity"] for a in py312["answers"]] == ["Server B"]

    # Reverse lookup matching non-existent version should not return unrelated versions
    py99 = answer(conn, "Which servers use Python 9.9?", use_llm=False)
    assert py99["status"] == "not_found"

    # Reverse lookup without numeric filter returns all matching entities
    py_all = answer(conn, "Which servers use Python?", use_llm=False)
    assert py_all["status"] == "ok"
    assert {a["entity"] for a in py_all["answers"]} == {"Server A", "Server B", "Server C"}

    # Dynamic stored attribute not in ATTRIBUTE_REGISTRY
    dyn = answer(conn, "What react_version does Frontend use?", use_llm=False)
    assert dyn["status"] == "ok"
    assert dyn["attribute"] == "react_version"
    assert dyn["answers"][0]["value"] == "19.0"

    # Multi-attribute entity overview lists all active records in narrative
    overview = answer(conn, "What is Server C running?", use_llm=False)
    assert overview["status"] == "ok"
    assert len(overview["answers"]) == 2
    assert "Python 3.11" in overview["narrative"]
    assert "PostgreSQL 16.1" in overview["narrative"]


def test_conflict_not_found_and_llm_parser_fallback(
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ingest(
        conn,
        "Server X runs Python 3.11",
        source="engineer_note",
        timestamp="2026-07-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "Server X runs Python 3.12",
        source="engineer_note",
        timestamp="2026-07-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "App Z depends on Server X",
        source="architecture_doc",
        timestamp="2026-07-02T10:00:00",
        input_type="text",
        use_llm=False,
    )

    conflict_ans = answer(conn, "Which Python version does Server X run?", use_llm=False)
    assert conflict_ans["status"] == "conflict"
    assert "3.11" in conflict_ans["narrative"] and "3.12" in conflict_ans["narrative"]

    unknown = answer(conn, "What is the status of UnknownService?", use_llm=False)
    assert unknown["status"] == "not_found"

    # Mock Gemini parser returning 'production' scope and 'dependencies' intent
    monkeypatch.setattr(
        retrieval,
        "_parse_question_with_gemini",
        lambda _conn, _q, _s: {
            "intent": "dependencies",
            "entity": "App Z",
            "attribute": None,
            "scope": "production",
            "date": None,
            "include_plans": False,
        },
    )
    llm_ok = answer(conn, "What does App Z depend on?", use_llm=True)
    assert llm_ok["status"] == "ok"
    assert llm_ok["intent"] == "current"
    assert llm_ok["attribute"] == "depends_on"
    assert llm_ok["answers"][0]["value"] == "Server X"

    # Mock Gemini parser failure -> must fall back cleanly to rule-based parser
    def _boom(_conn, _q, _s):
        raise RuntimeError("Gemini unavailable")

    monkeypatch.setattr(retrieval, "_parse_question_with_gemini", _boom)
    fallback_ok = answer(conn, "What breaks if Server X changes?", use_llm=True)
    assert fallback_ok["status"] == "ok"
    assert fallback_ok["intent"] == "impact"
    assert "App Z" in fallback_ok["dependents"]
