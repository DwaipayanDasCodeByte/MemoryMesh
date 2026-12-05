"""JSON CLI bridge exposing full MemoryMesh operations and SQLite overview metrics to server.ts."""

import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from data.scenarios import SCENARIOS
from memorymesh.config import GEMINI_MODEL, SOURCE_TRUST
from memorymesh.conflicts import list_conflicts, resolve_conflict
from memorymesh.db import (
    dismiss_entity_alias_suggestion,
    get_all_decisions,
    get_all_dependencies,
    get_all_entities,
    get_connection,
    init_db,
    list_entity_alias_suggestions,
    reset,
    update_entity_type,
    verify_database_integrity,
)
from memorymesh.entities import merge_aliases
from memorymesh.evaluation import evaluate_suite, invalidate_evaluation_cache
from memorymesh.extractor import is_gemini_active
from memorymesh.graph import build_graph, detect_cycle_info, impact_of_change
from memorymesh.mcp_server import (
    HAS_OFFICIAL_MCP_SDK,
    MemoryMeshMCPHandler,
    PROMPT_DEFINITIONS,
    RESOURCE_DEFINITIONS,
    TOOL_DEFINITIONS,
)
from memorymesh.mcp_service import (
    MCP_ALLOWED_WRITE_SOURCES,
    MCP_SERVER_NAME,
    MCP_SERVER_VERSION,
    clear_mcp_activity,
    generate_mcp_auth_token,
    get_mcp_security_status,
    load_mcp_runtime_state,
    record_mcp_activity,
    revoke_mcp_auth_token,
    set_mcp_settings,
    verify_mcp_bearer_token,
)
from memorymesh.pipeline import ingest, manual_override, undo_manual_override
from memorymesh.retrieval import answer, query_memory
from memorymesh.temporal import get_history

DB_PATH = str(ROOT_DIR / "memorymesh.db")


def _export_mcp_status() -> dict[str, Any]:
    sec = get_mcp_security_status()
    rt = load_mcp_runtime_state()
    writes_on = bool(sec["allow_writes"])
    tools = [
        {
            "name": t["name"],
            "title": t["title"],
            "description": t["description"],
            "permission": t["permission"],
            "available": t["permission"] == "read" or writes_on,
        }
        for t in TOOL_DEFINITIONS
    ]
    return {
        "serverName": MCP_SERVER_NAME,
        "serverVersion": MCP_SERVER_VERSION,
        "status": "ready",
        "sdkMode": "official-mcp-sdk" if HAS_OFFICIAL_MCP_SDK else "builtin-mcp-jsonrpc-2.0",
        "hasOfficialSdk": HAS_OFFICIAL_MCP_SDK,
        "transports": ["stdio", "streamable-http"],
        "security": sec,
        "allowedWriteSources": list(MCP_ALLOWED_WRITE_SOURCES),
        "environment": {
            "pythonExecutable": sys.executable,
            "projectDir": str(ROOT_DIR),
            "mcpServerScript": str(ROOT_DIR / "memorymesh" / "mcp_server.py"),
            "workingDir": str(ROOT_DIR),
        },
        "tools": tools,
        "resources": RESOURCE_DEFINITIONS,
        "prompts": PROMPT_DEFINITIONS,
        "activity": (rt.get("activity_log") or [])[:50],
    }


def _export_state() -> dict[str, Any]:
    conn = get_connection(DB_PATH)
    init_db(conn)
    entities = get_all_entities(conn)
    dependencies = get_all_dependencies(conn)
    raw_decisions = get_all_decisions(conn)
    open_conflicts = list_conflicts(conn, status="open")
    resolved_conflicts = list_conflicts(conn, status="resolved")
    alias_suggestions = list_entity_alias_suggestions(conn, status="pending")
    graph = build_graph(conn)
    cycle_nodes, cycle_edges = detect_cycle_info(graph)

    memories_rows = conn.execute(
        """
        SELECT m.*, e.canonical_name AS entity_name,
               prev.value AS previous_value,
               (SELECT COUNT(*) FROM memory_sources ms WHERE ms.memory_id = m.id) AS source_count,
               EXISTS(SELECT 1 FROM memories child WHERE child.supersedes_id = m.id) AS later_superseded
        FROM memories m
        JOIN entities e ON m.entity_id = e.id
        LEFT JOIN memories prev ON m.supersedes_id = prev.id
        ORDER BY m.valid_from ASC, m.id ASC
        """
    ).fetchall()

    memories = []
    mem_by_id: dict[int, dict[str, Any]] = {}
    for r in memories_rows:
        item = dict(r)
        item["later_superseded"] = bool(item.get("later_superseded"))
        dl = conn.execute(
            """
            SELECT id, rule_id, reason, metadata_json
            FROM decision_log
            WHERE memory_id = ? AND rule_id != 'UNDO_BLOCKED'
            ORDER BY CASE WHEN rule_id = 'MANUAL' THEN 0 ELSE 1 END, id DESC
            LIMIT 1
            """,
            (item["id"],),
        ).fetchone()
        item["rule_id"] = dl["rule_id"] if dl else None
        item["reason"] = dl["reason"] if dl else ""
        item["decision_id"] = int(dl["id"]) if dl else None
        dl_meta = json.loads(dl["metadata_json"] or "{}") if dl and dl["metadata_json"] else {}
        item["override_reason"] = dl_meta.get("override_reason")
        item["override_decision_id"] = int(dl["id"]) if (dl and dl["rule_id"] == "MANUAL") else None
        item["override_metadata"] = dl_meta if dl_meta else None
        memories.append(item)
        mem_by_id[int(item["id"])] = item

    decisions = []
    action_breakdown: dict[str, int] = {
        "ADD": 0,
        "REPLACE": 0,
        "MODIFY": 0,
        "COEXIST": 0,
        "REJECT": 0,
        "PLAN": 0,
        "FLAG_CONFLICT": 0,
        "UNDO": 0,
    }
    for dec in raw_decisions:
        enriched = dict(dec)
        action = str(enriched.get("action") or "")
        action_breakdown[action] = action_breakdown.get(action, 0) + 1
        meta = enriched.get("metadata") or {}
        prev_val = meta.get("previous_value") if isinstance(meta, dict) else None
        prev_source = None
        affected = enriched.get("affected_memory_ids") or []
        mem_id = enriched.get("memory_id")
        if mem_id and int(mem_id) in mem_by_id:
            mem_row = mem_by_id[int(mem_id)]
            if prev_val is None:
                prev_val = mem_row.get("previous_value")
            sup_id = mem_row.get("supersedes_id")
            if sup_id and int(sup_id) in mem_by_id:
                prev_source = mem_by_id[int(sup_id)].get("source")
            if enriched.get("confidence") is None:
                enriched["confidence"] = mem_row.get("confidence")
            if enriched.get("system_confidence") is None:
                enriched["system_confidence"] = mem_row.get("system_confidence")
            if enriched.get("asserted_by") is None:
                enriched["asserted_by"] = mem_row.get("asserted_by")
            if enriched.get("source_trust") is None:
                enriched["source_trust"] = mem_row.get("source_trust")
            if enriched.get("valid_from") is None:
                enriched["valid_from"] = mem_row.get("valid_from")
            if enriched.get("valid_to") is None:
                enriched["valid_to"] = mem_row.get("valid_to")
        if not prev_val:
            for aid in affected:
                if aid != mem_id and int(aid) in mem_by_id:
                    prev_val = mem_by_id[int(aid)].get("value")
                    prev_source = mem_by_id[int(aid)].get("source")
                    break
        if isinstance(meta, dict) and meta.get("decision_type") in ("undo_override", "undo_blocked"):
            enriched["entity_name"] = enriched.get("entity_name") or meta.get("entity")
            enriched["attribute"] = enriched.get("attribute") or meta.get("attribute")
            enriched["value"] = meta.get("new_value") if meta.get("decision_type") == "undo_override" else enriched.get("value")
            enriched["asserted_by"] = enriched.get("asserted_by") or meta.get("undone_by")
            enriched["source"] = enriched.get("source") or "manual_override"
        enriched["previous_value"] = prev_val
        enriched["previous_source"] = prev_source
        decisions.append(enriched)

    attributes_by_entity: dict[str, list[str]] = {}
    for ent in entities:
        attrs = sorted({m["attribute"] for m in memories if m["entity_name"] == ent["canonical_name"]})
        attributes_by_entity[ent["canonical_name"]] = attrs

    nodes = [
        {
            "id": str(node),
            "label": str(node),
            "type": graph.nodes[node].get("entity_type", "other"),
            "dependents": impact_of_change(conn, str(node)),
            "in_cycle": str(node) in cycle_nodes,
        }
        for node in graph.nodes()
    ]
    edges = [
        {
            "from": str(u),
            "to": str(v),
            "relation": data.get("relation", "depends_on"),
            "compatibility_note": data.get("compatibility_note"),
            "in_cycle": (str(u), str(v)) in cycle_edges,
        }
        for u, v, data in graph.edges(data=True)
    ]

    status_breakdown = {
        "current": sum(1 for m in memories if m["status"] == "current"),
        "historical": sum(1 for m in memories if m["status"] == "historical"),
        "plan": sum(1 for m in memories if m["status"] == "plan"),
        "conflict": sum(1 for m in memories if m["status"] == "conflict"),
        "rejected": sum(1 for m in memories if m["status"] == "rejected"),
    }

    overview = {
        "total_memories": len(memories),
        "total_entities": len(entities),
        "active_memories": status_breakdown["current"],
        "historical_memories": status_breakdown["historical"],
        "uncertain_memories": status_breakdown["plan"],
        "rejected_memories": status_breakdown["rejected"],
        "detected_conflicts": len(open_conflicts) + len(resolved_conflicts),
        "open_conflicts": len(open_conflicts),
        "resolved_conflicts": len(resolved_conflicts),
        "memory_updates": action_breakdown.get("REPLACE", 0) + action_breakdown.get("MODIFY", 0),
        "status_breakdown": status_breakdown,
        "action_breakdown": action_breakdown,
        "recent_activity": decisions[:8],
    }

    conn.close()
    return {
        "geminiActive": is_gemini_active(),
        "geminiModel": GEMINI_MODEL,
        "overview": overview,
        "entities": entities,
        "attributesByEntity": attributes_by_entity,
        "memories": memories,
        "dependencies": dependencies,
        "decisions": decisions,
        "conflicts": open_conflicts,
        "allConflicts": open_conflicts + resolved_conflicts,
        "aliasSuggestions": alias_suggestions,
        "graph": {"nodes": nodes, "edges": edges, "hasCycles": bool(cycle_nodes)},
        "sources": SOURCE_TRUST,
        "scenarios": SCENARIOS,
    }


def main() -> None:
    payload = json.loads(sys.stdin.read() or "{}")
    action = payload.get("action", "state")

    conn = get_connection(DB_PATH)
    init_db(conn)

    if action == "reset":
        reset(conn)
        invalidate_evaluation_cache()
        conn.close()
        print(json.dumps({"ok": True, "state": _export_state()}))
        return

    if action == "ingest":
        raw_input = payload.get("raw_input", "")
        source = payload.get("source", "engineer_note")
        timestamp = payload.get("timestamp", "2026-06-10T12:00:00")
        input_type = payload.get("input_type", "text")
        use_llm = bool(payload.get("use_llm", True))
        decisions = ingest(
            conn=conn,
            raw_input=raw_input,
            source=source,
            timestamp=timestamp,
            input_type=input_type,
            use_llm=use_llm,
        )
        invalidate_evaluation_cache()
        conn.close()
        print(json.dumps({"decisions": [d.model_dump() for d in decisions], "state": _export_state()}))
        return

    if action == "demo_step":
        scenario_id = int(payload.get("scenario_id", 1))
        use_llm = bool(payload.get("use_llm", False))
        scenario = next((s for s in SCENARIOS if s["id"] == scenario_id), None)
        if scenario is None:
            conn.close()
            print(json.dumps({"error": f"Scenario {scenario_id} not found"}))
            return
        step_results = []
        for step in scenario["steps"]:
            decs = ingest(
                conn=conn,
                raw_input=step["raw_input"],
                source=step["source"],
                timestamp=step["timestamp"],
                input_type=step.get("input_type", "text"),
                use_llm=use_llm,
            )
            for dec in decs:
                step_results.append(
                    {
                        "scenario_id": scenario["id"],
                        "title": scenario["title"],
                        "raw_input": step["raw_input"],
                        "expected_action": step["expected_action"],
                        "decision": dec.model_dump(),
                    }
                )
        invalidate_evaluation_cache()
        conn.close()
        print(json.dumps({"results": step_results, "state": _export_state()}))
        return

    if action == "demo_all":
        use_llm = bool(payload.get("use_llm", False))
        all_results = []
        for scenario in SCENARIOS:
            for step in scenario["steps"]:
                decs = ingest(
                    conn=conn,
                    raw_input=step["raw_input"],
                    source=step["source"],
                    timestamp=step["timestamp"],
                    input_type=step.get("input_type", "text"),
                    use_llm=use_llm,
                )
                for dec in decs:
                    all_results.append(
                        {
                            "scenario_id": scenario["id"],
                            "title": scenario["title"],
                            "raw_input": step["raw_input"],
                            "expected_action": step["expected_action"],
                            "decision": dec.model_dump(),
                        }
                    )
        invalidate_evaluation_cache()
        conn.close()
        print(json.dumps({"results": all_results, "state": _export_state()}))
        return

    if action == "query":
        entity = payload.get("entity", "")
        attribute = payload.get("attribute") or None
        scope = payload.get("scope", "global")
        as_of = payload.get("as_of") or None
        matches = query_memory(conn, entity=entity, attribute=attribute, scope=scope, as_of=as_of)
        history = get_history(conn, entity=entity, attribute=attribute) if attribute else []
        conn.close()
        print(json.dumps({"matches": matches, "history": history}))
        return

    if action == "answer":
        question = payload.get("question", "")
        scope = payload.get("scope", "global")
        include_plans = bool(payload.get("include_plans", False))
        use_llm = bool(payload.get("use_llm", False))
        ans = answer(conn, question=question, scope=scope, include_plans=include_plans, use_llm=use_llm)
        conn.close()
        print(json.dumps(ans))
        return

    if action == "resolve_conflict":
        cid = int(payload["conflict_id"])
        choice = payload["choice"]
        res = resolve_conflict(
            conn,
            conflict_id=cid,
            choice=choice,
            scope_a=payload.get("scope_a"),
            scope_b=payload.get("scope_b"),
        )
        invalidate_evaluation_cache()
        conn.close()
        print(json.dumps({"resolution": res, "state": _export_state()}))
        return

    if action == "merge_alias":
        alias_name = str(payload.get("alias_name", ""))
        target_name = str(payload.get("target_name", ""))
        eid = merge_aliases(conn, alias_name, target_name)
        invalidate_evaluation_cache()
        conn.close()
        print(json.dumps({"entity_id": eid, "state": _export_state()}))
        return

    if action == "dismiss_alias_suggestion":
        try:
            suggestion_id = int(payload["suggestion_id"])
            res = dismiss_entity_alias_suggestion(conn, suggestion_id)
            invalidate_evaluation_cache()
            conn.close()
            print(json.dumps({"result": res, "state": _export_state()}))
        except (ValueError, KeyError, TypeError) as exc:
            conn.close()
            print(json.dumps({"error": str(exc), "statusCode": 400, "state": _export_state()}))
        return

    if action == "update_entity_type":
        try:
            entity_name = str(payload.get("entity", ""))
            entity_type = str(payload.get("entity_type", ""))
            res = update_entity_type(conn, entity_name, entity_type)
            invalidate_evaluation_cache()
            conn.close()
            print(json.dumps({"result": res, "state": _export_state()}))
        except ValueError as exc:
            conn.close()
            print(json.dumps({"error": str(exc), "statusCode": 400, "state": _export_state()}))
        return

    if action == "manual_override":
        try:
            raw_sys_conf = payload.get("system_confidence")
            sys_conf = float(raw_sys_conf) if raw_sys_conf is not None and raw_sys_conf != "" else None
            raw_orig_dec = payload.get("original_decision_id")
            raw_orig_mem = payload.get("original_memory_id")
            dec = manual_override(
                conn=conn,
                entity=str(payload.get("entity", "")),
                attribute=str(payload.get("attribute", "")),
                value=str(payload.get("value", "")),
                scope=str(payload.get("scope", "global")),
                timestamp=payload.get("timestamp") or None,
                asserted_by=str(payload.get("asserted_by", "")),
                reason=str(payload.get("reason", "")),
                force_replace=bool(payload.get("force_replace", False)),
                system_confidence=sys_conf,
                original_decision_id=int(raw_orig_dec) if raw_orig_dec is not None else None,
                original_memory_id=int(raw_orig_mem) if raw_orig_mem is not None else None,
            )
            invalidate_evaluation_cache()
            conn.close()
            print(json.dumps({"decision": dec.model_dump(), "state": _export_state()}))
        except ValueError as exc:
            conn.close()
            print(json.dumps({"error": str(exc), "statusCode": 400, "state": _export_state()}))
        return

    if action == "undo_override":
        try:
            res = undo_manual_override(
                conn=conn,
                memory_id=int(payload["memory_id"]),
                undone_by=str(payload.get("undone_by") or "System Administrator"),
                reason=str(payload.get("reason") or "Manual override reversed"),
                effective_time=payload.get("effective_time") or None,
            )
            invalidate_evaluation_cache()
            conn.close()
            print(json.dumps({"result": res, "state": _export_state()}))
        except (ValueError, KeyError, TypeError) as exc:
            invalidate_evaluation_cache()
            conn.close()
            print(json.dumps({"error": str(exc), "statusCode": 409, "state": _export_state()}))
        return

    if action == "integrity":
        report = verify_database_integrity(conn)
        conn.close()
        print(json.dumps(report))
        return

    if action == "evaluate":
        mode = str(payload.get("mode") or "regression")
        filter_kind = str(payload.get("filter_kind") or "recent")
        date_from = payload.get("date_from") or None
        date_to = payload.get("date_to") or None
        evaluate_all = bool(payload.get("evaluate_all", False))
        force_refresh = bool(payload.get("force_refresh", False))
        report = evaluate_suite(
            mode=mode,
            conn=conn,
            filter_kind=filter_kind,
            date_from=date_from,
            date_to=date_to,
            evaluate_all=evaluate_all,
            force_refresh=force_refresh,
            use_llm=False,
        )
        report["integrity"] = verify_database_integrity(conn)
        conn.close()
        print(json.dumps(report))
        return

    if action == "mcp_status":
        conn.close()
        print(json.dumps({"mcp": _export_mcp_status()}))
        return

    if action == "mcp_settings":
        allow_writes = payload.get("allow_writes")
        remote_enabled = payload.get("remote_enabled")
        set_mcp_settings(
            allow_writes=bool(allow_writes) if allow_writes is not None else None,
            remote_enabled=bool(remote_enabled) if remote_enabled is not None else None,
        )
        record_mcp_activity(
            "settings/update",
            "ok",
            transport="admin-ui",
            summary=f"Updated MCP settings (writes={allow_writes}, remote={remote_enabled})",
        )
        conn.close()
        print(json.dumps({"mcp": _export_mcp_status()}))
        return

    if action == "mcp_token_generate":
        res = generate_mcp_auth_token()
        record_mcp_activity(
            "auth/token_generate",
            "ok",
            transport="admin-ui",
            summary="Generated new remote MCP bearer token",
        )
        conn.close()
        print(json.dumps({"token": res["token"], "mcp": _export_mcp_status()}))
        return

    if action == "mcp_token_revoke":
        revoke_mcp_auth_token()
        record_mcp_activity(
            "auth/token_revoke",
            "ok",
            transport="admin-ui",
            summary="Revoked remote MCP bearer token",
        )
        conn.close()
        print(json.dumps({"mcp": _export_mcp_status()}))
        return

    if action == "mcp_activity_clear":
        clear_mcp_activity()
        conn.close()
        print(json.dumps({"mcp": _export_mcp_status()}))
        return

    if action == "mcp_http":
        sec = get_mcp_security_status()
        auth_header = str(payload.get("authorization") or "")
        if not sec.get("remote_enabled"):
            record_mcp_activity("http_access", "denied", transport="streamable-http", summary="Remote Streamable HTTP access is disabled")
            conn.close()
            print(json.dumps({"statusCode": 403, "body": {"error": "Remote Streamable HTTP MCP access is disabled."}}))
            return
        if not sec.get("auth_configured") or not verify_mcp_bearer_token(auth_header):
            record_mcp_activity("http_auth", "denied", transport="streamable-http", summary="Rejected unauthorized HTTP MCP request")
            conn.close()
            print(json.dumps({"statusCode": 401, "body": {"error": "Unauthorized: valid Bearer token required."}}))
            return

        http_method = str(payload.get("http_method") or "POST").upper()
        if http_method == "DELETE":
            record_mcp_activity("session/close", "ok", transport="streamable-http", summary="Closed remote MCP session")
            conn.close()
            print(json.dumps({"statusCode": 200, "body": {"closed": True}}))
            return
        if http_method == "GET":
            conn.close()
            print(json.dumps({"statusCode": 405, "body": {"error": "Use HTTP POST /mcp with JSON-RPC 2.0 payloads."}}))
            return

        rpc_payload = payload.get("rpc_payload")
        session_id = payload.get("session_id")
        handler = MemoryMeshMCPHandler(db_path=DB_PATH, transport_label="streamable-http")
        conn.close()
        if isinstance(rpc_payload, list):
            responses = [r for item in rpc_payload if (r := handler.handle_jsonrpc(item)) is not None]
            print(json.dumps({"statusCode": 202 if not responses else 200, "body": responses if responses else None}))
            return
        if isinstance(rpc_payload, dict) and rpc_payload.get("method") == "initialize" and not session_id:
            import secrets as _secrets
            session_id = _secrets.token_hex(16)
        resp = handler.handle_jsonrpc(rpc_payload)
        print(json.dumps({"statusCode": 202 if resp is None else 200, "body": resp, "sessionId": session_id}))
        return

    conn.close()
    print(json.dumps({"state": _export_state()}))


if __name__ == "__main__":
    main()
