# MemoryMesh API & Protocol Reference

MemoryMesh exposes three programmatic interfaces:
1. **Express HTTP REST API (`/api/*` & `/mcp`)** implemented in `server.ts`.
2. **Python CLI JSON Bridge (`memorymesh/cli_bridge.py`)** invoked via JSON over `stdin`/`stdout`.
3. **Model Context Protocol (`memorymesh/memorymesh/mcp_server.py` & `mcp_service.py`)** over `stdio` and Streamable HTTP (`POST /mcp`).

> **Authentication & Security Scope**: Express `/api/*` administration and workspace endpoints do **not** implement per-user HTTP auth (designed for single-operator local/workbench hosting). Only `/mcp` enforces `Authorization: Bearer <token>` authentication (with `remote_enabled=true` required) using salted `scrypt` hashes (`n=16384, r=8, p=1`) and `hmac.compare_digest`.

---

## 1. Express REST API (`/api/*`)

Base URL: `http://localhost:3000` (configured by `PORT = 3000` in `server.ts`).

### 1.1 State & Memory Operations

#### `GET /api/state`
Returns the full hydrated workspace snapshot for React state synchronization.
- **Bridge Action**: `{ "action": "state" }`
- **Response (`200 OK`)**: `state` object directly (`{ geminiActive, geminiModel, overview, entities, attributesByEntity, memories, dependencies, decisions, conflicts, allConflicts, aliasSuggestions, graph, sources, scenarios }`).

#### `POST /api/ingest`
Ingests natural text, deployment/application logs, JSON configurations, or CSV rows into the pipeline.
- **Request JSON**:
  ```json
  {
    "raw_input": "2026-12-04 10:30:00 INFO api-gateway upgraded to Python 3.12",
    "source": "deploy_log",
    "timestamp": "2026-12-04T10:30:00",
    "input_type": "log",
    "use_llm": true
  }
  ```
- **Defaults**: `source="engineer_note"`, `timestamp=new Date().toISOString().slice(0, 19)`, `input_type="text"`, `use_llm=true`.
- **Response (`200 OK`)**: `{ "decisions": Decision[], "state": WorkspaceState }`.
- **Security**: Passing `source: "manual_override"` returns an explicit `SECURITY_REJECT` decision and never writes a manual override.

#### `GET /api/query`
Direct deterministic temporal lookup for an entity/attribute/scope.
- **Query Params**: `entity` (string), `attribute` (optional string), `scope` (default `"global"`), `as_of` (optional ISO/month/date string).
- **Response (`200 OK`)**: `{ "matches": MemoryRecordDict[], "history": MemoryRecordDict[] }`.

#### `POST /api/answer`
Natural-language memory Q&A (`retrieval.answer()`).
- **Request JSON**:
  ```json
  {
    "question": "What does Billing Service run in prod?",
    "scope": "global",
    "include_plans": false,
    "use_llm": false
  }
  ```
- **Response (`200 OK`)**: `{ "intent": "current|as_of|history|impact|lookup", "entity": string|null, "attribute": string|null, "status": "ok|conflict|not_found", "summary": string, "narrative": string, "previous_value": string|null, "answers": AnswerItem[], "dependents": string[] }`.

---

### 1.2 Manual Entry, Conflicts & Entities

#### `POST /api/manual-override`
Creates or replaces a memory via the human-asserted `MANUAL` rule (`source="manual_override"`, `confidence=1.0`, `source_trust=1.0`).
- **Request JSON**:
  ```json
  {
    "entity": "Billing Service",
    "attribute": "python_version",
    "value": "3.12-lts",
    "scope": "prod",
    "timestamp": "2026-12-05T09:00:00",
    "asserted_by": "Priya Nair",
    "reason": "Verified production LTS pin during maintenance window",
    "force_replace": false,
    "system_confidence": 0.60,
    "original_decision_id": null,
    "original_memory_id": null
  }
  ```
- **Validation & Errors (`400 Bad Request`)**: Fails if `entity`, `attribute`, `value`, `asserted_by`, or `reason` is empty, `entity == "Unknown"`, timestamp invalid, or `system_confidence` not in `[0.0, 1.0]`.
- **Response (`200 OK`)**: `{ "decision": Decision, "state": WorkspaceState }`.

#### `POST /api/manual-override/undo`
Safely closes a manual override as `historical` and restores its `supersedes_id` predecessor when timeline invariants hold.
- **Request JSON**:
  ```json
  {
    "memory_id": 42,
    "undone_by": "Priya Nair",
    "reason": "Reverting LTS pin after rollback test",
    "effective_time": "2026-12-05T11:30:00"
  }
  ```
- **Errors (`409 Conflict`)**: Triggered if `memory_id` does not exist, is not `manual_override`, was already superseded, `status != "current"`, or another active record blocks restoration (`UNDO_BLOCKED` logged to `decision_log`).

#### `POST /api/conflicts/resolve`
Resolves an open row in `conflicts`.
- **Request JSON**:
  ```json
  {
    "conflict_id": 3,
    "choice": "B",
    "scope_a": "staging",
    "scope_b": "prod"
  }
  ```
  `choice` must be `"A"`, `"B"`, or `"both_valid_different_scopes"`.

#### `POST /api/aliases/merge`
Non-destructively merges `alias_name` into `target_name` (`entities.merged_into` pointer) and logs `ALIAS_MERGE`.
- **Request JSON**: `{ "alias_name": "Billing Svc", "target_name": "Billing Service" }`
- **Response (`200 OK`)**: `{ "entity_id": number, "state": WorkspaceState }`.

#### `POST /api/aliases/suggestions/dismiss`
Marks a pending row in `entity_alias_suggestions` as `'dismissed'` (`ALIAS_KEEP_SEPARATE`).
- **Request JSON**: `{ "suggestion_id": 7 }`
- **Errors (`400 Bad Request`)**: Missing/unknown `suggestion_id`.

#### `POST /api/entities/type`
Overrides `entities.type` (`server | app | service | database | cache | person | org | device | other`) and logs `ENTITY_TYPE_OVERRIDE`.
- **Request JSON**: `{ "entity": "Cache-1", "entity_type": "cache" }`

---

### 1.3 Demo, Evaluation & Integrity

| Endpoint | Method | Query / Body | Description |
| --- | --- | --- | --- |
| `/api/demo/step` | `POST` | `{ "scenario_id": 1..13, "use_llm": false }` | Runs one scripted scenario from `data/scenarios.py` against live SQLite |
| `/api/demo` | `POST` | `{ "use_llm": false }` | Runs all 13 scripted scenarios sequentially into live SQLite |
| `/api/reset` | `POST` | *(none)* | Drops and recreates all tables (`db.reset()`) and invalidates eval cache |
| `/api/integrity` | `GET` | *(none)* | Runs `verify_database_integrity(conn)` returning `{ ok, violations, checks }` |
| `/api/evaluate` | `GET` | `mode=regression\|my_data`, `filter=recent\|date_range\|all`, `date_from`, `date_to`, `evaluate_all`, `refresh` | Runs `evaluate_suite(..., use_llm=False)` + `integrity` report |

---

### 1.4 MCP Management & Streamable HTTP Routes

| Endpoint | Method | Payload / Headers | Description |
| --- | --- | --- | --- |
| `/api/mcp/status` | `GET` | *(none)* | Returns `_export_mcp_status()` (never includes plaintext tokens) |
| `/api/mcp/settings` | `POST` | `{ "allow_writes"?: boolean, "remote_enabled"?: boolean }` | Updates `mcp_runtime.json` authorization flags |
| `/api/mcp/token` | `POST` | `{ "mode": "generate" \| "revoke" }` | Generates salted `scrypt` token (returns plaintext once with `Cache-Control: no-store`) or revokes it |
| `/api/mcp/activity/clear` | `POST` | *(none)* | Clears bounded `activity_log` in `mcp_runtime.json` |
| `/mcp` | `ALL` | `Authorization: Bearer mm_mcp_...`, optional `Mcp-Session-Id`, JSON-RPC 2.0 body | Proxies Streamable HTTP MCP requests (`POST` JSON-RPC / batch, `DELETE` session close, `405` on `GET`, `403` if remote disabled, `401` on bad/missing token) |

---

## 2. Python CLI JSON Bridge (`memorymesh/cli_bridge.py`)

`server.ts` executes `python3 memorymesh/cli_bridge.py` with `cwd = memorymesh/` and sends a single JSON object on `stdin` (max output buffer `10 MB`). Supported `action` values:

`state`, `ingest`, `demo_step`, `demo_all`, `reset`, `query`, `answer`, `resolve_conflict`, `merge_alias`, `dismiss_alias_suggestion`, `update_entity_type`, `manual_override`, `undo_override`, `integrity`, `evaluate`, `mcp_status`, `mcp_settings`, `mcp_token_generate`, `mcp_token_revoke`, `mcp_activity_clear`, `mcp_http`.

> **Implementation Detail**: `cli_bridge.py` line 55 currently hardcodes `DB_PATH = str(ROOT_DIR / "memorymesh.db")` rather than reading `MEMORYMESH_DB_PATH`.

---

## 3. Model Context Protocol (MCP) Reference

Implemented in `memorymesh/memorymesh/mcp_server.py` (protocol & schemas) and `mcp_service.py` (core handlers).

### 3.1 Transports & CLI Modes

```bash
# 1. Local STDIO transport (Claude Desktop, Cursor, VS Code)
PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport stdio

# 2. Standalone Streamable HTTP server (127.0.0.1:8765/mcp)
PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport http --host 127.0.0.1 --port 8765

# 3. Single JSON-RPC invocation (used by bridge/testing)
PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport jsonrpc-once
```

### 3.2 MCP Tools (7 Total)

| Tool | Mode | Parameters | Behavior & Constraints |
| --- | --- | --- | --- |
| `search_memory` | Read | `query` (req, max 1000 chars), `entity`, `scope`, `result_limit` (`1..50`, def `10`) | Calls deterministic `answer()` + `query_memory()`/`timeline()`, then parameterized SQL `LIKE` scan (`status != 'rejected'`) enriched with provenance |
| `get_entity` | Read | `entity_name` (req), `scope` | Canonical profile, normalized aliases, known attributes, current/plan memories, 1-hop relationships |
| `get_entity_timeline` | Read | `entity_name` (req), `attribute`, `start_date`, `end_date` | Chronological `get_history()` or `timeline()` filtered by `valid_from` bounds |
| `get_memory_relationships` | Read | `entity_name` (req), `direction` (`upstream\|downstream\|both`), `depth` (`1..10`, def `2`) | BFS over NetworkX `DiGraph` with `in_cycle` SCC flags and `impact_of_change()` list |
| `explain_memory_decision` | Read | `memory_id` or `decision_id` (at least one positive int) | Explains applied rule (`R0`–`R11`/`MANUAL`/`MANUAL_UNDO`), timestamp delta, trust delta, warnings, prior vs new memory |
| `check_memory_conflicts` | Read | `entity`, `attribute`, `proposed_value` (req), `scope`, `effective_date`, `proposed_source` | **Strictly non-mutating** dry-run via `decide()` returning `NO_CONFLICT`, `COEXISTS`, `SUPERSEDES_EXISTING`, `REFINES_EXISTING`, `CONFLICT_DETECTED`, `REJECTED_BY_RULES`, or `UNCERTAIN_PLAN` |
| `add_memory` | **Write-Gated** | `statement` (req, max 2000 chars), `source_type` (def `engineer_note`), `scope`, `effective_date`, `reason` | Blocked unless `allow_writes=true` (or `MEMORYMESH_MCP_ALLOW_WRITE=true`). Only allows `engineer_note`, `meeting_notes`, `chat_message`; rejects `manual_override`, `config_file`, `deploy_log`, `architecture_doc` |

### 3.3 MCP Resources (5 Read-Only)

| URI | MIME Type | Returned Payload |
| --- | --- | --- |
| `memorymesh://overview` | `application/json` | Total entities, counts by status, open conflicts, dependency edge count, cycle flag |
| `memorymesh://entities` | `application/json` | All active (`merged_into IS NULL`) canonical entities with types and normalized aliases |
| `memorymesh://memory/statistics` | `application/json` | Breakdown by status, source, decision action, `SOURCE_TRUST`, supported `ATTRIBUTE_REGISTRY` keys |
| `memorymesh://memory/recent` | `application/json` | Latest 15 rows from `decision_log` with entity/attribute/value/source/reason |
| `memorymesh://system/status` | `application/json` | Server name/version (`MemoryMesh 1.0.0`), read-only/write flags, auth configured flag, Gemini availability |

### 3.4 MCP Prompts (4 Templates)

| Prompt Name | Arguments | Purpose |
| --- | --- | --- |
| `memory_lookup` | `topic` (req), `scope` | Structured cross-client workflow (`search_memory` -> `get_entity` -> `explain_memory_decision`) |
| `change_impact_analysis` | `entity_name` (req), `proposed_change` | Pre-change check calling `get_memory_relationships` + `check_memory_conflicts` without writing |
| `entity_history_review` | `entity_name` (req), `attribute` | Full temporal audit calling `get_entity_timeline` + `explain_memory_decision` |
| `conflict_diagnosis` | `entity_name` (req), `attribute`, `proposed_value` | Conflict triage guide comparing timestamps, `SOURCE_TRUST`, and `decision_log` explanations |

### 3.5 JSON-RPC Error Codes & Example HTTP Call

- `-32700` Parse error, `-32600` Invalid Request, `-32601` Unknown tool/method, `-32602` Invalid params (`ValueError`), `-32001` Unauthorized write or disallowed source (`PermissionError`), `-32603` Internal error.

```bash
curl -X POST http://localhost:3000/mcp \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer mm_mcp_example_token_replace_me" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "search_memory",
      "arguments": { "query": "What Python version does Server A use?", "scope": "prod" }
    }
  }'
```
