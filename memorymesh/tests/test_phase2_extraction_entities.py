"""Phase 2 tests: rule-based extractor, multi-format adapters, and entity resolution."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.adapters import from_csv, from_json_config, from_log_line, from_text
from memorymesh.db import get_connection, init_db, insert_memory, now_iso
from memorymesh.entities import find_entity_id, merge_aliases, normalize_entity_name, resolve_entity
from memorymesh.extractor import extract_rules
from memorymesh.models import MemoryRecord


@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = get_connection(":memory:")
    init_db(connection)
    yield connection
    connection.close()


def test_extract_rules_core_patterns() -> None:
    f1 = extract_rules("Server A uses Python 3.10", "2026-01-10")[0]
    assert f1.entity == "Server A"
    assert f1.attribute == "python_version"
    assert f1.value == "3.10"
    assert f1.hedged is False

    f2 = extract_rules("Server A was upgraded from Python 3.10 to Python 3.12", "2026-06-10")[0]
    assert f2.entity == "Server A"
    assert f2.attribute == "python_version"
    assert f2.value == "3.12"

    f3 = extract_rules("We might upgrade Server A to Python 3.13", "2026-07-05")[0]
    assert f3.hedged is True
    assert f3.confidence <= 0.4

    f4 = extract_rules("App B depends on Server A (requires python < 3.12)", "2026-07-10")[0]
    assert f4.attribute == "depends_on"
    assert f4.value == "Server A"
    assert f4.compatibility_note == "requires python < 3.12"

    f5 = extract_rules("I moved to Hyderabad", "2026-08-01")[0]
    assert f5.entity_type == "person"
    assert f5.attribute == "location"
    assert f5.value == "Hyderabad"

    f6 = extract_rules("I use a ps5", "2026-08-01")[0]
    assert f6.entity is None and f6.attribute is None


def test_relative_date_resolution() -> None:
    facts = extract_rules("Server A uses Python 3.11 last week", ingest_timestamp="2026-06-10T12:00:00")
    assert facts[0].timestamp.startswith("2026-06-03")


def test_adapters_formats() -> None:
    text_facts = from_text("Server A is running Python 3.12", source="engineer_note", timestamp="2026-08-01", use_llm=False)
    assert len(text_facts) == 1
    assert text_facts[0].extractor == "rules"

    json_facts = from_json_config({"Server A": {"python": "3.10", "open_port": ["80", "443"]}}, timestamp="2026-01-10")
    assert len(json_facts) == 3
    assert {f.attribute for f in json_facts} == {"python_version", "open_port"}

    csv_facts = from_csv("entity,attribute,value,scope\nServer A,os,Ubuntu 22.04,prod\n", timestamp="2026-01-10")
    assert csv_facts[0].attribute == "os"
    assert csv_facts[0].scope == "prod"

    log_facts = from_log_line("2026-06-10 deploy server-a python=3.12 scope=prod")
    assert log_facts[0].entity == "server-a"
    assert log_facts[0].attribute == "python_version"
    assert log_facts[0].value == "3.12"
    assert log_facts[0].timestamp == "2026-06-10"
    assert log_facts[0].scope == "prod"


def test_entity_resolution_and_merge(conn: sqlite3.Connection) -> None:
    assert normalize_entity_name("The server_a") == "server a"
    id1 = resolve_entity(conn, "Server A", entity_type="server")
    id2 = resolve_entity(conn, "server-a")
    assert id1 == id2

    # Fuzzy match for longer entity names with minor typo
    rep_id = resolve_entity(conn, "Reports Service", entity_type="service")
    assert find_entity_id(conn, "Report Service") == rep_id

    # Manual alias merge ("srv-a" -> "Server A") transfers existing memories
    srv_id = resolve_entity(conn, "srv-a", entity_type="server")
    assert srv_id != id1
    insert_memory(
        conn,
        MemoryRecord(
            entity_id=srv_id,
            attribute="os",
            value="Debian 12",
            value_normalized="debian 12",
            valid_from="2026-01-01",
            recorded_at=now_iso(),
            status="current",
            confidence=0.9,
            source="config_file",
            source_trust=1.0,
        ),
    )
    merged_id = merge_aliases(conn, "srv-a", "Server A")
    assert merged_id == id1
    assert find_entity_id(conn, "srv-a") == id1
    row = conn.execute("SELECT entity_id FROM memories WHERE value = 'Debian 12'").fetchone()
    assert row["entity_id"] == id1
