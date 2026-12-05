"""Comprehensive tests for all 4 MemoryMesh input formats (text, log, json, csv) and evaluation metrics."""

import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.adapters import MAX_INPUT_BYTES, from_csv, from_json_config, from_log_line, from_text
from memorymesh.db import get_connection, init_db
from memorymesh.evaluation import evaluate_input_formats, run_evaluation, run_my_data_evaluation
from memorymesh.pipeline import ingest
from memorymesh.temporal import get_current, get_history


@pytest.fixture
def conn(tmp_path: Path):
    c = get_connection(str(tmp_path / "formats_test.db"))
    init_db(c)
    yield c
    c.close()


def test_01_natural_text_pipeline_preserved(conn) -> None:
    d1 = ingest(conn, "Server A uses Python 3.10", "config_file", "2026-01-10T09:00:00", input_type="text", use_llm=False)
    assert len(d1) == 1
    assert d1[0].action == "ADD"

    d2 = ingest(conn, "Server A migrated to Python 3.12", "deploy_log", "2026-06-10T10:00:00", input_type="text", use_llm=False)
    assert len(d2) == 1
    assert d2[0].action == "REPLACE"

    hist = get_history(conn, "Server A", "python_version")
    assert [h["value"] for h in hist] == ["3.10", "3.12"]
    assert hist[0]["status"] == "historical" and hist[0]["valid_to"] is not None
    assert hist[1]["status"] == "current" and hist[1]["valid_to"] is None


def test_02_deployment_log_migration_and_kv_events(conn) -> None:
    facts = from_log_line(
        "2026-12-04 10:30:00 INFO Server-A migrated Python from 3.10 to 3.12",
        source="deploy_log",
    )
    assert len(facts) == 1
    assert facts[0].entity == "Server-A"
    assert facts[0].attribute == "python_version"
    assert facts[0].value == "3.12"
    assert facts[0].timestamp == "2026-12-04T10:30:00"
    assert facts[0].extractor == "structured"

    # Seed baseline and replace via deployment log
    ingest(conn, "Server-A uses Python 3.10", "config_file", "2026-12-01T09:00:00", input_type="text", use_llm=False)
    res = ingest(
        conn,
        "2026-12-04 10:30:00 INFO Server-A migrated Python from 3.10 to 3.12",
        "deploy_log",
        "2026-12-04T10:30:00",
        input_type="log",
        use_llm=False,
    )
    assert res[0].action == "REPLACE"
    assert res[0].previous_value == "3.10"

    # Bracketed ISO UTC log + scope + KV update
    kv_res = ingest(
        conn,
        "[2026-12-04T11:15:00Z] WARN deploy API-Gateway postgres=15.4 scope=production",
        "deploy_log",
        "2026-12-04T11:15:00",
        input_type="log",
        use_llm=False,
    )
    assert kv_res[0].action == "ADD"
    cur_pg = get_current(conn, "API-Gateway", "postgres_version", scope="prod")
    assert len(cur_pg) == 1 and cur_pg[0]["value"] == "15.4"


def test_03_deployment_log_multiline_and_failed_deploy_rejection(conn) -> None:
    # Establish active runtime first
    ingest(
        conn,
        "2026-12-04 09:00:00 INFO Server-A deployed Python 3.12",
        "deploy_log",
        "2026-12-04T09:00:00",
        input_type="log",
        use_llm=False,
    )
    # Failed deployment MUST NOT overwrite active memory
    fail_res = ingest(
        conn,
        "2026-12-04 09:30:00 ERROR Server-A migration to Python 3.13 failed; rolled back",
        "deploy_log",
        "2026-12-04T09:30:00",
        input_type="log",
        use_llm=False,
    )
    assert fail_res[0].action == "REJECT"
    assert fail_res[0].rule_id == "R0"
    cur = get_current(conn, "Server-A", "python_version")
    assert len(cur) == 1 and cur[0]["value"] == "3.12"

    # Multi-line log batch
    multi_res = ingest(
        conn,
        "2026-12-04 10:00:00 INFO Server-B upgraded to Python 3.12\n"
        "2026-12-04 10:05:00 INFO Server-B postgres=16.2 scope=staging",
        "deploy_log",
        "2026-12-04T10:00:00",
        input_type="log",
        use_llm=False,
    )
    assert len(multi_res) == 2
    assert all(d.action == "ADD" for d in multi_res)
    assert get_current(conn, "Server-B", "python_version")[0]["value"] == "3.12"
    assert get_current(conn, "Server-B", "postgres_version", scope="staging")[0]["value"] == "16.2"


def test_04_json_configuration_nested_array_and_null_handling(conn) -> None:
    nested_payload = json.dumps(
        {
            "server": "Server A",
            "environment": "production",
            "runtime": {"language": "Python", "version": "3.12"},
            "region": None,
        }
    )
    facts = from_json_config(nested_payload, source="config_file", timestamp="2026-12-04T10:00:00")
    assert len(facts) == 1
    assert facts[0].entity == "Server A"
    assert facts[0].attribute == "python_version"
    assert facts[0].value == "3.12"
    assert facts[0].scope == "prod"
    assert facts[0].extractor == "structured"

    # Seed older prod Python 3.10 then REPLACE via nested JSON, plus COEXIST with staging
    ingest(
        conn,
        json.dumps({"server": "Server A", "environment": "production", "python": "3.10"}),
        "config_file",
        "2026-12-01T10:00:00",
        input_type="json",
        use_llm=False,
    )
    rep = ingest(conn, nested_payload, "config_file", "2026-12-04T10:00:00", input_type="json", use_llm=False)
    assert rep[0].action == "REPLACE"
    assert rep[0].previous_value == "3.10"

    # Array of configs across multiple entities and scopes
    arr_payload = json.dumps(
        [
            {"server": "Server A", "environment": "staging", "runtime": {"language": "Python", "version": "3.13"}},
            {"server": "Server B", "environment": "production", "postgres": "15.4", "open_port": ["80", "443"]},
        ]
    )
    arr_res = ingest(conn, arr_payload, "config_file", "2026-12-04T11:00:00", input_type="json", use_llm=False)
    assert len(arr_res) == 4
    assert arr_res[0].action == "COEXIST"  # Server A staging coexists with Server A prod
    assert get_current(conn, "Server A", "python_version", scope="prod")[0]["value"] == "3.12"
    assert get_current(conn, "Server A", "python_version", scope="staging")[0]["value"] == "3.13"
    assert {r["value"] for r in get_current(conn, "Server B", "open_port", scope="prod")} == {"80", "443"}


def test_05_csv_tabular_and_eav_and_edge_cases(conn) -> None:
    tabular_csv = (
        "server,environment,language,version\n"
        "Server A,production,Python,3.12\n"
        "Server B,staging,Node.js,22\n"
    )
    facts = from_csv(tabular_csv, source="config_file", timestamp="2026-12-04T09:00:00")
    assert [(f.entity, f.attribute, f.value, f.scope) for f in facts] == [
        ("Server A", "python_version", "3.12", "prod"),
        ("Server B", "node_version", "22", "staging"),
    ]

    res = ingest(conn, tabular_csv, "config_file", "2026-12-04T09:00:00", input_type="csv", use_llm=False)
    assert len(res) == 2
    assert all(d.action == "ADD" for d in res)

    # Update Server A via EAV CSV with quoted value & special chars
    eav_csv = 'entity,attribute,value,scope\nServer A,os,"Ubuntu 22.04, LTS (x86_64)",production'
    eav_res = ingest(conn, eav_csv, "config_file", "2026-12-04T10:00:00", input_type="csv", use_llm=False)
    assert eav_res[0].action == "ADD"
    assert get_current(conn, "Server A", "os", scope="prod")[0]["value"] == "Ubuntu 22.04, LTS (x86_64)"

    # Sparse / missing trailing columns & empty cells
    sparse_csv = (
        "server,environment,python,postgres\n"
        "Server C,dev,3.11\n"
        "Server D,prod,,16.1"
    )
    sparse_res = ingest(conn, sparse_csv, "config_file", "2026-12-04T11:00:00", input_type="csv", use_llm=False)
    assert len(sparse_res) == 2
    assert get_current(conn, "Server C", "python_version", scope="dev")[0]["value"] == "3.11"
    assert get_current(conn, "Server D", "postgres_version", scope="prod")[0]["value"] == "16.1"


def test_06_error_handling_all_formats_and_conflict_reject(conn) -> None:
    # Empty inputs across all 4 formats
    for fmt in ("text", "log", "json", "csv"):
        d = ingest(conn, "   ", "config_file", "2026-12-04T12:00:00", input_type=fmt, use_llm=False)
        assert d[0].action == "REJECT" and d[0].rule_id == "INPUT_ERROR"

    # Unsupported format
    bad_fmt = ingest(conn, "<xml/>", "config_file", "2026-12-04T12:00:00", input_type="xml", use_llm=False)
    assert bad_fmt[0].action == "REJECT" and bad_fmt[0].rule_id == "INPUT_ERROR"

    # Invalid JSON / missing entity JSON
    assert ingest(conn, "{bad json", "config_file", "2026-12-04T12:00:00", input_type="json", use_llm=False)[0].rule_id == "INPUT_ERROR"
    assert ingest(conn, '{"environment":"prod","python":"3.12"}', "config_file", "2026-12-04T12:00:00", input_type="json", use_llm=False)[0].rule_id == "INPUT_ERROR"

    # Malformed / header-only / duplicate-header CSV
    assert ingest(conn, "server,python\n", "config_file", "2026-12-04T12:00:00", input_type="csv", use_llm=False)[0].rule_id == "INPUT_ERROR"
    assert ingest(conn, "server,server,python\nA,B,3.12", "config_file", "2026-12-04T12:00:00", input_type="csv", use_llm=False)[0].rule_id == "INPUT_ERROR"
    assert ingest(conn, "server,python\nA,3.12,extra", "config_file", "2026-12-04T12:00:00", input_type="csv", use_llm=False)[0].rule_id == "INPUT_ERROR"

    # Oversized payload (> 256 KB)
    big_text = "Server A uses Python 3.10. " * ((MAX_INPUT_BYTES // 20) + 10)
    big_res = ingest(conn, big_text, "config_file", "2026-12-04T12:00:00", input_type="text", use_llm=False)
    assert big_res[0].action == "REJECT" and big_res[0].rule_id == "INPUT_ERROR"

    # Low-trust stale claim via JSON must still trigger deterministic REJECT (R10/R4)
    ingest(conn, '{"server": "Server Z", "python": "3.12"}', "config_file", "2026-12-04T12:00:00", input_type="json", use_llm=False)
    stale = ingest(conn, '{"server": "Server Z", "python": "3.9"}', "chat_message", "2026-12-01T12:00:00", input_type="json", use_llm=False)
    assert stale[0].action == "REJECT" and stale[0].rule_id in ("R4", "R10")


def test_07_evaluation_suite_all_four_formats_and_my_data_replay(conn) -> None:
    # Ingest all 4 formats into live DB and verify read-only My Data Evaluation replays every one accurately
    ingest(conn, "Server A uses Python 3.10", "config_file", "2026-12-01T09:00:00", input_type="text", use_llm=False)
    ingest(conn, "2026-12-04 10:30:00 INFO Server A migrated Python from 3.10 to 3.12", "deploy_log", "2026-12-04T10:30:00", input_type="log", use_llm=False)
    ingest(conn, '{"server": "Server B", "environment": "production", "runtime": {"language": "Python", "version": "3.12"}}', "config_file", "2026-12-04T11:00:00", input_type="json", use_llm=False)
    ingest(conn, "server,environment,language,version\nServer C,staging,Node.js,22", "config_file", "2026-12-04T11:30:00", input_type="csv", use_llm=False)
    ingest(conn, "2026-12-04 12:00:00 ERROR Server A deployment to Python 3.13 failed", "deploy_log", "2026-12-04T12:00:00", input_type="log", use_llm=False)

    my_report = run_my_data_evaluation(conn, filter_kind="all", evaluate_all=True, force_refresh=True)
    assert my_report["empty_state"] is False
    assert my_report["verifiable_count"] == 5
    assert my_report["passed"] == 5
    assert my_report["status_counts"]["FAIL"] == 0

    # Verify standalone & regression-embedded 4-category Input Format benchmark
    fmt_bench = evaluate_input_formats(use_llm=False)
    assert set(fmt_bench["categories"].keys()) == {"text", "log", "json", "csv"}
    for key in ("text", "log", "json", "csv"):
        cat = fmt_bench["categories"][key]
        assert cat["total_cases"] == 5
        assert cat["passed_cases"] == 5
        assert cat["parsing_accuracy"] == 100.0
        assert cat["extraction_accuracy"] == 100.0
        assert cat["schema_validity"] == 100.0
        assert cat["error_rate"] == 0.0
        assert cat["avg_processing_ms"] >= 0.0

    reg_report = run_evaluation(use_llm=False)
    assert reg_report["passed"] == 13 and reg_report["total"] == 13
    assert "input_formats" in reg_report
    assert len(reg_report["input_formats"]["category_list"]) == 4
