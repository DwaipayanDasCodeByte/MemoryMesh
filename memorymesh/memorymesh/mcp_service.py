"""Reusable MCP service abstraction wrapping existing MemoryMesh engine functions."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from memorymesh.config import (
    ATTRIBUTE_REGISTRY,
    DEFAULT_DB_PATH,
    MANUAL_OVERRIDE_SOURCE,
    SOURCE_TRUST,
    normalize_attribute,
)
from memorymesh.conflicts import list_conflicts
from memorymesh.contradiction_engine import decide, normalize_value, parse_timestamp
from memorymesh.db import (
    get_all_decisions,
    get_all_dependencies,
    get_all_entities,
    get_candidate_memories,
    get_connection,
    get_historical_memories,
    get_memory_by_id,
    get_memory_sources,
    init_db,
    now_iso,
)
from memorymesh.entities import find_entity_id, normalize_entity_name
from memorymesh.extractor import is_gemini_active
from memorymesh.graph import build_graph, detect_cycle_info, impact_of_change
from memorymesh.models import Fact
from memorymesh.pipeline import ingest
from memorymesh.provenance import get_source_trust
from memorymesh.retrieval import answer, query_memory
from memorymesh.temporal import get_current, get_history, timeline

MCP_SERVER_NAME = "MemoryMesh"
MCP_SERVER_VERSION = "1.0.0"

# External MCP clients may only submit unprivileged observational sources.
# High-trust and human-only sources remain restricted to MemoryMesh core workflows.
MCP_ALLOWED_WRITE_SOURCES: tuple[str, ...] = (
    "engineer_note",
    "meeting_notes",
    "chat_message",
)
MCP_PRIVILEGED_SOURCES: tuple[str, ...] = (
    "manual_override",
    "config_file",
    "deploy_log",
    "architecture_doc",
)
VALID_SCOPES: tuple[str, ...] = ("global", "prod", "production", "staging", "dev")

_ROOT_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_RUNTIME_PATH = _ROOT_DIR / "mcp_runtime.json"
_MAX_ACTIVITY_LOG = 100


def get_runtime_config_path() -> Path:
    override = (os.getenv("MEMORYMESH_MCP_CONFIG_PATH") or "").strip()
    if override:
        return Path(override)
    return _DEFAULT_RUNTIME_PATH


def _default_runtime_state() -> dict[str, Any]:
    return {
        "allow_writes": False,
        "remote_enabled": False,
        "token_hash": None,
        "token_salt": None,
        "token_hint": None,
        "token_updated_at": None,
        "activity_log": [],
    }


def load_mcp_runtime_state(config_path: Optional[Path] = None) -> dict[str, Any]:
    path = config_path or get_runtime_config_path()
    state = _default_runtime_state()
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update({k: v for k, v in loaded.items() if k in state})
        except Exception:  # noqa: BLE001
            pass

    env_write = (os.getenv("MEMORYMESH_MCP_ALLOW_WRITE") or "").strip().lower()
    if env_write in ("1", "true", "yes", "on"):
        state["allow_writes"] = True
    elif env_write in ("0", "false", "no", "off"):
        state["allow_writes"] = False

    env_remote = (os.getenv("MEMORYMESH_MCP_REMOTE_ENABLED") or "").strip().lower()
    if env_remote in ("1", "true", "yes", "on"):
        state["remote_enabled"] = True

    if not isinstance(state.get("activity_log"), list):
        state["activity_log"] = []
    return state


def save_mcp_runtime_state(state: dict[str, Any], config_path: Optional[Path] = None) -> None:
    path = config_path or get_runtime_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "allow_writes": bool(state.get("allow_writes", False)),
        "remote_enabled": bool(state.get("remote_enabled", False)),
        "token_hash": state.get("token_hash"),
        "token_salt": state.get("token_salt"),
        "token_hint": state.get("token_hint"),
        "token_updated_at": state.get("token_updated_at"),
        "activity_log": list(state.get("activity_log") or [])[:_MAX_ACTIVITY_LOG],
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".mcp_rt_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def is_write_authorized(config_path: Optional[Path] = None) -> bool:
    env_write = (os.getenv("MEMORYMESH_MCP_ALLOW_WRITE") or "").strip().lower()
    if env_write in ("1", "true", "yes", "on"):
        return True
    if env_write in ("0", "false", "no", "off"):
        return False
    return bool(load_mcp_runtime_state(config_path).get("allow_writes", False))


def set_mcp_settings(
    allow_writes: Optional[bool] = None,
    remote_enabled: Optional[bool] = None,
    config_path: Optional[Path] = None,
) -> dict[str, Any]:
    state = load_mcp_runtime_state(config_path)
    if allow_writes is not None:
        state["allow_writes"] = bool(allow_writes)
    if remote_enabled is not None:
        state["remote_enabled"] = bool(remote_enabled)
    save_mcp_runtime_state(state, config_path)
    return get_mcp_security_status(config_path)


def _hash_token(token: str, salt_hex: str) -> str:
    return hashlib.scrypt(
        token.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=16384,
        r=8,
        p=1,
    ).hex()


def generate_mcp_auth_token(config_path: Optional[Path] = None) -> dict[str, Any]:
    """Generate a fresh remote bearer token, storing only its salted scrypt hash."""
    token = f"mm_mcp_{secrets.token_urlsafe(32)}"
    salt_hex = secrets.token_hex(16)
    state = load_mcp_runtime_state(config_path)
    state["token_salt"] = salt_hex
    state["token_hash"] = _hash_token(token, salt_hex)
    state["token_hint"] = f"****{token[-4:]}"
    state["token_updated_at"] = now_iso()
    state["remote_enabled"] = True
    save_mcp_runtime_state(state, config_path)
    return {
        "token": token,  # Returned once on generation; never persisted or re-exposed.
        "status": get_mcp_security_status(config_path),
    }


def revoke_mcp_auth_token(config_path: Optional[Path] = None) -> dict[str, Any]:
    state = load_mcp_runtime_state(config_path)
    state["token_hash"] = None
    state["token_salt"] = None
    state["token_hint"] = None
    state["token_updated_at"] = now_iso()
    state["remote_enabled"] = False
    save_mcp_runtime_state(state, config_path)
    return get_mcp_security_status(config_path)


def verify_mcp_bearer_token(
    auth_header: Optional[str],
    config_path: Optional[Path] = None,
) -> bool:
    """Verify Authorization: Bearer <token> using constant-time comparison."""
    if not auth_header or not isinstance(auth_header, str):
        return False
    parts = auth_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    candidate = parts[1].strip()
    if not candidate:
        return False

    env_token = (os.getenv("MEMORYMESH_MCP_TOKEN") or "").strip()
    if env_token:
        return hmac.compare_digest(candidate.encode("utf-8"), env_token.encode("utf-8"))

    state = load_mcp_runtime_state(config_path)
    stored_hash = state.get("token_hash")
    stored_salt = state.get("token_salt")
    if not stored_hash or not stored_salt:
        return False
    candidate_hash = _hash_token(candidate, str(stored_salt))
    return hmac.compare_digest(candidate_hash.encode("utf-8"), str(stored_hash).encode("utf-8"))


def get_mcp_security_status(config_path: Optional[Path] = None) -> dict[str, Any]:
    state = load_mcp_runtime_state(config_path)
    env_token_set = bool((os.getenv("MEMORYMESH_MCP_TOKEN") or "").strip())
    stored_token_set = bool(state.get("token_hash") and state.get("token_salt"))
    env_write_override = (os.getenv("MEMORYMESH_MCP_ALLOW_WRITE") or "").strip().lower()
    return {
        "allow_writes": is_write_authorized(config_path),
        "read_only_default": True,
        "write_env_override": env_write_override if env_write_override in ("1", "true", "yes", "on", "0", "false", "no", "off") else None,
        "remote_enabled": bool(state.get("remote_enabled")) or env_token_set,
        "auth_configured": env_token_set or stored_token_set,
        "auth_source": "env" if env_token_set else ("token" if stored_token_set else "none"),
        "token_hint": "env:MEMORYMESH_MCP_TOKEN" if env_token_set else state.get("token_hint"),
        "token_updated_at": state.get("token_updated_at"),
    }


def record_mcp_activity(
    method: str,
    status: str,
    transport: str = "stdio",
    tool_name: Optional[str] = None,
    summary: str = "",
    config_path: Optional[Path] = None,
) -> None:
    """Append a sanitized invocation event to the MCP activity log (never stores secrets or raw statements)."""
    state = load_mcp_runtime_state(config_path)
    events = list(state.get("activity_log") or [])
    safe_summary = re.sub(r"bearer\s+\S+", "Bearer [REDACTED]", (summary or "")[:180], flags=re.IGNORECASE)
    events.insert(
        0,
        {
            "timestamp": now_iso(),
            "transport": transport,
            "method": method,
            "tool": tool_name,
            "status": status,
            "summary": safe_summary,
        },
    )
    state["activity_log"] = events[:_MAX_ACTIVITY_LOG]
    save_mcp_runtime_state(state, config_path)


def clear_mcp_activity(config_path: Optional[Path] = None) -> None:
    state = load_mcp_runtime_state(config_path)
    state["activity_log"] = []
    save_mcp_runtime_state(state, config_path)


def _normalize_scope(scope: Optional[str]) -> str:
    cleaned = (scope or "global").strip().lower() or "global"
    if cleaned == "production":
        cleaned = "prod"
    if cleaned not in ("global", "prod", "staging", "dev"):
        raise ValueError(f"Invalid scope '{scope}'. Allowed scopes: global, prod, staging, dev.")
    return cleaned


def _enrich_memory_dict(conn: sqlite3.Connection, row: dict[str, Any]) -> dict[str, Any]:
    mem_id = row.get("id")
    sources = get_memory_sources(conn, int(mem_id)) if mem_id is not None else []
    previous_value = None
    sup_id = row.get("supersedes_id")
    if sup_id:
        prev = get_memory_by_id(conn, int(sup_id))
        if prev is not None:
            previous_value = prev.value
    return {
        "memory_id": mem_id,
        "entity": row.get("entity_name") or row.get("entity"),
        "attribute": row.get("attribute"),
        "value": row.get("value"),
        "scope": row.get("scope", "global"),
        "status": row.get("status"),
        "valid_from": row.get("valid_from"),
        "valid_to": row.get("valid_to"),
        "recorded_at": row.get("recorded_at"),
        "source": row.get("source"),
        "source_trust": row.get("source_trust"),
        "confidence": row.get("confidence"),
        "system_confidence": row.get("system_confidence"),
        "asserted_by": row.get("asserted_by"),
        "supersedes_id": sup_id,
        "previous_value": previous_value,
        "reason": row.get("reason", ""),
        "provenance": [
            {
                "source": s.get("source"),
                "source_trust": s.get("source_trust"),
                "timestamp": s.get("timestamp"),
                "raw_text": s.get("raw_text"),
            }
            for s in sources
        ],
    }


def _open_conn(db_path: Optional[str]) -> tuple[sqlite3.Connection, bool]:
    conn = get_connection(db_path or DEFAULT_DB_PATH)
    init_db(conn)
    return conn, True


# ---------------------------------------------------------------------------
# Tool 1: search_memory
# ---------------------------------------------------------------------------

def svc_search_memory(
    conn: sqlite3.Connection,
    query: str,
    entity: Optional[str] = None,
    scope: Optional[str] = None,
    result_limit: int = 10,
) -> dict[str, Any]:
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        raise ValueError("query is required and cannot be empty.")
    if len(cleaned_query) > 1000:
        raise ValueError("query exceeds maximum length of 1000 characters.")
    if not isinstance(result_limit, int) or isinstance(result_limit, bool) or result_limit < 1 or result_limit > 50:
        raise ValueError("result_limit must be an integer between 1 and 50.")

    norm_scope = _normalize_scope(scope) if scope else "global"
    cleaned_entity = entity.strip() if isinstance(entity, str) and entity.strip() else None

    effective_question = (
        f"{cleaned_entity}: {cleaned_query}"
        if cleaned_entity and cleaned_entity.lower() not in cleaned_query.lower()
        else cleaned_query
    )
    ans = answer(
        conn,
        question=effective_question,
        scope=norm_scope,
        include_plans=False,
        use_llm=False,
    )

    records: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, Any, Any, Any]] = set()

    # Include authoritative matches from retrieval.answer() first, enriched with DB provenance/IDs
    target_entity = cleaned_entity or ans.get("entity")
    if target_entity:
        if ans.get("intent") == "history":
            rows = timeline(conn, target_entity, include_rejected=False)
        else:
            rows = query_memory(
                conn,
                entity=target_entity,
                attribute=ans.get("attribute"),
                scope=norm_scope,
                include_plans=False,
            )
            if not rows:
                rows = query_memory(conn, entity=target_entity, attribute=None, scope=norm_scope, include_plans=False)
        for r in rows:
            enriched = _enrich_memory_dict(conn, r)
            key = (enriched["entity"], enriched["attribute"], enriched["value"], enriched["valid_from"])
            if key not in seen_keys:
                seen_keys.add(key)
                records.append(enriched)

    # Supplement with parameterized keyword scan across active + historical memories
    if len(records) < result_limit:
        tokens = [t for t in re.findall(r"[A-Za-z0-9._-]+", cleaned_query.lower()) if len(t) >= 2]
        stop = {"what", "which", "does", "currently", "use", "uses", "the", "for", "and", "with", "about", "when", "why"}
        terms = [t for t in tokens if t not in stop]
        if terms or cleaned_entity:
            sql_parts = [
                "SELECT m.*, e.canonical_name AS entity_name",
                "FROM memories m",
                "JOIN entities e ON m.entity_id = e.id",
                "WHERE e.merged_into IS NULL AND m.status != 'rejected'",
            ]
            params: list[Any] = []
            if cleaned_entity:
                eid = find_entity_id(conn, cleaned_entity)
                if eid is not None:
                    sql_parts.append("AND m.entity_id = ?")
                    params.append(eid)
                else:
                    sql_parts.append("AND LOWER(e.canonical_name) LIKE ?")
                    params.append(f"%{cleaned_entity.lower()}%")
            if scope:
                sql_parts.append("AND (m.scope = ? OR m.scope = 'global')")
                params.append(norm_scope)

            if terms:
                or_clauses = []
                for term in terms[:6]:
                    like_val = f"%{term}%"
                    or_clauses.append(
                        "(LOWER(e.canonical_name) LIKE ? OR LOWER(m.attribute) LIKE ? OR LOWER(m.value) LIKE ? OR LOWER(m.raw_text) LIKE ?)"
                    )
                    params.extend([like_val, like_val, like_val, like_val])
                sql_parts.append("AND (" + " OR ".join(or_clauses) + ")")

            sql_parts.append("ORDER BY CASE WHEN m.status = 'current' THEN 0 ELSE 1 END, m.valid_from DESC, m.id DESC LIMIT ?")
            params.append(result_limit * 2)

            cand_rows = conn.execute(" ".join(sql_parts), tuple(params)).fetchall()
            for crow in cand_rows:
                item = dict(crow)
                dl = conn.execute(
                    "SELECT reason FROM decision_log WHERE memory_id = ? ORDER BY id DESC LIMIT 1",
                    (item["id"],),
                ).fetchone()
                item["reason"] = dl["reason"] if dl else ""
                enriched = _enrich_memory_dict(conn, item)
                key = (enriched["entity"], enriched["attribute"], enriched["value"], enriched["valid_from"])
                if key not in seen_keys:
                    seen_keys.add(key)
                    records.append(enriched)
                if len(records) >= result_limit:
                    break

    records = records[:result_limit]
    return {
        "query": cleaned_query,
        "entity": target_entity,
        "scope": norm_scope,
        "status": "ok" if records else ans.get("status", "not_found"),
        "summary": ans.get("summary", ""),
        "narrative": ans.get("narrative", ""),
        "previous_value": ans.get("previous_value"),
        "total_results": len(records),
        "records": records,
    }


# ---------------------------------------------------------------------------
# Tool 2: get_entity
# ---------------------------------------------------------------------------

def svc_get_entity(
    conn: sqlite3.Connection,
    entity_name: str,
    scope: Optional[str] = None,
) -> dict[str, Any]:
    cleaned = (entity_name or "").strip()
    if not cleaned:
        raise ValueError("entity_name is required and cannot be empty.")

    norm_scope = _normalize_scope(scope) if scope else "global"
    entity_id = find_entity_id(conn, cleaned)
    if entity_id is None:
        return {
            "found": False,
            "entity_name": cleaned,
            "message": f"Entity '{cleaned}' was not found in MemoryMesh.",
        }

    ent_row = conn.execute(
        """
        SELECT e.id, e.canonical_name, e.type, e.created_at,
               COALESCE(GROUP_CONCAT(a.alias_normalized, ', '), '') AS aliases
        FROM entities e
        LEFT JOIN entity_aliases a ON a.entity_id = e.id
        WHERE e.id = ? AND e.merged_into IS NULL
        GROUP BY e.id
        """,
        (entity_id,),
    ).fetchone()
    if ent_row is None:
        return {
            "found": False,
            "entity_name": cleaned,
            "message": f"Entity '{cleaned}' is not active.",
        }

    canonical = str(ent_row["canonical_name"])
    current_rows = get_current(conn, canonical, attribute=None, scope=norm_scope, include_plans=True)
    current_memories = [_enrich_memory_dict(conn, r) for r in current_rows]
    known_attributes = sorted({str(m["attribute"]) for m in current_memories if m.get("attribute")})

    relationships = svc_get_memory_relationships(conn, canonical, direction="both", depth=1)
    aliases = [a.strip() for a in str(ent_row["aliases"] or "").split(",") if a.strip()]

    return {
        "found": True,
        "entity": {
            "id": int(ent_row["id"]),
            "canonical_name": canonical,
            "type": str(ent_row["type"]),
            "created_at": str(ent_row["created_at"]),
            "aliases": aliases,
        },
        "scope": norm_scope,
        "known_attributes": known_attributes,
        "current_memories": current_memories,
        "relationships": {
            "upstream": relationships["upstream"],
            "downstream": relationships["downstream"],
            "in_cycle": relationships["in_cycle"],
        },
    }


# ---------------------------------------------------------------------------
# Tool 3: get_entity_timeline
# ---------------------------------------------------------------------------

def svc_get_entity_timeline(
    conn: sqlite3.Connection,
    entity_name: str,
    attribute: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> dict[str, Any]:
    cleaned = (entity_name or "").strip()
    if not cleaned:
        raise ValueError("entity_name is required and cannot be empty.")

    norm_attr = normalize_attribute(attribute) if attribute else None
    entity_id = find_entity_id(conn, cleaned)
    if entity_id is None:
        return {
            "found": False,
            "entity_name": cleaned,
            "attribute": norm_attr,
            "entries": [],
            "superseded_memories": [],
            "current_values": [],
        }

    if norm_attr:
        rows = get_history(conn, cleaned, norm_attr, include_rejected=False, include_plans=True)
    else:
        rows = timeline(conn, cleaned, include_rejected=False)

    start_dt = parse_timestamp(start_date) if start_date else None
    end_dt = parse_timestamp(end_date) if end_date else None
    if end_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", end_date.strip()) and end_dt is not None:
        end_dt = end_dt.replace(hour=23, minute=59, second=59)

    filtered: list[dict[str, Any]] = []
    for r in rows:
        vf_dt = parse_timestamp(str(r["valid_from"]))
        if start_dt is not None and vf_dt < start_dt:
            continue
        if end_dt is not None and vf_dt > end_dt:
            continue
        filtered.append(_enrich_memory_dict(conn, r))

    current_values = [item for item in filtered if item["status"] == "current"]
    superseded_memories = [item for item in filtered if item["status"] == "historical"]
    canonical = filtered[0]["entity"] if filtered else cleaned

    return {
        "found": True,
        "entity": canonical,
        "attribute": norm_attr,
        "date_range": {"start_date": start_date, "end_date": end_date},
        "total_entries": len(filtered),
        "current_values": current_values,
        "superseded_memories": superseded_memories,
        "entries": filtered,
    }


# ---------------------------------------------------------------------------
# Tool 4: get_memory_relationships
# ---------------------------------------------------------------------------

def svc_get_memory_relationships(
    conn: sqlite3.Connection,
    entity_name: str,
    direction: str = "both",
    depth: int = 2,
) -> dict[str, Any]:
    cleaned = (entity_name or "").strip()
    if not cleaned:
        raise ValueError("entity_name is required and cannot be empty.")

    dir_clean = (direction or "both").strip().lower()
    if dir_clean not in ("upstream", "downstream", "both"):
        raise ValueError("direction must be one of: upstream, downstream, both.")
    if not isinstance(depth, int) or isinstance(depth, bool) or depth < 1 or depth > 10:
        raise ValueError("depth must be an integer between 1 and 10.")

    graph = build_graph(conn)
    cycle_nodes, cycle_edges = detect_cycle_info(graph)
    target_norm = normalize_entity_name(cleaned)
    matched_node = next(
        (str(n) for n in graph.nodes() if normalize_entity_name(str(n)) == target_norm),
        None,
    )
    if matched_node is None:
        return {
            "found": False,
            "entity": cleaned,
            "direction": dir_clean,
            "depth": depth,
            "in_cycle": False,
            "upstream": [],
            "downstream": [],
            "edges": [],
            "impact_entities": [],
        }

    outgoing_map: dict[str, list[tuple[str, dict[str, Any]]]] = {str(n): [] for n in graph.nodes()}
    incoming_map: dict[str, list[tuple[str, dict[str, Any]]]] = {str(n): [] for n in graph.nodes()}
    for u, v, data in graph.edges(data=True):
        us, vs = str(u), str(v)
        outgoing_map.setdefault(us, []).append((vs, dict(data)))
        incoming_map.setdefault(vs, []).append((us, dict(data)))

    def _bfs(adj: dict[str, list[tuple[str, dict[str, Any]]]], edge_dir: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        visited = {matched_node}
        frontier = [(matched_node, 0)]
        nodes_out: list[dict[str, Any]] = []
        edges_out: list[dict[str, Any]] = []
        seen_edges: set[tuple[str, str]] = set()
        while frontier:
            curr, d = frontier.pop(0)
            if d >= depth:
                continue
            for nxt, attrs in adj.get(curr, []):
                u_node, v_node = (curr, nxt) if edge_dir == "upstream" else (nxt, curr)
                if (u_node, v_node) not in seen_edges:
                    seen_edges.add((u_node, v_node))
                    edges_out.append(
                        {
                            "from": u_node,
                            "to": v_node,
                            "relation": attrs.get("relation", "depends_on"),
                            "compatibility_note": attrs.get("compatibility_note"),
                            "source": attrs.get("source"),
                            "in_cycle": (u_node, v_node) in cycle_edges,
                            "hop": d + 1,
                            "direction": edge_dir,
                        }
                    )
                if nxt not in visited:
                    visited.add(nxt)
                    nodes_out.append(
                        {
                            "entity": nxt,
                            "type": graph.nodes[nxt].get("entity_type", "other"),
                            "distance": d + 1,
                            "in_cycle": nxt in cycle_nodes,
                        }
                    )
                    frontier.append((nxt, d + 1))
        return nodes_out, edges_out

    upstream_nodes: list[dict[str, Any]] = []
    downstream_nodes: list[dict[str, Any]] = []
    collected_edges: list[dict[str, Any]] = []

    if dir_clean in ("upstream", "both"):
        upstream_nodes, up_edges = _bfs(outgoing_map, "upstream")
        collected_edges.extend(up_edges)
    if dir_clean in ("downstream", "both"):
        downstream_nodes, down_edges = _bfs(incoming_map, "downstream")
        collected_edges.extend(down_edges)

    impacted = impact_of_change(conn, matched_node)

    return {
        "found": True,
        "entity": matched_node,
        "entity_type": graph.nodes[matched_node].get("entity_type", "other"),
        "direction": dir_clean,
        "depth": depth,
        "in_cycle": matched_node in cycle_nodes,
        "upstream": upstream_nodes,
        "downstream": downstream_nodes,
        "edges": collected_edges,
        "impact_entities": impacted,
    }


# ---------------------------------------------------------------------------
# Tool 5: explain_memory_decision
# ---------------------------------------------------------------------------

def svc_explain_memory_decision(
    conn: sqlite3.Connection,
    memory_id: Optional[int] = None,
    decision_id: Optional[int] = None,
) -> dict[str, Any]:
    if memory_id is None and decision_id is None:
        raise ValueError("Provide either memory_id or decision_id.")
    if memory_id is not None and (not isinstance(memory_id, int) or isinstance(memory_id, bool) or memory_id < 1):
        raise ValueError("memory_id must be a positive integer.")
    if decision_id is not None and (not isinstance(decision_id, int) or isinstance(decision_id, bool) or decision_id < 1):
        raise ValueError("decision_id must be a positive integer.")

    dl_row = None
    if decision_id is not None:
        dl_row = conn.execute("SELECT * FROM decision_log WHERE id = ?", (decision_id,)).fetchone()
    else:
        dl_row = conn.execute(
            """
            SELECT * FROM decision_log
            WHERE memory_id = ?
            ORDER BY CASE WHEN rule_id = 'MANUAL' THEN 0 ELSE 1 END, id DESC
            LIMIT 1
            """,
            (memory_id,),
        ).fetchone()
        if dl_row is None:
            # Also check affected_memory_ids JSON list
            candidates = conn.execute("SELECT * FROM decision_log ORDER BY id DESC").fetchall()
            for cand in candidates:
                affected = json.loads(cand["affected_memory_ids"] or "[]")
                if memory_id in affected:
                    dl_row = cand
                    break

    if dl_row is None:
        return {
            "found": False,
            "memory_id": memory_id,
            "decision_id": decision_id,
            "message": "No matching decision audit record was found.",
        }

    resolved_mem_id = dl_row["memory_id"] if dl_row["memory_id"] is not None else memory_id
    mem_obj = get_memory_by_id(conn, int(resolved_mem_id)) if resolved_mem_id is not None else None
    affected_ids = json.loads(dl_row["affected_memory_ids"] or "[]")
    warnings = json.loads(dl_row["warnings_json"] or "[]")
    metadata = json.loads(dl_row["metadata_json"] or "{}")

    previous_mem_dict = None
    prev_id = None
    if mem_obj and mem_obj.supersedes_id:
        prev_id = mem_obj.supersedes_id
    else:
        for aid in affected_ids:
            if aid != resolved_mem_id:
                prev_id = int(aid)
                break
    if prev_id is not None:
        prev_obj = get_memory_by_id(conn, int(prev_id))
        if prev_obj is not None:
            previous_mem_dict = {
                "memory_id": prev_obj.id,
                "entity": prev_obj.entity_name,
                "attribute": prev_obj.attribute,
                "value": prev_obj.value,
                "scope": prev_obj.scope,
                "status": prev_obj.status,
                "valid_from": prev_obj.valid_from,
                "valid_to": prev_obj.valid_to,
                "source": prev_obj.source,
                "source_trust": prev_obj.source_trust,
                "confidence": prev_obj.confidence,
            }

    timestamp_comparison = None
    trust_comparison = None
    if mem_obj is not None and previous_mem_dict is not None:
        try:
            new_dt = parse_timestamp(mem_obj.valid_from)
            old_dt = parse_timestamp(previous_mem_dict["valid_from"])
            delta_s = (new_dt - old_dt).total_seconds()
            relation = "newer_than_previous" if delta_s > 0 else ("older_than_previous" if delta_s < 0 else "equal_timestamp")
            timestamp_comparison = {
                "incoming_valid_from": mem_obj.valid_from,
                "previous_valid_from": previous_mem_dict["valid_from"],
                "delta_seconds": delta_s,
                "relation": relation,
            }
        except Exception:  # noqa: BLE001
            pass
        trust_comparison = {
            "incoming_source": mem_obj.source,
            "incoming_trust": mem_obj.source_trust,
            "previous_source": previous_mem_dict["source"],
            "previous_trust": previous_mem_dict["source_trust"],
            "trust_delta": round(mem_obj.source_trust - float(previous_mem_dict["source_trust"]), 4),
        }
    elif mem_obj is not None:
        trust_comparison = {
            "incoming_source": mem_obj.source,
            "incoming_trust": mem_obj.source_trust,
            "previous_source": None,
            "previous_trust": None,
            "trust_delta": None,
        }

    return {
        "found": True,
        "decision_id": int(dl_row["id"]),
        "memory_id": resolved_mem_id,
        "outcome": dl_row["action"],
        "applied_rule": dl_row["rule_id"],
        "explanation": dl_row["reason"],
        "input_text": dl_row["input_text"],
        "source": mem_obj.source if mem_obj else None,
        "source_trust": mem_obj.source_trust if mem_obj else None,
        "confidence": mem_obj.confidence if mem_obj else None,
        "system_confidence": mem_obj.system_confidence if mem_obj else None,
        "asserted_by": mem_obj.asserted_by if mem_obj else None,
        "timestamp": dl_row["timestamp"],
        "timestamp_comparison": timestamp_comparison,
        "trust_comparison": trust_comparison,
        "current_memory": (
            {
                "memory_id": mem_obj.id,
                "entity": mem_obj.entity_name,
                "attribute": mem_obj.attribute,
                "value": mem_obj.value,
                "scope": mem_obj.scope,
                "status": mem_obj.status,
                "valid_from": mem_obj.valid_from,
                "valid_to": mem_obj.valid_to,
            }
            if mem_obj
            else None
        ),
        "previous_memory": previous_mem_dict,
        "audit": {
            "extractor": dl_row["extractor"],
            "affected_memory_ids": affected_ids,
            "warnings": warnings,
            "metadata": metadata,
        },
    }


# ---------------------------------------------------------------------------
# Tool 6: check_memory_conflicts (STRICTLY NON-MUTATING)
# ---------------------------------------------------------------------------

def svc_check_memory_conflicts(
    conn: sqlite3.Connection,
    entity: str,
    attribute: str,
    proposed_value: str,
    scope: str = "global",
    effective_date: Optional[str] = None,
    proposed_source: str = "engineer_note",
) -> dict[str, Any]:
    cleaned_entity = (entity or "").strip()
    cleaned_attr = normalize_attribute(attribute)
    cleaned_value = (proposed_value or "").strip()
    if not cleaned_entity or not cleaned_attr or not cleaned_value:
        raise ValueError("entity, attribute, and proposed_value are all required.")

    norm_scope = _normalize_scope(scope)
    ts_str = (effective_date or "").strip() or now_iso()
    parse_timestamp(ts_str)  # validate timestamp early

    src_clean = (proposed_source or "engineer_note").strip().lower()
    if src_clean not in SOURCE_TRUST:
        src_clean = "engineer_note"
    proposed_trust = get_source_trust(src_clean)

    entity_id = find_entity_id(conn, cleaned_entity)
    if entity_id is None:
        return {
            "non_mutating": True,
            "entity": cleaned_entity,
            "entity_exists": False,
            "attribute": cleaned_attr,
            "proposed_value": cleaned_value,
            "scope": norm_scope,
            "effective_date": ts_str,
            "classification": "NO_CONFLICT",
            "predicted_action": "ADD",
            "applied_rule": "R1",
            "explanation": f"Entity '{cleaned_entity}' does not yet exist in MemoryMesh; proposed fact would be added.",
            "existing_memories": [],
            "trust_comparison": {
                "proposed_source": src_clean,
                "proposed_trust": proposed_trust,
                "existing_source": None,
                "existing_trust": None,
            },
            "timestamp_comparison": None,
        }

    candidates = get_candidate_memories(conn, entity_id=entity_id, attribute=cleaned_attr)
    historical = get_historical_memories(conn, entity_id=entity_id, attribute=cleaned_attr, scope=norm_scope)

    simulated_fact = Fact(
        entity=cleaned_entity,
        attribute=cleaned_attr,
        value=cleaned_value,
        scope=norm_scope,
        timestamp=ts_str,
        hedged=False,
        confidence=0.9,
        source=src_clean,
        extractor="rules",
        raw_text=f"{cleaned_entity} {cleaned_attr}={cleaned_value}",
    )
    sim_decision = decide(
        simulated_fact,
        candidates=candidates,
        source_trust=proposed_trust,
        historical_records=historical,
    )

    classification_map = {
        "ADD": "NO_CONFLICT",
        "COEXIST": "COEXISTS",
        "REPLACE": "SUPERSEDES_EXISTING",
        "MODIFY": "REFINES_EXISTING",
        "FLAG_CONFLICT": "CONFLICT_DETECTED",
        "REJECT": "REJECTED_BY_RULES",
        "PLAN": "UNCERTAIN_PLAN",
    }

    existing_dicts = [
        {
            "memory_id": m.id,
            "entity": m.entity_name,
            "attribute": m.attribute,
            "value": m.value,
            "scope": m.scope,
            "status": m.status,
            "valid_from": m.valid_from,
            "source": m.source,
            "source_trust": m.source_trust,
            "confidence": m.confidence,
        }
        for m in candidates
    ]

    primary_existing = next((m for m in candidates if m.scope.lower() == norm_scope), candidates[0] if candidates else None)
    ts_comp = None
    trust_comp: dict[str, Any] = {
        "proposed_source": src_clean,
        "proposed_trust": proposed_trust,
        "existing_source": primary_existing.source if primary_existing else None,
        "existing_trust": primary_existing.source_trust if primary_existing else None,
    }
    if primary_existing is not None:
        ts_comp = {
            "proposed_effective_date": ts_str,
            "existing_valid_from": primary_existing.valid_from,
            "delta_seconds": (parse_timestamp(ts_str) - parse_timestamp(primary_existing.valid_from)).total_seconds(),
        }

    return {
        "non_mutating": True,
        "entity": cleaned_entity,
        "entity_exists": True,
        "attribute": cleaned_attr,
        "proposed_value": cleaned_value,
        "scope": norm_scope,
        "effective_date": ts_str,
        "classification": classification_map.get(sim_decision.action, sim_decision.action),
        "predicted_action": sim_decision.action,
        "applied_rule": sim_decision.rule_id,
        "explanation": sim_decision.reason,
        "existing_memories": existing_dicts,
        "trust_comparison": trust_comp,
        "timestamp_comparison": ts_comp,
    }


# ---------------------------------------------------------------------------
# Tool 7: add_memory (Write-Gated, Routed Through Existing Pipeline)
# ---------------------------------------------------------------------------

def svc_add_memory(
    conn: sqlite3.Connection,
    statement: str,
    source_type: str = "engineer_note",
    scope: str = "global",
    effective_date: Optional[str] = None,
    reason: Optional[str] = None,
    config_path: Optional[Path] = None,
) -> dict[str, Any]:
    if not is_write_authorized(config_path):
        raise PermissionError(
            "MemoryMesh MCP server is in read-only mode. Enable write operations in MemoryMesh Integrations or set MEMORYMESH_MCP_ALLOW_WRITE=true."
        )

    cleaned_stmt = (statement or "").strip()
    if not cleaned_stmt:
        raise ValueError("statement is required and cannot be empty.")
    if len(cleaned_stmt) > 2000:
        raise ValueError("statement exceeds maximum length of 2000 characters.")

    src = (source_type or "engineer_note").strip().lower()
    if src == MANUAL_OVERRIDE_SOURCE:
        raise PermissionError(
            "External MCP clients cannot assert 'manual_override'. Use the authorized Manual Entry workflow in MemoryMesh."
        )
    if src in MCP_PRIVILEGED_SOURCES:
        raise PermissionError(
            f"External MCP clients cannot claim high-trust source '{src}'. Allowed sources: {', '.join(MCP_ALLOWED_WRITE_SOURCES)}."
        )
    if src not in MCP_ALLOWED_WRITE_SOURCES:
        raise ValueError(
            f"Invalid source_type '{source_type}'. Allowed external MCP sources: {', '.join(MCP_ALLOWED_WRITE_SOURCES)}."
        )

    norm_scope = _normalize_scope(scope)
    ts_str = (effective_date or "").strip() or now_iso()
    parse_timestamp(ts_str)  # validates effective_date strictly

    # Append scope phrase only if caller specified non-global scope and statement doesn't already mention it
    stmt_for_ingest = cleaned_stmt
    if norm_scope != "global" and not re.search(rf"\b(?:in|on)\s+{re.escape(norm_scope)}\b", cleaned_stmt, re.IGNORECASE):
        stmt_for_ingest = f"{cleaned_stmt.rstrip('.')} in {norm_scope}"

    decisions = ingest(
        conn,
        raw_input=stmt_for_ingest,
        source=src,
        timestamp=ts_str,
        input_type="text",
        use_llm=False,
    )

    # Record optional MCP caller rationale inside decision metadata without altering engine decisions
    if reason and reason.strip():
        for dec in decisions:
            if dec.decision_id is not None:
                row = conn.execute(
                    "SELECT metadata_json FROM decision_log WHERE id = ?",
                    (dec.decision_id,),
                ).fetchone()
                meta = json.loads(row["metadata_json"] or "{}") if row else {}
                meta["mcp_caller_reason"] = reason.strip()[:500]
                meta["via_mcp"] = True
                conn.execute(
                    "UPDATE decision_log SET metadata_json = ? WHERE id = ?",
                    (json.dumps(meta), dec.decision_id),
                )
        conn.commit()

    return {
        "accepted": any(d.action in ("ADD", "REPLACE", "MODIFY", "COEXIST", "PLAN") for d in decisions),
        "statement": cleaned_stmt,
        "source_type": src,
        "source_trust": get_source_trust(src),
        "scope": norm_scope,
        "effective_date": ts_str,
        "decisions": [d.model_dump() for d in decisions],
    }


# ---------------------------------------------------------------------------
# MCP Read-Only Resources
# ---------------------------------------------------------------------------

def svc_read_resource(conn: sqlite3.Connection, uri: str, config_path: Optional[Path] = None) -> dict[str, Any]:
    cleaned_uri = (uri or "").strip()
    if cleaned_uri == "memorymesh://overview":
        entities = get_all_entities(conn)
        rows = conn.execute("SELECT status FROM memories").fetchall()
        open_conflicts = list_conflicts(conn, status="open")
        graph = build_graph(conn)
        cycle_nodes, _ = detect_cycle_info(graph)
        return {
            "resource": cleaned_uri,
            "total_entities": len(entities),
            "total_memories": len(rows),
            "current_memories": sum(1 for r in rows if r["status"] == "current"),
            "historical_memories": sum(1 for r in rows if r["status"] == "historical"),
            "plan_memories": sum(1 for r in rows if r["status"] == "plan"),
            "conflict_memories": sum(1 for r in rows if r["status"] == "conflict"),
            "open_conflicts": len(open_conflicts),
            "dependency_edges": graph.number_of_edges(),
            "has_dependency_cycles": bool(cycle_nodes),
        }

    if cleaned_uri == "memorymesh://entities":
        entities = get_all_entities(conn)
        return {
            "resource": cleaned_uri,
            "count": len(entities),
            "entities": [
                {
                    "id": e["id"],
                    "canonical_name": e["canonical_name"],
                    "type": e["type"],
                    "aliases": [a.strip() for a in str(e.get("aliases") or "").split(",") if a.strip()],
                }
                for e in entities
            ],
        }

    if cleaned_uri == "memorymesh://memory/statistics":
        status_rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM memories GROUP BY status"
        ).fetchall()
        source_rows = conn.execute(
            "SELECT source, COUNT(*) AS cnt FROM memories GROUP BY source"
        ).fetchall()
        action_rows = conn.execute(
            "SELECT action, COUNT(*) AS cnt FROM decision_log GROUP BY action"
        ).fetchall()
        return {
            "resource": cleaned_uri,
            "by_status": {r["status"]: int(r["cnt"]) for r in status_rows},
            "by_source": {r["source"]: int(r["cnt"]) for r in source_rows},
            "by_decision_action": {r["action"]: int(r["cnt"]) for r in action_rows},
            "source_trust_tiers": dict(SOURCE_TRUST),
            "supported_attributes": sorted(ATTRIBUTE_REGISTRY.keys()),
        }

    if cleaned_uri == "memorymesh://memory/recent":
        decisions = get_all_decisions(conn, limit=15)
        return {
            "resource": cleaned_uri,
            "count": len(decisions),
            "recent_decisions": [
                {
                    "decision_id": d["id"],
                    "timestamp": d["timestamp"],
                    "action": d["action"],
                    "rule_id": d["rule_id"],
                    "entity": d.get("entity_name"),
                    "attribute": d.get("attribute"),
                    "value": d.get("value"),
                    "source": d.get("source"),
                    "reason": d["reason"],
                }
                for d in decisions
            ],
        }

    if cleaned_uri == "memorymesh://system/status":
        sec = get_mcp_security_status(config_path)
        return {
            "resource": cleaned_uri,
            "server_name": MCP_SERVER_NAME,
            "server_version": MCP_SERVER_VERSION,
            "read_only": not sec["allow_writes"],
            "writes_enabled": sec["allow_writes"],
            "remote_enabled": sec["remote_enabled"],
            "auth_configured": sec["auth_configured"],
            "gemini_extraction_available": is_gemini_active(),
            "allowed_external_write_sources": list(MCP_ALLOWED_WRITE_SOURCES),
        }

    raise ValueError(f"Unknown MemoryMesh resource URI: {uri}")
