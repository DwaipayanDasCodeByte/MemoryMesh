"""Phase 1 tests: config registry, Pydantic models, and SQLite schema/reset/CRUD."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.config import SOURCE_TRUST, is_multi_valued, normalize_attribute
from memorymesh.db import (
    close_memory,
    get_candidate_memories,
    get_connection,
    get_memory_by_id,
    get_memory_sources,
    init_db,
    insert_memory,
    now_iso,
    reset,
)
from memorymesh.models import Fact, MemoryRecord


@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = get_connection(":memory:")
    init_db(connection)
    yield connection
    connection.close()


def test_config_attribute_registry() -> None:
    assert normalize_attribute("Python") == "python_version"
    assert normalize_attribute("py") == "python_version"
    assert normalize_attribute("Node.js") == "node_version"
    assert is_multi_valued("installed_package") is True
    assert is_multi_valued("open_port") is True
    assert is_multi_valued("python_version") is False
    assert SOURCE_TRUST["config_file"] == 1.0
    assert SOURCE_TRUST["chat_message"] == 0.3


def test_models_validation() -> None:
    fact = Fact(entity="Server A", entity_type="server", attribute="python_version", value="3.10")
    assert fact.scope == "global"
    assert fact.hedged is False
    assert fact.confidence == 0.8


def test_db_tables_and_crud(conn: sqlite3.Connection) -> None:
    tables = {
        r["name"]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    expected_tables = {
        "schema_migrations",
        "entities",
        "entity_aliases",
        "memories",
        "memory_sources",
        "dependencies",
        "decision_log",
        "conflicts",
    }
    assert expected_tables.issubset(tables)

    conn.execute(
        "INSERT INTO entities (canonical_name, type, created_at) VALUES (?, ?, ?)",
        ("Server A", "server", now_iso()),
    )
    entity_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    mem_id = insert_memory(
        conn,
        MemoryRecord(
            entity_id=entity_id,
            attribute="python_version",
            value="3.10",
            value_normalized="3.10",
            scope="global",
            valid_from="2026-01-10",
            recorded_at=now_iso(),
            status="current",
            confidence=0.9,
            source="config_file",
            source_trust=1.0,
            extractor="structured",
            raw_text="Server A uses Python 3.10",
        ),
    )

    fetched = get_memory_by_id(conn, mem_id)
    assert fetched is not None
    assert fetched.value == "3.10"
    assert len(get_memory_sources(conn, mem_id)) == 1
    assert len(get_candidate_memories(conn, entity_id, "python_version")) == 1

    close_memory(conn, mem_id, valid_to="2026-06-10", status="historical")
    closed = get_memory_by_id(conn, mem_id)
    assert closed is not None
    assert closed.status == "historical"
    assert closed.valid_to == "2026-06-10"

    reset(conn)
    assert conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0] == 0
