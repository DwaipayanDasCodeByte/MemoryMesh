"""Tests for strict entity normalization, borderline alias suggestions, self-loop guards, and 2-node cycles."""

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.config import ENTITY_SUGGESTION_MAX_SCORE, ENTITY_SUGGESTION_MIN_SCORE
from memorymesh.db import (
    dismiss_entity_alias_suggestion,
    get_all_decisions,
    get_all_dependencies,
    get_all_entities,
    get_connection,
    init_db,
    list_entity_alias_suggestions,
    update_entity_type,
    verify_database_integrity,
)
from memorymesh.entities import (
    find_entity_id,
    merge_aliases,
    normalize_entity_name,
    resolve_entity,
    resolve_entity_with_details,
)
from memorymesh.extractor import infer_entity_type
from memorymesh.graph import build_graph, detect_cycle_info, impact_of_change
from memorymesh.pipeline import ingest


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    connection = get_connection(str(tmp_path / "entity_cycles_test.db"))
    init_db(connection)
    yield connection
    connection.close()


def test_normalization_and_singularization(conn: sqlite3.Connection) -> None:
    assert normalize_entity_name("Billing Server") == "billing server"
    assert normalize_entity_name("billing-server") == "billing server"
    assert normalize_entity_name("Billing_Server") == "billing server"
    assert normalize_entity_name("the billing server") == "billing server"
    assert normalize_entity_name("Reports Service") == "report service"
    assert normalize_entity_name("Report Service") == "report service"
    assert normalize_entity_name("postgres") == "postgres"
    assert normalize_entity_name("redis") == "redis"

    b1 = resolve_entity(conn, "Billing Server", entity_type="server")
    b2 = resolve_entity(conn, "billing-server")
    b3 = resolve_entity(conn, "Billing_Server")
    b4 = resolve_entity(conn, "the billing server")
    assert b1 == b2 == b3 == b4
    assert len(get_all_entities(conn)) == 1


def test_similar_distinct_names_never_auto_merge_and_record_suggestions(conn: sqlite3.Connection) -> None:
    report_id, report_trace = resolve_entity_with_details(conn, "Report Service", entity_type="service")
    assert report_trace["method"] == "new"

    # Score("export service", "report service") = 26/28 = 0.9286 -> within suggestion range, NOT merged
    export_id, export_trace = resolve_entity_with_details(conn, "Export Service", entity_type="service")
    assert export_id != report_id
    assert export_trace["matched_entity"] == "new"
    assert export_trace["method"] == "suggestion"
    assert export_trace["suggested_entity"] == "Report Service"
    assert ENTITY_SUGGESTION_MIN_SCORE <= export_trace["similarity_score"] <= ENTITY_SUGGESTION_MAX_SCORE

    pending = list_entity_alias_suggestions(conn, status="pending")
    assert len(pending) == 1
    assert pending[0]["entity_name"] == "Export Service"
    assert pending[0]["suggested_entity_name"] == "Report Service"

    # Server A vs Server B -> distinct entities
    sa_id = resolve_entity(conn, "Server A", entity_type="server")
    sb_id, sb_trace = resolve_entity_with_details(conn, "Server B", entity_type="server")
    assert sb_id != sa_id
    assert sb_trace["matched_entity"] == "new"

    # Very high similarity (> max suggestion threshold) still never auto-merges
    auth_id = resolve_entity(conn, "Auth Service", entity_type="service")
    oauth_id, oauth_trace = resolve_entity_with_details(conn, "Oauth Service", entity_type="service")
    assert oauth_id != auth_id
    assert oauth_trace["matched_entity"] == "new"

    # Low similarity (< min suggestion threshold) creates new entity with NO suggestion
    pune_id = resolve_entity(conn, "Store Pune", entity_type="other")
    mumbai_id, mumbai_trace = resolve_entity_with_details(conn, "Store Mumbai", entity_type="other")
    assert mumbai_id != pune_id
    assert mumbai_trace["method"] == "new"
    assert mumbai_trace["suggested_entity"] is None


def test_csv_two_node_cycle_preserves_both_entities_and_impact_is_safe(conn: sqlite3.Connection) -> None:
    csv_payload = (
        "entity,attribute,value\n"
        "Report Service,depends_on,Export Service\n"
        "Export Service,depends_on,Report Service\n"
    )
    decisions = ingest(
        conn,
        csv_payload,
        source="architecture_doc",
        timestamp="2026-08-01",
        input_type="csv",
        use_llm=False,
    )
    assert len(decisions) == 2
    assert all(d.action in ("ADD", "COEXIST") for d in decisions)

    entities = get_all_entities(conn)
    names = {e["canonical_name"] for e in entities}
    assert names == {"Report Service", "Export Service"}
    assert all(e["type"] == "service" for e in entities)

    deps = get_all_dependencies(conn)
    pairs = {(d["from_name"], d["to_name"]) for d in deps}
    assert pairs == {
        ("Report Service", "Export Service"),
        ("Export Service", "Report Service"),
    }
    assert all(d["from_entity_id"] != d["to_entity_id"] for d in deps)

    graph = build_graph(conn)
    assert set(graph.nodes) == {"Report Service", "Export Service"}
    assert set(graph.edges()) == {
        ("Report Service", "Export Service"),
        ("Export Service", "Report Service"),
    }

    cycle_nodes, cycle_edges = detect_cycle_info(graph)
    assert cycle_nodes == {"Report Service", "Export Service"}
    assert cycle_edges == {
        ("Report Service", "Export Service"),
        ("Export Service", "Report Service"),
    }

    # Impact traversal must terminate cleanly and never include the target entity itself
    assert impact_of_change(conn, "Report Service") == ["Export Service"]
    assert impact_of_change(conn, "Export Service") == ["Report Service"]

    integrity = verify_database_integrity(conn)
    assert integrity["ok"] is True, integrity["violations"]


def test_self_dependency_guards_and_alias_warning(conn: sqlite3.Connection) -> None:
    # Identical name self-loop rejected without creating entities or edges
    d_self = ingest(
        conn,
        "Checkout Page depends on Checkout Page",
        source="architecture_doc",
        timestamp="2026-08-01",
        input_type="text",
        use_llm=False,
    )
    assert len(d_self) == 1
    assert d_self[0].action == "REJECT"
    assert d_self[0].rule_id == "R0"
    assert "self-dependency ignored" in d_self[0].reason.lower()
    assert len(get_all_dependencies(conn)) == 0
    assert find_entity_id(conn, "Checkout Page") is None

    # Alias-resolved self-loop rejected with explicit alias warning
    ingest(
        conn,
        "Server A uses Python 3.12",
        source="config_file",
        timestamp="2026-08-01",
        input_type="text",
        use_llm=False,
    )
    merge_aliases(conn, "srv-a", "Server A")

    d_alias = ingest(
        conn,
        "srv-a depends on Server A",
        source="architecture_doc",
        timestamp="2026-08-02",
        input_type="text",
        use_llm=False,
    )
    assert len(d_alias) == 1
    assert d_alias[0].action == "REJECT"
    assert d_alias[0].rule_id == "R0"
    assert "self-dependency ignored" in d_alias[0].reason.lower()
    assert any("matched alias" in w.lower() for w in d_alias[0].warnings)
    assert len(get_all_dependencies(conn)) == 0


def test_non_destructive_merge_dismiss_and_entity_type_override(conn: sqlite3.Connection) -> None:
    ingest(
        conn,
        "Billing Server uses Python 3.11",
        source="config_file",
        timestamp="2026-08-01",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "Billing Node os is Ubuntu 22.04",
        source="config_file",
        timestamp="2026-08-01",
        input_type="text",
        use_llm=False,
    )
    total_rows_before = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    assert total_rows_before == 2

    target_id = merge_aliases(conn, "Billing Node", "Billing Server")
    assert find_entity_id(conn, "Billing Node") == target_id

    # Non-destructive: entity row is preserved with merged_into, never deleted
    total_rows_after = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    assert total_rows_after == total_rows_before
    active_entities = get_all_entities(conn, include_merged=False)
    assert [e["canonical_name"] for e in active_entities] == ["Billing Server"]

    merged_row = conn.execute("SELECT merged_into FROM entities WHERE canonical_name = 'Billing Node'").fetchone()
    assert merged_row["merged_into"] == target_id

    # Audit log entry created for ALIAS_MERGE
    decisions = get_all_decisions(conn)
    assert any(d["rule_id"] == "ALIAS_MERGE" and d["action"] == "MODIFY" for d in decisions)

    # Dismiss suggestion ("Keep separate")
    resolve_entity(conn, "Report Service", entity_type="service")
    resolve_entity(conn, "Export Service", entity_type="service")
    pending = list_entity_alias_suggestions(conn, status="pending")
    assert len(pending) == 1
    dismissed = dismiss_entity_alias_suggestion(conn, pending[0]["id"])
    assert dismissed["status"] == "dismissed"
    assert list_entity_alias_suggestions(conn, status="pending") == []

    # Manual entity type override updates active entity and logs decision
    updated = update_entity_type(conn, "Export Service", "database")
    assert updated["type"] == "database"
    exp_row = next(e for e in get_all_entities(conn) if e["canonical_name"] == "Export Service")
    assert exp_row["type"] == "database"

    integrity = verify_database_integrity(conn)
    assert integrity["ok"] is True, integrity["violations"]


def test_isolated_deprecated_entity_type_hints_and_resolution_trace(conn: sqlite3.Connection) -> None:
    assert infer_entity_type("Redis Cache") == "cache"
    assert infer_entity_type("Users DB") == "database"
    assert infer_entity_type("Checkout Portal") == "app"
    assert infer_entity_type("Payment Gateway") == "service"
    assert infer_entity_type("Auth Server") == "server"

    decisions = ingest(
        conn,
        "Legacy Printer Service is deprecated",
        source="engineer_note",
        timestamp="2026-08-01",
        input_type="text",
        use_llm=False,
    )
    assert len(decisions) == 1
    assert decisions[0].action == "ADD"
    trace = decisions[0].metadata.get("entity_resolution")
    assert trace is not None
    assert trace["input_name"] == "Legacy Printer Service"
    assert trace["method"] == "new"
    assert trace["matched_entity"] == "new"

    graph = build_graph(conn)
    assert "Legacy Printer Service" in graph.nodes
    assert graph.nodes["Legacy Printer Service"]["entity_type"] == "service"
    assert graph.number_of_edges() == 0

    integrity = verify_database_integrity(conn)
    assert integrity["ok"] is True, integrity["violations"]
