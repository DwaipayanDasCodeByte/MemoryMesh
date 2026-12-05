"""Standalone MemoryMesh MCP Server (STDIO & Streamable HTTP transports).

Uses the official Python MCP SDK (mcp.server.fastmcp.FastMCP) when installed, and
includes a standards-compliant stdlib MCP JSON-RPC 2.0 runtime fallback so
MemoryMesh runs in minimal Python 3.10+ environments as well.
"""

from __future__ import annotations

import argparse
import http.server
import json
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Optional

_PKG_PARENT = Path(__file__).resolve().parent.parent
if str(_PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(_PKG_PARENT))

from memorymesh.config import DEFAULT_DB_PATH
from memorymesh.db import get_connection, init_db
from memorymesh.mcp_service import (
    MCP_ALLOWED_WRITE_SOURCES,
    MCP_SERVER_NAME,
    MCP_SERVER_VERSION,
    get_mcp_security_status,
    get_runtime_config_path,
    is_write_authorized,
    record_mcp_activity,
    svc_add_memory,
    svc_check_memory_conflicts,
    svc_explain_memory_decision,
    svc_get_entity,
    svc_get_entity_timeline,
    svc_get_memory_relationships,
    svc_read_resource,
    svc_search_memory,
    verify_mcp_bearer_token,
)

# Log diagnostics strictly to stderr so STDIO JSON-RPC stdout stays clean.
logging.basicConfig(
    level=logging.INFO,
    format="[MemoryMesh-MCP] %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("memorymesh.mcp")

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-03-26", "2024-11-05")

try:
    from mcp.server.fastmcp import FastMCP as _OfficialFastMCP  # type: ignore[import-not-found]
    HAS_OFFICIAL_MCP_SDK = True
except ImportError:
    _OfficialFastMCP = None
    HAS_OFFICIAL_MCP_SDK = False


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "search_memory",
        "title": "Search Memory",
        "description": "Search stored MemoryMesh records using a natural-language query with provenance, dates, and confidence.",
        "permission": "read",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 1000, "description": "Natural-language search query."},
                "entity": {"type": "string", "description": "Optional canonical entity name or alias filter."},
                "scope": {"type": "string", "enum": ["global", "prod", "production", "staging", "dev"], "description": "Optional environment scope."},
                "result_limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10, "description": "Maximum number of records to return (1-50)."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_entity",
        "title": "Get Entity",
        "description": "Retrieve complete details for an entity including current attributes, aliases, provenance, and relationships.",
        "permission": "read",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_name": {"type": "string", "minLength": 1, "description": "Canonical entity name or known alias."},
                "scope": {"type": "string", "enum": ["global", "prod", "production", "staging", "dev"], "description": "Optional environment scope."},
            },
            "required": ["entity_name"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_entity_timeline",
        "title": "Get Entity Timeline",
        "description": "Retrieve bitemporal evolution of an entity showing current and superseded historical values.",
        "permission": "read",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_name": {"type": "string", "minLength": 1, "description": "Entity name or alias."},
                "attribute": {"type": "string", "description": "Optional attribute filter (e.g., python_version, os)."},
                "start_date": {"type": "string", "description": "Optional inclusive ISO start date."},
                "end_date": {"type": "string", "description": "Optional inclusive ISO end date."},
            },
            "required": ["entity_name"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "get_memory_relationships",
        "title": "Get Memory Relationships",
        "description": "Retrieve upstream/downstream dependencies, cycles, and downstream change impact from the NetworkX graph.",
        "permission": "read",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity_name": {"type": "string", "minLength": 1, "description": "Entity name or alias."},
                "direction": {"type": "string", "enum": ["upstream", "downstream", "both"], "default": "both", "description": "Traversal direction."},
                "depth": {"type": "integer", "minimum": 1, "maximum": 10, "default": 2, "description": "Maximum traversal depth (1-10)."},
            },
            "required": ["entity_name"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "explain_memory_decision",
        "title": "Explain Memory Decision",
        "description": "Explain why a memory was added, replaced, flagged, or rejected using real audit logs and trust/timestamp comparisons.",
        "permission": "read",
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "integer", "minimum": 1, "description": "Memory ID to explain."},
                "decision_id": {"type": "integer", "minimum": 1, "description": "Decision log ID to explain."},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "check_memory_conflicts",
        "title": "Check Memory Conflicts",
        "description": "Non-mutating preflight check comparing proposed information against existing memories using deterministic rules.",
        "permission": "read",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "minLength": 1, "description": "Entity name."},
                "attribute": {"type": "string", "minLength": 1, "description": "Attribute name or synonym."},
                "proposed_value": {"type": "string", "minLength": 1, "description": "Proposed new value."},
                "scope": {"type": "string", "enum": ["global", "prod", "production", "staging", "dev"], "default": "global"},
                "effective_date": {"type": "string", "description": "Optional ISO timestamp or date for comparison."},
            },
            "required": ["entity", "attribute", "proposed_value"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "add_memory",
        "title": "Add Memory",
        "description": "Submit new information through MemoryMesh's ingestion, source-trust, and conflict-resolution pipeline (requires write permission).",
        "permission": "write",
        "inputSchema": {
            "type": "object",
            "properties": {
                "statement": {"type": "string", "minLength": 1, "maxLength": 2000, "description": "Natural-language statement to ingest."},
                "source_type": {"type": "string", "enum": list(MCP_ALLOWED_WRITE_SOURCES), "default": "engineer_note", "description": "Observational source tier."},
                "scope": {"type": "string", "enum": ["global", "prod", "production", "staging", "dev"], "default": "global"},
                "effective_date": {"type": "string", "description": "Effective ISO date or timestamp (defaults to current UTC time)."},
                "reason": {"type": "string", "maxLength": 500, "description": "Optional rationale stored in audit metadata."},
            },
            "required": ["statement"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    },
]

RESOURCE_DEFINITIONS: list[dict[str, Any]] = [
    {
        "uri": "memorymesh://overview",
        "name": "MemoryMesh Overview",
        "description": "High-level counts of active entities, current/historical memories, conflicts, and dependency cycles.",
        "mimeType": "application/json",
    },
    {
        "uri": "memorymesh://entities",
        "name": "MemoryMesh Entities",
        "description": "Sanitized catalog of active canonical entities, types, and normalized aliases.",
        "mimeType": "application/json",
    },
    {
        "uri": "memorymesh://memory/statistics",
        "name": "Memory Statistics",
        "description": "Breakdown of memories by status, source, decision action, and source trust tiers.",
        "mimeType": "application/json",
    },
    {
        "uri": "memorymesh://memory/recent",
        "name": "Recent Memory Decisions",
        "description": "Most recent decision audit log summaries without raw secrets.",
        "mimeType": "application/json",
    },
    {
        "uri": "memorymesh://system/status",
        "name": "MCP System Status",
        "description": "Server version, read-only/write permission status, and transport authentication state.",
        "mimeType": "application/json",
    },
]

PROMPT_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "understand_stored_context",
        "title": "Understand Stored Context",
        "description": "Retrieve verified MemoryMesh context before answering a question, distinguishing stored facts from assumptions.",
        "arguments": [
            {"name": "question", "description": "User question to answer using MemoryMesh evidence.", "required": True},
            {"name": "entity", "description": "Optional focus entity name.", "required": False},
            {"name": "scope", "description": "Optional environment scope (global, prod, staging, dev).", "required": False},
        ],
    },
    {
        "name": "review_memory_changes",
        "title": "Review Memory Changes",
        "description": "Check existing memories and simulate conflict classification before proposing an update.",
        "arguments": [
            {"name": "entity", "description": "Target entity name.", "required": True},
            {"name": "attribute", "description": "Attribute to check.", "required": True},
            {"name": "proposed_value", "description": "Proposed replacement or refinement value.", "required": True},
        ],
    },
    {
        "name": "explain_entity_history",
        "title": "Explain Entity History",
        "description": "Summarize how an entity's configuration evolved over time and why values changed.",
        "arguments": [
            {"name": "entity_name", "description": "Canonical entity name or alias.", "required": True},
            {"name": "attribute", "description": "Optional specific attribute to trace.", "required": False},
        ],
    },
    {
        "name": "analyze_dependencies",
        "title": "Analyze Dependencies",
        "description": "Review upstream/downstream dependencies and cycle risk before recommending a configuration change.",
        "arguments": [
            {"name": "entity_name", "description": "Entity slated for change.", "required": True},
            {"name": "proposed_change", "description": "Summary of the planned configuration change.", "required": False},
        ],
    },
]


def _render_prompt_messages(name: str, arguments: Optional[dict[str, Any]]) -> dict[str, Any]:
    args = arguments or {}
    if name == "understand_stored_context":
        question = str(args.get("question") or "").strip()
        if not question:
            raise ValueError("Prompt argument 'question' is required.")
        entity = str(args.get("entity") or "").strip()
        scope = str(args.get("scope") or "global").strip()
        scope_note = f" in scope '{scope}'" if scope else ""
        entity_note = f" focusing on entity '{entity}'" if entity else ""
        text = (
            f"Before answering: '{question}'{entity_note}{scope_note}, call MemoryMesh `search_memory` "
            "(and `get_entity` if an entity is named). Ground every factual claim in retrieved `records` with "
            "value, effective date (`valid_from`), status (`current` vs `historical`), and `source`. "
            "Clearly separate verified MemoryMesh facts from any assumptions or gaps."
        )
        return {
            "description": "Evidence-first context retrieval workflow",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    if name == "review_memory_changes":
        entity = str(args.get("entity") or "").strip()
        attribute = str(args.get("attribute") or "").strip()
        proposed = str(args.get("proposed_value") or "").strip()
        if not entity or not attribute or not proposed:
            raise ValueError("Prompt arguments 'entity', 'attribute', and 'proposed_value' are required.")
        text = (
            f"Run `get_entity` for '{entity}' and non-mutating `check_memory_conflicts` with "
            f"attribute='{attribute}' and proposed_value='{proposed}'. Summarize the current stored state, "
            "source trust comparison, and predicted MemoryMesh rule outcome before recommending any write."
        )
        return {
            "description": "Non-mutating change impact & conflict review",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    if name == "explain_entity_history":
        entity_name = str(args.get("entity_name") or "").strip()
        if not entity_name:
            raise ValueError("Prompt argument 'entity_name' is required.")
        attribute = str(args.get("attribute") or "").strip()
        attr_clause = f" for attribute '{attribute}'" if attribute else ""
        text = (
            f"Call `get_entity_timeline` for '{entity_name}'{attr_clause}, then call "
            "`explain_memory_decision` on key transitions. Present a chronological timeline distinguishing "
            "superseded historical values from the current state and citing exact sources and rules."
        )
        return {
            "description": "Bitemporal history and decision explanation",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    if name == "analyze_dependencies":
        entity_name = str(args.get("entity_name") or "").strip()
        if not entity_name:
            raise ValueError("Prompt argument 'entity_name' is required.")
        proposed_change = str(args.get("proposed_change") or "a configuration update").strip()
        text = (
            f"Before recommending {proposed_change} on '{entity_name}', call `get_memory_relationships` "
            "(direction='both', depth=3) and `get_entity` for '{entity_name}'. Highlight downstream impacted "
            "services, compatibility notes, and any dependency cycles without assuming unlisted links."
        )
        return {
            "description": "Upstream/downstream dependency & blast-radius analysis",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    raise ValueError(f"Unknown prompt: {name}")


class MemoryMeshMCPHandler:
    """Protocol-level MCP dispatcher backed strictly by MemoryMesh's service layer."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        config_path: Optional[Path] = None,
        transport_label: str = "stdio",
    ) -> None:
        self.db_path = db_path or DEFAULT_DB_PATH
        self.config_path = config_path or get_runtime_config_path()
        self.transport_label = transport_label

    def _validate_tool_args(self, schema: dict[str, Any], arguments: dict[str, Any]) -> None:
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must be a JSON object.")
        props = schema.get("properties", {})
        unknown = set(arguments.keys()) - set(props.keys())
        if unknown:
            raise ValueError(f"Unexpected argument(s): {', '.join(sorted(unknown))}")
        for req in schema.get("required", []):
            if req not in arguments or arguments[req] is None:
                raise ValueError(f"Missing required argument: '{req}'.")

    def execute_tool(self, name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        args = arguments if arguments is not None else {}
        tool_def = next((t for t in TOOL_DEFINITIONS if t["name"] == name), None)
        if tool_def is None:
            raise ValueError(f"Unknown tool: '{name}'.")

        self._validate_tool_args(tool_def["inputSchema"], args)

        conn = get_connection(self.db_path)
        init_db(conn)
        try:
            if name == "search_memory":
                return svc_search_memory(
                    conn,
                    query=str(args["query"]),
                    entity=args.get("entity"),
                    scope=args.get("scope"),
                    result_limit=int(args.get("result_limit", 10)) if not isinstance(args.get("result_limit"), bool) else args["result_limit"],
                )
            if name == "get_entity":
                return svc_get_entity(
                    conn,
                    entity_name=str(args["entity_name"]),
                    scope=args.get("scope"),
                )
            if name == "get_entity_timeline":
                return svc_get_entity_timeline(
                    conn,
                    entity_name=str(args["entity_name"]),
                    attribute=args.get("attribute"),
                    start_date=args.get("start_date"),
                    end_date=args.get("end_date"),
                )
            if name == "get_memory_relationships":
                return svc_get_memory_relationships(
                    conn,
                    entity_name=str(args["entity_name"]),
                    direction=str(args.get("direction", "both")),
                    depth=int(args.get("depth", 2)) if not isinstance(args.get("depth"), bool) else args["depth"],
                )
            if name == "explain_memory_decision":
                return svc_explain_memory_decision(
                    conn,
                    memory_id=args.get("memory_id"),
                    decision_id=args.get("decision_id"),
                )
            if name == "check_memory_conflicts":
                return svc_check_memory_conflicts(
                    conn,
                    entity=str(args["entity"]),
                    attribute=str(args["attribute"]),
                    proposed_value=str(args["proposed_value"]),
                    scope=str(args.get("scope", "global")),
                    effective_date=args.get("effective_date"),
                )
            if name == "add_memory":
                return svc_add_memory(
                    conn,
                    statement=str(args["statement"]),
                    source_type=str(args.get("source_type", "engineer_note")),
                    scope=str(args.get("scope", "global")),
                    effective_date=args.get("effective_date"),
                    reason=args.get("reason"),
                    config_path=self.config_path,
                )
            raise ValueError(f"Unhandled tool: '{name}'.")
        finally:
            conn.close()

    def read_resource(self, uri: str) -> dict[str, Any]:
        conn = get_connection(self.db_path)
        init_db(conn)
        try:
            return svc_read_resource(conn, uri, config_path=self.config_path)
        finally:
            conn.close()

    def handle_jsonrpc(self, msg: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Process a single JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request."},
            }

        method = str(msg["method"])
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        is_notification = "id" not in msg

        if method in ("notifications/initialized", "notifications/cancelled"):
            if method == "notifications/initialized":
                record_mcp_activity(method, "ok", transport=self.transport_label, summary="Client initialized MCP session", config_path=self.config_path)
            return None

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or SUPPORTED_PROTOCOL_VERSIONS[0])
                chosen_ver = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
                client_info = params.get("clientInfo") or {}
                client_name = str(client_info.get("name") or "mcp-client")
                record_mcp_activity(
                    "initialize",
                    "ok",
                    transport=self.transport_label,
                    summary=f"Handshake with {client_name} ({chosen_ver})",
                    config_path=self.config_path,
                )
                result = {
                    "protocolVersion": chosen_ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": MCP_SERVER_NAME,
                        "version": MCP_SERVER_VERSION,
                    },
                    "instructions": (
                        "MemoryMesh is the authoritative conflict-aware long-term AI memory server. "
                        "Use search_memory, get_entity, get_entity_timeline, get_memory_relationships, "
                        "explain_memory_decision, and check_memory_conflicts before making recommendations."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                writes_on = is_write_authorized(self.config_path)
                tools_payload = []
                for t in TOOL_DEFINITIONS:
                    entry = {
                        "name": t["name"],
                        "description": (
                            t["description"]
                            if t["permission"] == "read" or writes_on
                            else f"{t['description']} [Currently disabled: read-only mode]"
                        ),
                        "inputSchema": t["inputSchema"],
                        "annotations": t["annotations"],
                    }
                    tools_payload.append(entry)
                record_mcp_activity("tools/list", "ok", transport=self.transport_label, summary=f"Listed {len(tools_payload)} tools", config_path=self.config_path)
                result = {"tools": tools_payload}
            elif method == "tools/call":
                tool_name = str(params.get("name") or "")
                tool_args = params.get("arguments") or {}
                try:
                    payload = self.execute_tool(tool_name, tool_args)
                    record_mcp_activity(
                        "tools/call",
                        "ok",
                        transport=self.transport_label,
                        tool_name=tool_name,
                        summary=f"Executed {tool_name}",
                        config_path=self.config_path,
                    )
                    result = {
                        "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                        "structuredContent": payload,
                        "isError": False,
                    }
                except (PermissionError, ValueError) as exc:
                    err_status = "denied" if isinstance(exc, PermissionError) else "error"
                    record_mcp_activity(
                        "tools/call",
                        err_status,
                        transport=self.transport_label,
                        tool_name=tool_name,
                        summary=str(exc),
                        config_path=self.config_path,
                    )
                    err_payload = {"error": str(exc), "code": "PERMISSION_DENIED" if isinstance(exc, PermissionError) else "INVALID_INPUT"}
                    result = {
                        "content": [{"type": "text", "text": json.dumps(err_payload)}],
                        "structuredContent": err_payload,
                        "isError": True,
                    }
            elif method == "resources/list":
                record_mcp_activity("resources/list", "ok", transport=self.transport_label, summary=f"Listed {len(RESOURCE_DEFINITIONS)} resources", config_path=self.config_path)
                result = {"resources": RESOURCE_DEFINITIONS}
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                data = self.read_resource(uri)
                record_mcp_activity("resources/read", "ok", transport=self.transport_label, summary=f"Read {uri}", config_path=self.config_path)
                result = {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(data, indent=2),
                        }
                    ]
                }
            elif method == "prompts/list":
                record_mcp_activity("prompts/list", "ok", transport=self.transport_label, summary=f"Listed {len(PROMPT_DEFINITIONS)} prompts", config_path=self.config_path)
                result = {"prompts": PROMPT_DEFINITIONS}
            elif method == "prompts/get":
                pname = str(params.get("name") or "")
                pargs = params.get("arguments") or {}
                prompt_data = _render_prompt_messages(pname, pargs)
                record_mcp_activity("prompts/get", "ok", transport=self.transport_label, summary=f"Rendered prompt {pname}", config_path=self.config_path)
                result = prompt_data
            else:
                if is_notification:
                    return None
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            if is_notification:
                return None
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}
        except ValueError as exc:
            if is_notification:
                return None
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP internal error handling %s", method)
            if is_notification:
                return None
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": f"Internal error: {exc}"}}


def build_official_fastmcp(db_path: Optional[str] = None, config_path: Optional[Path] = None) -> Any:
    """Register all MemoryMesh tools, resources, and prompts on official FastMCP when available."""
    if not HAS_OFFICIAL_MCP_SDK or _OfficialFastMCP is None:
        return None
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=config_path, transport_label="fastmcp")
    mcp = _OfficialFastMCP(MCP_SERVER_NAME)

    @mcp.tool()
    def search_memory(query: str, entity: Optional[str] = None, scope: Optional[str] = None, result_limit: int = 10) -> dict[str, Any]:
        return handler.execute_tool("search_memory", {"query": query, "entity": entity, "scope": scope, "result_limit": result_limit})

    @mcp.tool()
    def get_entity(entity_name: str, scope: Optional[str] = None) -> dict[str, Any]:
        return handler.execute_tool("get_entity", {"entity_name": entity_name, "scope": scope})

    @mcp.tool()
    def get_entity_timeline(entity_name: str, attribute: Optional[str] = None, start_date: Optional[str] = None, end_date: Optional[str] = None) -> dict[str, Any]:
        return handler.execute_tool("get_entity_timeline", {"entity_name": entity_name, "attribute": attribute, "start_date": start_date, "end_date": end_date})

    @mcp.tool()
    def get_memory_relationships(entity_name: str, direction: str = "both", depth: int = 2) -> dict[str, Any]:
        return handler.execute_tool("get_memory_relationships", {"entity_name": entity_name, "direction": direction, "depth": depth})

    @mcp.tool()
    def explain_memory_decision(memory_id: Optional[int] = None, decision_id: Optional[int] = None) -> dict[str, Any]:
        return handler.execute_tool("explain_memory_decision", {"memory_id": memory_id, "decision_id": decision_id})

    @mcp.tool()
    def check_memory_conflicts(entity: str, attribute: str, proposed_value: str, scope: str = "global", effective_date: Optional[str] = None) -> dict[str, Any]:
        return handler.execute_tool("check_memory_conflicts", {"entity": entity, "attribute": attribute, "proposed_value": proposed_value, "scope": scope, "effective_date": effective_date})

    @mcp.tool()
    def add_memory(statement: str, source_type: str = "engineer_note", scope: str = "global", effective_date: Optional[str] = None, reason: Optional[str] = None) -> dict[str, Any]:
        return handler.execute_tool("add_memory", {"statement": statement, "source_type": source_type, "scope": scope, "effective_date": effective_date, "reason": reason})

    for res_def in RESOURCE_DEFINITIONS:
        uri = res_def["uri"]

        def _make_res(target_uri: str):
            def _reader() -> str:
                return json.dumps(handler.read_resource(target_uri), indent=2)
            return _reader

        mcp.resource(uri)(_make_res(uri))

    return mcp


def run_stdio_server(db_path: Optional[str] = None, config_path: Optional[Path] = None) -> None:
    """Run MCP server over STDIO using official SDK if installed, or stdlib JSON-RPC 2.0 loop."""
    if HAS_OFFICIAL_MCP_SDK:
        sdk_server = build_official_fastmcp(db_path=db_path, config_path=config_path)
        if sdk_server is not None:
            sdk_server.run(transport="stdio")
            return

    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=config_path, transport_label="stdio")
    logger.info("MemoryMesh MCP STDIO server ready (db=%s)", handler.db_path)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        if isinstance(payload, list):
            responses = []
            for item in payload:
                resp = handler.handle_jsonrpc(item)
                if resp is not None:
                    responses.append(resp)
            if responses:
                sys.stdout.write(json.dumps(responses) + "\n")
                sys.stdout.flush()
        else:
            resp = handler.handle_jsonrpc(payload)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()


def create_streamable_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: Optional[str] = None,
    config_path: Optional[Path] = None,
    require_auth: bool = True,
) -> http.server.ThreadingHTTPServer:
    """Create a Streamable HTTP MCP server (/mcp) with mandatory Bearer authentication."""
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=config_path, transport_label="streamable-http")
    active_sessions: set[str] = set()

    class MCPStreamableHTTPHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            logger.info(format, *args)

        def _send_json(self, status_code: int, body: Any, headers: Optional[dict[str, str]] = None) -> None:
            encoded = json.dumps(body).encode("utf-8") if body is not None else b""
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            if headers:
                for k, v in headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if encoded:
                self.wfile.write(encoded)

        def _authorize(self) -> bool:
            if not require_auth:
                return True
            sec = get_mcp_security_status(handler.config_path)
            if not sec["auth_configured"]:
                record_mcp_activity("http_auth", "denied", transport="streamable-http", summary="Rejected unconfigured remote access", config_path=handler.config_path)
                self._send_json(
                    401,
                    {"error": "Remote MCP authentication token is not configured."},
                    {"WWW-Authenticate": 'Bearer realm="MemoryMesh MCP"'},
                )
                return False
            auth_hdr = self.headers.get("Authorization")
            if not verify_mcp_bearer_token(auth_hdr, config_path=handler.config_path):
                record_mcp_activity("http_auth", "denied", transport="streamable-http", summary="Rejected invalid bearer token", config_path=handler.config_path)
                self._send_json(
                    401,
                    {"error": "Unauthorized: valid Bearer token required."},
                    {"WWW-Authenticate": 'Bearer realm="MemoryMesh MCP"'},
                )
                return False
            return True

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/mcp":
                self._send_json(404, {"error": "Not found. Use POST /mcp."})
                return
            if not self._authorize():
                return
            try:
                content_len = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length."})
                return
            if content_len <= 0 or content_len > 2 * 1024 * 1024:
                self._send_json(400, {"error": "Request body empty or exceeds 2MB limit."})
                return
            raw = self.rfile.read(content_len)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
                return

            session_id = self.headers.get("Mcp-Session-Id")
            extra_headers: dict[str, str] = {}

            if isinstance(payload, list):
                responses = [r for item in payload if (r := handler.handle_jsonrpc(item)) is not None]
                if not responses:
                    self._send_json(202, None)
                    return
                self._send_json(200, responses, extra_headers)
                return

            if isinstance(payload, dict) and payload.get("method") == "initialize" and not session_id:
                session_id = secrets.token_hex(16)
                active_sessions.add(session_id)
                extra_headers["Mcp-Session-Id"] = session_id

            resp = handler.handle_jsonrpc(payload)
            if resp is None:
                self._send_json(202, None, extra_headers)
                return
            self._send_json(200, resp, extra_headers)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] == "/health":
                self._send_json(200, {"ok": True, "server": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION})
                return
            if self.path.split("?", 1)[0] != "/mcp":
                self._send_json(404, {"error": "Not found."})
                return
            if not self._authorize():
                return
            self._send_json(405, {"error": "Use HTTP POST /mcp with JSON-RPC 2.0 payloads."})

        def do_DELETE(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/mcp":
                self._send_json(404, {"error": "Not found."})
                return
            if not self._authorize():
                return
            session_id = self.headers.get("Mcp-Session-Id")
            if session_id:
                active_sessions.discard(session_id)
            self._send_json(200, {"closed": True})

    return http.server.ThreadingHTTPServer((host, port), MCPStreamableHTTPHandler)


def run_streamable_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: Optional[str] = None,
    config_path: Optional[Path] = None,
    require_auth: bool = True,
) -> None:
    if HAS_OFFICIAL_MCP_SDK and not require_auth and host == "127.0.0.1":
        sdk_server = build_official_fastmcp(db_path=db_path, config_path=config_path)
        if sdk_server is not None:
            sdk_server.run(transport="streamable-http")
            return

    server = create_streamable_http_server(
        host=host,
        port=port,
        db_path=db_path,
        config_path=config_path,
        require_auth=require_auth,
    )
    logger.info("MemoryMesh MCP Streamable HTTP server listening on http://%s:%d/mcp", host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def handle_single_jsonrpc_stdin(db_path: Optional[str] = None, config_path: Optional[Path] = None, transport: str = "streamable-http") -> None:
    """Process one JSON-RPC message or batch from stdin (used by server.ts /mcp bridge)."""
    raw = sys.stdin.read()
    payload = json.loads(raw or "{}")
    handler = MemoryMeshMCPHandler(db_path=db_path, config_path=config_path, transport_label=transport)
    if isinstance(payload, list):
        responses = [r for item in payload if (r := handler.handle_jsonrpc(item)) is not None]
        print(json.dumps({"status": 202 if not responses else 200, "body": responses if responses else None}))
        return
    resp = handler.handle_jsonrpc(payload)
    print(json.dumps({"status": 202 if resp is None else 200, "body": resp}))


def main() -> None:
    parser = argparse.ArgumentParser(description="MemoryMesh MCP Server")
    parser.add_argument("--transport", choices=("stdio", "streamable-http", "jsonrpc-once"), default="stdio")
    parser.add_argument("--host", default=os.getenv("MEMORYMESH_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MEMORYMESH_MCP_PORT", "8765")))
    parser.add_argument("--db", default=DEFAULT_DB_PATH)
    args = parser.parse_args()

    if args.transport == "stdio":
        run_stdio_server(db_path=args.db)
    elif args.transport == "streamable-http":
        run_streamable_http_server(host=args.host, port=args.port, db_path=args.db, require_auth=True)
    elif args.transport == "jsonrpc-once":
        handle_single_jsonrpc_stdin(db_path=args.db, transport="streamable-http")


if __name__ == "__main__":
    main()
