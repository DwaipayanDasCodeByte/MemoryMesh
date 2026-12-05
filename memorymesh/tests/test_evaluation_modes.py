"""Comprehensive tests for Dual-Mode MemoryMesh Evaluation Suite (15 mandatory tests)."""

import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.conflicts import list_conflicts, resolve_conflict
from memorymesh.db import get_connection, init_db
from memorymesh.evaluation import (
    compute_data_fingerprint,
    evaluate_suite,
    invalidate_evaluation_cache,
    run_evaluation,
    run_my_data_evaluation,
)
from memorymesh.pipeline import ingest, manual_override, undo_manual_override


@pytest.fixture
def prod_conn(tmp_path: Path):
    invalidate_evaluation_cache()
    db_file = tmp_path / "prod_memorymesh.db"
    c = get_connection(str(db_file))
    init_db(c)
    yield c
    c.close()
    invalidate_evaluation_cache()


def _snapshot_all_tables(conn: sqlite3.Connection) -> dict[str, list[tuple[Any, ...]]]:
    tables = [
        "entities",
        "entity_aliases",
        "memories",
        "memory_sources",
        "dependencies",
        "decision_log",
        "conflicts",
    ]
    snap: dict[str, list[tuple[Any, ...]]] = {}
    for tbl in tables:
        rows = conn.execute(f"SELECT * FROM {tbl} ORDER BY id ASC").fetchall()
        snap[tbl] = [tuple(r[i] for i in range(len(r))) for r in rows]
    return snap


def test_01_existing_regression_scenarios_still_work() -> None:
    """1. Existing 13 regression scenarios and regression extras continue working."""
    report = run_evaluation(use_llm=False)
    assert report["mode"] == "regression"
    assert report["passed"] == 13
    assert report["total"] == 13
    assert report["pass_rate"] == 100.0
    assert report["metrics"]["historical_preservation"] == 100.0
    assert len(report["regression_extras"]) == 2
    assert all(item["verdict"] == "PASS" for item in report["regression_extras"])


def test_02_standard_regression_uses_isolated_memory_db(prod_conn: sqlite3.Connection) -> None:
    """2. Standard Regression runs in an isolated :memory: DB and never touches prod_conn."""
    ingest(prod_conn, "Server X uses Python 3.11", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    before = _snapshot_all_tables(prod_conn)

    report = evaluate_suite(mode="regression", conn=prod_conn, use_llm=False)
    after = _snapshot_all_tables(prod_conn)

    assert report["passed"] == 13
    assert before == after
    # Server X from prod_conn must not appear in Standard Regression scenarios
    assert all("Server X" not in rec["input_text"] for rec in report["records"])


def test_03_my_data_evaluation_identifies_newly_ingested_records(prod_conn: sqlite3.Connection) -> None:
    """3. My Data Evaluation discovers and verifies newly ingested live records."""
    ingest(prod_conn, "Server Z uses Python 3.12", source="config_file", timestamp="2026-05-01T10:00:00", use_llm=False)

    report = run_my_data_evaluation(prod_conn, use_llm=False)
    assert report["mode"] == "my_data"
    assert report["empty_state"] is False
    assert report["evaluated_count"] == 1
    assert report["verifiable_count"] == 1
    assert report["passed"] == 1
    assert report["pass_rate"] == 100.0
    rec = report["records"][0]
    assert rec["entity"] == "Server Z"
    assert rec["new_value"] == "3.12"
    assert rec["expected_outcome"] == "ADD"
    assert rec["actual_outcome"] == "ADD"
    assert rec["verdict"] == "PASS"


def test_04_newly_ingested_information_appears_immediately_after_refresh(prod_conn: sqlite3.Connection) -> None:
    """4. Newly ingested information is reflected immediately on refresh without stale scenarios."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-01T09:00:00", use_llm=False)
    first = run_my_data_evaluation(prod_conn, use_llm=False)
    assert first["evaluated_count"] == 1

    ingest(prod_conn, "Server B uses Node.js 22", source="deploy_log", timestamp="2026-02-01T09:00:00", use_llm=False)
    second = run_my_data_evaluation(prod_conn, force_refresh=True, use_llm=False)
    assert second["cache_hit"] is False
    assert second["evaluated_count"] == 2
    entities = {r["entity"] for r in second["records"]}
    assert entities == {"Server A", "Server B"}


def test_05_updated_memories_replace_and_modify_evaluated_accurately(prod_conn: sqlite3.Connection) -> None:
    """5. Updated memories (REPLACE / MODIFY) are replayed against prior state and verified historical."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    ingest(prod_conn, "Server A migrated to Python 3.12", source="deploy_log", timestamp="2026-06-10T10:00:00", use_llm=False)
    ingest(prod_conn, "Server D uses Postgres 15", source="architecture_doc", timestamp="2026-02-01T10:00:00", use_llm=False)
    ingest(prod_conn, "Server D uses Postgres 15.4", source="deploy_log", timestamp="2026-03-01T10:00:00", use_llm=False)

    report = run_my_data_evaluation(prod_conn, filter_kind="replacements", use_llm=False)
    assert report["evaluated_count"] == 2
    assert report["passed"] == 2
    assert report["metrics"]["historical_preservation"] == 100.0
    actions = {r["actual_outcome"] for r in report["records"]}
    assert actions == {"REPLACE", "MODIFY"}


def test_06_rejected_information_evaluated_accurately(prod_conn: sqlite3.Connection) -> None:
    """6. Rejected claims (low-trust R10, stale R4, junk R0) are evaluated and verified."""
    ingest(prod_conn, "Server A uses Python 3.12", source="config_file", timestamp="2026-06-01T10:00:00", use_llm=False)
    ingest(prod_conn, "Server A uses Python 3.9", source="chat_message", timestamp="2026-06-02T10:00:00", use_llm=False)
    ingest(prod_conn, "Server A uses Python 3.10", source="engineer_note", timestamp="2026-01-01T10:00:00", use_llm=False)
    ingest(prod_conn, "Something vague happened yesterday", source="engineer_note", timestamp="2026-06-03T10:00:00", use_llm=False)

    report = run_my_data_evaluation(prod_conn, filter_kind="rejections", use_llm=False)
    assert report["evaluated_count"] == 3
    assert report["passed"] == 3
    assert all(r["expected_outcome"] == "REJECT" and r["verdict"] == "PASS" for r in report["records"])


def test_07_coexisting_memories_evaluated_accurately(prod_conn: sqlite3.Connection) -> None:
    """7. Coexisting scoped and multi-valued memories are evaluated accurately."""
    ingest(prod_conn, "Server A uses Python 3.12", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    ingest(prod_conn, "Staging uses Python 3.10", source="engineer_note", timestamp="2026-01-11T09:00:00", use_llm=False)
    ingest(prod_conn, "Server A installed_package is numpy", source="config_file", timestamp="2026-01-12T09:00:00", use_llm=False)
    ingest(prod_conn, "Server A installed_package is pandas", source="config_file", timestamp="2026-01-13T09:00:00", use_llm=False)

    report = run_my_data_evaluation(prod_conn, filter_kind="coexisting", use_llm=False)
    assert report["evaluated_count"] == 2
    assert report["passed"] == 2
    assert all(r["expected_outcome"] == "COEXIST" and r["verdict"] == "PASS" for r in report["records"])


def test_08_manual_overrides_evaluated_accurately(prod_conn: sqlite3.Connection) -> None:
    """8. Manual overrides (including force_replace and system_confidence) are evaluated accurately."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    manual_override(
        prod_conn,
        entity="Server A",
        attribute="python_version",
        value="3.11-custom",
        scope="global",
        timestamp="2026-02-01T10:00:00",
        asserted_by="Alice",
        reason="Verified hotfix runtime",
        force_replace=True,
        system_confidence=0.35,
    )

    report = run_my_data_evaluation(prod_conn, filter_kind="manual_overrides", use_llm=False)
    assert report["evaluated_count"] == 1
    assert report["passed"] == 1
    rec = report["records"][0]
    assert rec["source"] == "manual_override"
    assert rec["expected_outcome"] == "REPLACE"
    assert rec["verdict"] == "PASS"


def test_09_undo_operations_evaluated_accurately(prod_conn: sqlite3.Connection) -> None:
    """9. Undo manual override and blocked undo operations are evaluated and verified."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    ov = manual_override(
        prod_conn,
        entity="Server A",
        attribute="python_version",
        value="3.11-temp",
        scope="global",
        timestamp="2026-02-01T10:00:00",
        asserted_by="Bob",
        reason="Temporary pin",
        force_replace=True,
    )
    undo_manual_override(
        prod_conn,
        memory_id=int(ov.memory_id),  # type: ignore[arg-type]
        undone_by="Bob",
        reason="Revert temporary pin",
        effective_time="2026-02-02T10:00:00",
    )
    # Second undo attempt on already-historical override is safely blocked
    with pytest.raises(ValueError, match="Undo blocked"):
        undo_manual_override(
            prod_conn,
            memory_id=int(ov.memory_id),  # type: ignore[arg-type]
            undone_by="Bob",
            reason="Duplicate undo",
            effective_time="2026-02-03T10:00:00",
        )

    report = run_my_data_evaluation(prod_conn, filter_kind="undo_operations", use_llm=False)
    assert report["evaluated_count"] == 2
    assert report["passed"] == 2
    rules = {r["rule_id"]: r["verdict"] for r in report["records"]}
    assert rules == {"MANUAL_UNDO": "PASS", "UNDO_BLOCKED": "PASS"}


def test_10_evaluation_never_modifies_production_database(prod_conn: sqlite3.Connection) -> None:
    """10. My Data Evaluation is strictly read-only and never modifies prod_conn."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    ingest(prod_conn, "Server A migrated to Python 3.12", source="deploy_log", timestamp="2026-06-10T10:00:00", use_llm=False)
    manual_override(
        prod_conn,
        entity="Server A",
        attribute="owner",
        value="Platform SRE",
        scope="global",
        timestamp="2026-06-11T10:00:00",
        asserted_by="Alice",
        reason="Confirm ownership",
    )
    before = _snapshot_all_tables(prod_conn)
    fp_before = compute_data_fingerprint(prod_conn)

    run_my_data_evaluation(prod_conn, evaluate_all=True, force_refresh=True, use_llm=False)

    after = _snapshot_all_tables(prod_conn)
    fp_after = compute_data_fingerprint(prod_conn)
    assert before == after
    assert fp_before == fp_after


def test_11_cache_invalidates_when_relevant_data_changes(prod_conn: sqlite3.Connection) -> None:
    """11. Repeated call hits cache on unchanged DB, and invalidates immediately when data changes."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)

    r1 = run_my_data_evaluation(prod_conn, use_llm=False)
    r2 = run_my_data_evaluation(prod_conn, use_llm=False)
    assert r1["cache_hit"] is False
    assert r2["cache_hit"] is True
    assert r2["data_fingerprint"] == r1["data_fingerprint"]

    # Mutate live DB -> fingerprint changes -> cache automatically invalidates
    ingest(prod_conn, "Server A migrated to Python 3.12", source="deploy_log", timestamp="2026-06-10T10:00:00", use_llm=False)
    r3 = run_my_data_evaluation(prod_conn, use_llm=False)
    assert r3["cache_hit"] is False
    assert r3["data_fingerprint"] != r1["data_fingerprint"]
    assert r3["evaluated_count"] == 2


def test_12_empty_datasets_never_fall_back_to_scenarios(prod_conn: sqlite3.Connection) -> None:
    """12. Empty DB or empty filter results produce honest empty_state without falling back to SCENARIOS."""
    empty_db_report = run_my_data_evaluation(prod_conn, use_llm=False)
    assert empty_db_report["empty_state"] is True
    assert empty_db_report["evaluated_count"] == 0
    assert empty_db_report["pass_rate"] is None
    assert empty_db_report["records"] == []
    assert empty_db_report["scenarios"] == []
    assert all(v is None for v in empty_db_report["metrics"].values())

    # Add one non-undo record, then filter for undo_operations -> still empty_state
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    empty_filter_report = run_my_data_evaluation(prod_conn, filter_kind="undo_operations", use_llm=False)
    assert empty_filter_report["empty_state"] is True
    assert empty_filter_report["evaluated_count"] == 0
    assert empty_filter_report["pass_rate"] is None


def test_13_unverifiable_expected_outcomes_not_auto_passed(prod_conn: sqlite3.Connection) -> None:
    """13. Unverifiable records (CONFLICT_RESOLVE, offline gemini extraction, missing metadata) are marked NOT_VERIFIABLE."""
    # Trigger a conflict and resolve it manually (CONFLICT_RESOLVE)
    ingest(prod_conn, "Server C uses Node 18", source="architecture_doc", timestamp="2026-04-01T12:00:00", use_llm=False)
    ingest(prod_conn, "Server C uses Node 20", source="architecture_doc", timestamp="2026-04-01T12:00:00", use_llm=False)
    conflicts = list_conflicts(prod_conn, status="open")
    assert len(conflicts) == 1
    resolve_conflict(prod_conn, conflicts[0]["id"], "B")

    # Insert a decision_log row simulating an offline Gemini extraction that rules cannot extract
    prod_conn.execute(
        """
        INSERT INTO decision_log (timestamp, input_text, action, rule_id, reason, memory_id, affected_memory_ids, extractor)
        VALUES ('2026-04-02T10:00:00', 'Gemini inferred subtle cluster topology change', 'ADD', 'R1', 'Gemini extraction', NULL, '[]', 'gemini')
        """
    )
    prod_conn.commit()

    report = run_my_data_evaluation(prod_conn, evaluate_all=True, use_llm=False)
    resolve_rec = next(r for r in report["records"] if r["rule_id"] == "HUMAN_RESOLVE")
    gemini_rec = next(r for r in report["records"] if "cluster topology" in r["input_text"])
    assert resolve_rec["verdict"] == "NOT_VERIFIABLE"
    assert resolve_rec["expected_outcome"] == "Not independently verified"
    assert gemini_rec["verdict"] == "NOT_VERIFIABLE"
    assert gemini_rec["expected_outcome"] == "Not independently verified"
    assert report["status_counts"]["NOT_VERIFIABLE"] >= 2


def test_14_metrics_use_actual_verifiable_results_and_detect_failures(prod_conn: sqlite3.Connection) -> None:
    """14. Metrics reflect actual verifiable outcomes, return None for unmeasured metrics, and detect DB corruption as FAIL."""
    ingest(prod_conn, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
    # Only ADD occurred -> historical_preservation & conflict_detection_accuracy have denominator 0 -> must be None
    clean_report = run_my_data_evaluation(prod_conn, use_llm=False)
    assert clean_report["metrics"]["historical_preservation"] is None
    assert clean_report["metrics"]["conflict_detection_accuracy"] is None
    assert clean_report["metrics"]["resolution_decision_accuracy"] == 100.0
    assert clean_report["metric_details"]["historical_preservation"]["status"] == "insufficient_data"

    # Now add a replacement and intentionally corrupt the superseded row to verify FAIL detection
    ingest(prod_conn, "Server A migrated to Python 3.12", source="deploy_log", timestamp="2026-06-10T10:00:00", use_llm=False)
    prod_conn.execute("UPDATE memories SET status = 'current', valid_to = NULL WHERE value = '3.10'")
    prod_conn.commit()

    corrupted_report = run_my_data_evaluation(prod_conn, use_llm=False)
    replace_rec = next(r for r in corrupted_report["records"] if r["actual_outcome"] == "REPLACE")
    assert replace_rec["verdict"] == "FAIL"
    assert corrupted_report["pass_rate"] is not None
    assert corrupted_report["pass_rate"] < 100.0
    assert corrupted_report["metrics"]["historical_preservation"] == 0.0


def test_15_backward_compatibility_with_evaluate_suite_dispatcher(prod_conn: sqlite3.Connection) -> None:
    """15. evaluate_suite dispatcher preserves default regression behavior and switches cleanly to my_data."""
    reg = evaluate_suite(mode="regression")
    assert reg["passed"] == 13
    assert reg["total"] == 13
    assert reg["pass_rate"] == 100.0

    ingest(prod_conn, "Server K uses Python 3.12", source="config_file", timestamp="2026-05-01T10:00:00", use_llm=False)
    live = evaluate_suite(mode="my_data", conn=prod_conn, filter_kind="latest")
    assert live["mode"] == "my_data"
    assert live["evaluated_count"] == 1
    assert live["records"][0]["entity"] == "Server K"
