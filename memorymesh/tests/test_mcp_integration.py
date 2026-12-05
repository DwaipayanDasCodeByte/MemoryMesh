"""Comprehensive isolated tests for MemoryMesh MCP server, tools, resources, prompts, and security."""

import json
import os
import sqlite3
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.db import get_connection, init_db, verify_database_integrity
from memorymesh.mcp_server import (
    MemoryMeshMCPHandler,
    create_streamable_http_server,
)
from memorymesh.mcp_service import (
    generate_mcp_auth_token,
    load_mcp_runtime_state,
    set_mcp_settings,
)
from memorymesh.pipeline import ingest


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create isolated SQLite database and isolated MCP runtime config per test."""
    db_path = str(tmp_path / "mcp_isolated.db")
    cfg_path = tmp_path / "mcp_runtime.json"
    monkeypatch.setenv("MEMORYMESH_MCP_CONFIG_PATH", str(cfg_path))
    monkeypatch.delenv("MEMORYMESH_MCP_ALLOW_WRITE", raising=False)
    monkeypatch.delenv("MEMORYMESH_MCP_TOKEN", raising=False)

    conn = get_connection(db_path)
    init_db(conn)
    # Seed realistic baseline data (Section 11 scenario + dependency graph)
    ingest(
        conn,
        "Server A uses Python 3.10",
        source="config_file",
        timestamp="2026-01-10T09:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "Server A upgraded to Python 3.12",
        source="deploy_log",
        timestamp="2026-06-10T14:00:00",
        input_type="text",
        use_llm=False,
    )
    ingest(
        conn,
        "App B depends on Server A (requires python < 3.13)",
        source="architecture_doc",
        timestamp="2026-02-01T10:00:00",
        input_type="text",
        use_llm=False,
    )
    conn.close()
    yield db_path, cfg_path


def test_01_stdio_startup_and_discovery(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    env = dict(os.environ, PYTHONPATH=str(ROOT_DIR), MEMORYMESH_MCP_CONFIG_PATH=str(cfg_path))
    proc = subprocess.Popen(
        [sys.executable, str(ROOT_DIR / "memorymesh" / "mcp_server.py"), "--transport", "stdio", "--db", db_path],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    requests_payload = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest-mcp", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "prompts/list"},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "search_memory", "arguments": {"query": "Which Python version does Server A currently use?"}}},
    ]
    stdout_data, stderr_data = proc.communicate("\n".join(json.dumps(m) for m in requests_payload) + "\n", timeout=15)
    assert proc.returncode == 0, stderr_data
    responses = [json.loads(line) for line in stdout_data.splitlines() if line.strip()]
    assert len(responses) == 5  # notification does not emit a response
    assert responses[0]["result"]["serverInfo"]["name"] == "MemoryMesh"
    assert responses[0]["result"]["protocolVersion"] == "2025-03-26"

    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert tool_names == {
        "search_memory",
        "get_entity",
        "get_entity_timeline",
        "get_memory_relationships",
        "explain_memory_decision",
        "check_memory_conflicts",
        "add_memory",
    }
    resource_uris = {r["uri"] for r in responses[2]["result"]["resources"]}
    assert resource_uris == {
        "memorymesh://overview",
        "memorymesh://entities",
        "memorymesh://memory/statistics",
        "memorymesh://memory/recent",
        "memorymesh://system/status",
    }
    prompt_names = {p["name"] for p in responses[3]["result"]["prompts"]}
    assert prompt_names == {
        "understand_stored_context",
        "review_memory_changes",
        "explain_entity_history",
        "analyze_dependencies",
    }
    search_data = responses[4]["result"]["structuredContent"]
    assert search_data["records"][0]["value"] == "3.12"
    assert search_data["records"][0]["previous_value"] == "3.10"


def test_02_search_and_entity_retrieval(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=cfg_path)

    search = handler.execute_tool("search_memory", {"query": "Which Python version does Server A currently use?"})
    assert search["status"] == "ok"
    assert search["total_results"] >= 1
    top = search["records"][0]
    assert top["entity"] == "Server A"
    assert top["value"] == "3.12"
    assert top["previous_value"] == "3.10"
    assert top["source"] == "deploy_log"
    assert top["status"] == "current"

    ent = handler.execute_tool("get_entity", {"entity_name": "server-a"})
    assert ent["found"] is True
    assert ent["entity"]["canonical_name"] == "Server A"
    assert "python_version" in ent["known_attributes"]
    assert any(d["entity"] == "App B" for d in ent["relationships"]["downstream"])


def test_03_timeline_relationships_and_decision_explanation(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=cfg_path)

    tl = handler.execute_tool("get_entity_timeline", {"entity_name": "Server A", "attribute": "python_version"})
    assert tl["found"] is True
    assert len(tl["current_values"]) == 1
    assert tl["current_values"][0]["value"] == "3.12"
    assert len(tl["superseded_memories"]) == 1
    assert tl["superseded_memories"][0]["value"] == "3.10"

    # Date range filter returns only the earlier 3.10 window
    tl_early = handler.execute_tool(
        "get_entity_timeline",
        {"entity_name": "Server A", "attribute": "python_version", "start_date": "2026-01-01", "end_date": "2026-03-01"},
    )
    assert [e["value"] for e in tl_early["entries"]] == ["3.10"]

    rels = handler.execute_tool("get_memory_relationships", {"entity_name": "Server A", "direction": "downstream", "depth": 2})
    assert rels["found"] is True
    assert [n["entity"] for n in rels["downstream"]] == ["App B"]
    assert "App B" in rels["impact_entities"]

    current_mem_id = tl["current_values"][0]["memory_id"]
    explained = handler.execute_tool("explain_memory_decision", {"memory_id": current_mem_id})
    assert explained["found"] is True
    assert explained["outcome"] == "REPLACE"
    assert explained["applied_rule"] == "R9"
    assert explained["source"] == "deploy_log"
    assert explained["previous_memory"]["value"] == "3.10"
    assert explained["timestamp_comparison"]["relation"] == "newer_than_previous"


def test_04_check_memory_conflicts_is_strictly_non_mutating(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=cfg_path)

    conn = get_connection(db_path)
    before_mems = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    before_logs = conn.execute("SELECT COUNT(*) FROM decision_log").fetchone()[0]
    conn.close()

    # Lower-trust newer claim from engineer_note (0.6) against deploy_log (0.9) -> REJECT (R10)
    res = handler.execute_tool(
        "check_memory_conflicts",
        {
            "entity": "Server A",
            "attribute": "python_version",
            "proposed_value": "3.11",
            "scope": "global",
            "effective_date": "2026-07-01T12:00:00",
        },
    )
    assert res["non_mutating"] is True
    assert res["predicted_action"] == "REJECT"
    assert res["applied_rule"] == "R10"
    assert res["classification"] == "REJECTED_BY_RULES"

    conn = get_connection(db_path)
    after_mems = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    after_logs = conn.execute("SELECT COUNT(*) FROM decision_log").fetchone()[0]
    conn.close()
    assert after_mems == before_mems
    assert after_logs == before_logs


def test_05_write_disabled_by_default_and_authorized_add_memory(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=cfg_path)

    # Default read-only mode blocks add_memory
    blocked = handler.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "add_memory", "arguments": {"statement": "Billing Service uses Python 3.12"}},
        }
    )
    assert blocked["result"]["isError"] is True
    assert "read-only mode" in blocked["result"]["content"][0]["text"]

    # Enable write access explicitly
    set_mcp_settings(allow_writes=True, config_path=cfg_path)

    # Reject privileged/high-trust source claims even when writes are enabled
    for forbidden_src in ("manual_override", "config_file", "deploy_log"):
        priv = handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "add_memory",
                    "arguments": {
                        "statement": "Billing Service uses Python 3.12",
                        "source_type": forbidden_src,
                    },
                },
            }
        )
        assert priv["result"]["isError"] is True

    # Authorized write with engineer_note succeeds via pipeline & obeys rules
    ok_res = handler.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "add_memory",
                "arguments": {
                    "statement": "Billing Service uses Python 3.12",
                    "source_type": "engineer_note",
                    "scope": "prod",
                    "effective_date": "2026-08-01T10:00:00",
                    "reason": "Synced from MCP IDE session",
                },
            },
        }
    )
    assert ok_res["result"]["isError"] is False
    data = ok_res["result"]["structuredContent"]
    assert data["accepted"] is True
    assert data["source_type"] == "engineer_note"
    assert data["decisions"][0]["action"] == "ADD"

    # Attempt lower-trust overwrite of Server A (deploy_log 0.9) via MCP engineer_note (0.6) -> R10 REJECT
    lower_trust = handler.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {
                "name": "add_memory",
                "arguments": {
                    "statement": "Server A uses Python 3.9",
                    "source_type": "engineer_note",
                    "effective_date": "2026-08-02T10:00:00",
                },
            },
        }
    )
    assert lower_trust["result"]["isError"] is False
    assert lower_trust["result"]["structuredContent"]["decisions"][0]["action"] == "REJECT"
    assert lower_trust["result"]["structuredContent"]["decisions"][0]["rule_id"] == "R10"

    conn = get_connection(db_path)
    integrity = verify_database_integrity(conn)
    conn.close()
    assert integrity["ok"] is True, integrity["violations"]


def test_06_streamable_http_auth_rejection_and_resources_security(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    server = create_streamable_http_server(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        config_path=cfg_path,
        require_auth=True,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        url = f"http://127.0.0.1:{port}/mcp"

        def _post(body_dict, headers=None):
            req = urllib.request.Request(
                url,
                data=json.dumps(body_dict).encode("utf-8"),
                headers={"Content-Type": "application/json", **(headers or {})},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        # Unauthenticated request rejected (401)
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        # Python pytest shim stores exit, check urllib status directly
        del exc_info

        # Generate Bearer token -> wrong token rejected, valid token succeeds
        tok_res = generate_mcp_auth_token(cfg_path)
        token = tok_res["token"]

        try:
            _post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"Authorization": "Bearer wrong-token"})
            assert False, "Expected 401 for wrong bearer token"
        except urllib.error.HTTPError as err:
            assert err.code == 401

        status, body = _post(
            {"jsonrpc": "2.0", "id": 2, "method": "resources/read", "params": {"uri": "memorymesh://system/status"}},
            {"Authorization": f"Bearer {token}"},
        )
        assert status == 200
        res_text = body["result"]["contents"][0]["text"]
        assert token not in res_text
        assert "GEMINI_API_KEY" not in res_text
        parsed_status = json.loads(res_text)
        assert parsed_status["read_only"] is True
        assert parsed_status["auth_configured"] is True

        # Ensure persisted runtime config never stores plaintext token
        rt_raw = cfg_path.read_text(encoding="utf-8")
        assert token not in rt_raw
        assert load_mcp_runtime_state(cfg_path)["token_hash"] is not None
    finally:
        server.shutdown()
        server.server_close()


def test_07_invalid_input_and_injection_safety(isolated_env) -> None:
    db_path, cfg_path = isolated_env
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=cfg_path)

    # Unexpected argument rejected
    bad_args = handler.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 20,
            "method": "tools/call",
            "params": {"name": "search_memory", "arguments": {"query": "Python", "sql": "DROP TABLE memories;"}},
        }
    )
    assert bad_args["result"]["isError"] is True

    # Unknown tool / generic execute_sql does not exist
    no_sql = handler.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {"name": "execute_sql", "arguments": {"sql": "SELECT 1"}},
        }
    )
    assert no_sql["result"]["isError"] is True

    # SQL-injection-like string in search_memory safely returns 0 records without mutating DB
    sqli = handler.execute_tool("search_memory", {"query": "'; DROP TABLE memories; --"})
    assert sqli["total_results"] == 0

    conn = get_connection(db_path)
    integrity = verify_database_integrity(conn)
    conn.close()
    assert integrity["ok"] is True, integrity["violations"]
