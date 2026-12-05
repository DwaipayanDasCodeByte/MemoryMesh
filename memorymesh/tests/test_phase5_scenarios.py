"""Phase 5 tests: full scenario evaluation, idempotency, backfill, and malformed inputs."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.conflicts import list_conflicts, resolve_conflict
from memorymesh.db import get_connection, get_memory_sources, init_db
from memorymesh.evaluation import run_evaluation
from memorymesh.pipeline import ingest
from memorymesh.temporal import get_history


@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = get_connection(":memory:")
    init_db(connection)
    yield connection
    connection.close()


def test_full_scenarios_and_end_queries(conn: sqlite3.Connection) -> None:
    from memorymesh.retrieval import answer

    report = run_evaluation(conn=conn, use_llm=False)
    for sc in report["scenarios"]:
        assert sc["passed"], f"Scenario {sc['id']} failed: {sc['steps']}"
    assert report["passed"] == 13
    assert report["total"] == 13
    assert report["pass_rate"] == 100.0
    assert report["metrics"]["historical_preservation"] == 100.0
    assert report["metrics"]["provenance_availability"] == 100.0
    assert report["metrics"]["retrieval_accuracy"] == 100.0
    assert report["operation_counts"]["MODIFY"] >= 1

    # End-of-demo queries
    checks = report["demo_checks"]
    assert checks["current_server_a"] == "3.13"
    assert checks["as_of_march_server_a"] == "3.10"
    assert checks["history_count_server_a"] >= 3
    assert "App B" in checks["impact_server_a"]
    assert checks["current_server_d_postgres"] == "15.4"

    qa = answer(conn, "Which Python version does Server A currently use?", use_llm=False)
    assert qa["status"] == "ok"
    assert "Python 3.13" in qa["narrative"]
    assert "Previous version: Python 3.12" in qa["narrative"]

    # Scenario 6 merged provenance onto Server A 3.12 memory
    mem_312 = conn.execute(
        "SELECT id FROM memories WHERE value = '3.12' AND status = 'historical'"
    ).fetchone()
    assert mem_312 is not None
    assert len(get_memory_sources(conn, mem_312["id"])) == 2

    # Scenario 9 opened a conflict on Server C; verify human resolution works
    open_conflicts = list_conflicts(conn, status="open")
    assert len(open_conflicts) == 1
    resolve_conflict(conn, open_conflicts[0]["id"], "B")
    assert len(list_conflicts(conn, status="open")) == 0


def test_idempotent_replay_and_backfill(conn: sqlite3.Connection) -> None:
    d1 = ingest(conn, "Server A uses Python 3.10", "config_file", "2026-01-10T00:00:00", use_llm=False)
    d2 = ingest(conn, "Server A uses Python 3.10", "config_file", "2026-01-10T00:00:00", use_llm=False)
    assert d1[0].action == "ADD"
    assert "Idempotent replay" in d2[0].reason
    assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 1

    # Upgrade to 3.12 in June, then backfill 3.11 in March
    d3 = ingest(conn, "Server A migrated to Python 3.12", "deploy_log", "2026-06-10T00:00:00", use_llm=False)
    assert d3[0].action == "REPLACE"

    d_backfill = ingest(conn, "Server A python=3.11", "deploy_log", "2026-03-15T00:00:00", use_llm=False)
    assert d_backfill[0].action == "ADD"
    assert d_backfill[0].rule_id == "R4"
    hist = get_history(conn, "Server A", "python_version")
    assert [h["value"] for h in hist] == ["3.10", "3.11", "3.12"]


def test_malformed_inputs_do_not_crash(conn: sqlite3.Connection) -> None:
    bad_json = ingest(conn, "{not valid json", "config_file", "2026-01-10", input_type="json", use_llm=False)
    assert bad_json[0].action == "REJECT"
    assert bad_json[0].rule_id == "INPUT_ERROR"

    bad_date = ingest(conn, "Server A uses Python 3.10", "config_file", "not-a-date", use_llm=False)
    assert bad_date[0].action == "REJECT"
    assert bad_date[0].rule_id == "INPUT_ERROR"

    bad_log = ingest(conn, "not a structured log line", "deploy_log", "2026-01-10", input_type="log", use_llm=False)
    assert bad_log[0].action == "REJECT"
    assert bad_log[0].rule_id == "INPUT_ERROR"
