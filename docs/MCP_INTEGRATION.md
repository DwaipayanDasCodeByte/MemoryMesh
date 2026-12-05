# MemoryMesh Model Context Protocol (MCP) Integration Guide

MemoryMesh provides an independent **Model Context Protocol (MCP)** integration layer so external AI assistants and AI IDEs can query and (when explicitly authorized) contribute to one shared, conflict-aware memory system instead of keeping isolated local notes.

MemoryMesh remains the **single source of truth**. External MCP clients never maintain a separate authoritative database and never bypass deterministic conflict-resolution rules (`R0–R11`), source-trust scoring, or human manual override controls.

---

## 1. Architecture Overview

```text
+-------------------------------------------------------------------+
| External MCP Clients (Claude Desktop, Cursor, VS Code, HTTP MCP)  |
+---------------------------------+---------------------------------+
                                  |
          +-----------------------+-----------------------+
          | STDIO (JSON-RPC)                              | Streamable HTTP (/mcp + Bearer Auth)
          v                                               v
+-------------------------------------------------------------------+
| MemoryMesh MCP Server (memorymesh/memorymesh/mcp_server.py)       |
| - Strict JSON Schema argument validation                          |
| - Read-only by default (write gate on add_memory)                 |
| - 7 Tools · 5 Read-Only Resources · 4 Evidence Prompts            |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
| MemoryMesh MCP Service Layer (memorymesh/memorymesh/mcp_service.py)
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
| Existing MemoryMesh Engine                                        |
| - retrieval.py · temporal.py · graph.py (NetworkX)                |
| - contradiction_engine.py (R0-R11) · pipeline.py · provenance.py  |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
| Single SQLite Database (memorymesh/memorymesh.db)                 |
+-------------------------------------------------------------------+
```

---

## 2. Installation & Dependencies

- **Python**: 3.10 or newer.
- **Official MCP Python SDK** (optional on constrained runtimes, recommended for workstation use): listed in `memorymesh/requirements.txt` as `mcp>=1.2.0`.

```bash
pip install -r memorymesh/requirements.txt
```

If `mcp` is not installed in a minimal Python 3.10+ environment, `memorymesh/mcp_server.py` automatically uses its built-in standards-compliant MCP JSON-RPC 2.0 runtime (`protocolVersion` `2025-03-26` / `2024-11-05`) so both STDIO and Streamable HTTP transports continue working identically.

---

## 3. Server Startup Commands

Run from the `memorymesh/` directory (or set `PYTHONPATH=/path/to/repo/memorymesh`):

### A. STDIO Transport (Recommended for Local AI IDEs & Desktop Apps)
```bash
PYTHONPATH=/path/to/repo/memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport stdio
```
- Reads newline-delimited JSON-RPC 2.0 messages from `stdin` and writes responses strictly to `stdout`.
- All diagnostic logs are written to `stderr`.

### B. Standalone Streamable HTTP Transport (Localhost-Bound by Default)
```bash
export MEMORYMESH_MCP_TOKEN="your-strong-random-token"
PYTHONPATH=/path/to/repo/memorymesh python3 memorymesh/memorymesh/mcp_server.py \
  --transport streamable-http --host 127.0.0.1 --port 8765
```
- Exposes `POST /mcp` (and `GET /health`).
- Requires `Authorization: Bearer <token>` on every `/mcp` call.

### C. Integrated Express Streamable HTTP Endpoint (`/mcp`)
When running the MemoryMesh web app (`npm run dev` or `npm start` on port `3000`), open the **Integrations** page in the dashboard to:
1. Enable **Remote Streamable HTTP (`/mcp`)**.
2. Click **Generate Token** (copy the one-time Bearer token).
3. Point compatible remote HTTP MCP clients to `http://127.0.0.1:3000/mcp` (or your HTTPS deployment URL + `/mcp`).

---

## 4. Client Configuration & Compatibility

You can copy pre-filled configs containing your exact local Python and script paths from the **Integrations** page inside the MemoryMesh UI.

### Claude Desktop (STDIO)
File path:
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "memorymesh": {
      "command": "/usr/bin/python3",
      "args": ["/abs/path/to/memorymesh/memorymesh/mcp_server.py", "--transport", "stdio"],
      "cwd": "/abs/path/to/memorymesh",
      "env": {
        "PYTHONPATH": "/abs/path/to/memorymesh",
        "MEMORYMESH_MCP_ALLOW_WRITE": "false"
      }
    }
  }
}
```
Restart Claude Desktop (Developer settings → Edit Config), then ask Claude what MemoryMesh tools are available.

### Cursor (`~/.cursor/mcp.json` or `.cursor/mcp.json`)
Supports both local `stdio` and authenticated Streamable HTTP:
```json
{
  "mcpServers": {
    "memorymesh": {
      "command": "/usr/bin/python3",
      "args": ["/abs/path/to/memorymesh/memorymesh/mcp_server.py", "--transport", "stdio"],
      "cwd": "/abs/path/to/memorymesh",
      "env": {
        "PYTHONPATH": "/abs/path/to/memorymesh",
        "MEMORYMESH_MCP_ALLOW_WRITE": "false"
      }
    }
  }
}
```
Verify under **Cursor Settings → MCP** that `memorymesh` lists all 7 tools.

### Visual Studio Code (`.vscode/mcp.json`)
VS Code uses a top-level `"servers"` object with `"type": "stdio"`:
```json
{
  "servers": {
    "memorymesh": {
      "type": "stdio",
      "command": "/usr/bin/python3",
      "args": ["/abs/path/to/memorymesh/memorymesh/mcp_server.py", "--transport", "stdio"],
      "cwd": "/abs/path/to/memorymesh",
      "env": {
        "PYTHONPATH": "/abs/path/to/memorymesh",
        "MEMORYMESH_MCP_ALLOW_WRITE": "false"
      }
    }
  }
}
```

### OpenAI / ChatGPT & Google Gemini Compatibility Notes
- **OpenAI / ChatGPT**: Browser-based ChatGPT cannot spawn local `stdio` subprocesses directly. Compatible ChatGPT tiers and the OpenAI Responses API require an HTTPS Streamable HTTP `/mcp` endpoint (or secure tunnel) with Bearer authentication; consumer tiers may limit custom connectors to read/fetch operations.
- **Google Gemini**: MemoryMesh already integrates Gemini on the server for extraction and query parsing. Consumer Gemini apps do not accept arbitrary local `stdio` MCP configs; Gemini Enterprise custom MCP data stores must be provisioned by a Google Cloud admin over authenticated Streamable HTTP.

---

## 5. Available Tools, Resources & Prompts

### MCP Tools
| Tool | Permission | Purpose |
| --- | --- | --- |
| `search_memory` | Read-only | Natural-language search returning records, dates, sources, confidence, and provenance. |
| `get_entity` | Read-only | Canonical entity details, aliases, current attributes, provenance, and relationships. |
| `get_entity_timeline` | Read-only | Bitemporal evolution with current values and superseded historical records. |
| `get_memory_relationships` | Read-only | Upstream/downstream dependencies, cycle flags, and change blast radius via NetworkX. |
| `explain_memory_decision` | Read-only | Actual decision rule, trust comparison, timestamp delta, and previous memory from `decision_log`. |
| `check_memory_conflicts` | Read-only | **Non-mutating** conflict & rule classification preview before proposing a change. |
| `add_memory` | Write (Off by default) | Submits statements through existing `ingest()` (`engineer_note`, `meeting_notes`, or `chat_message` only). |

### Read-Only Resources
- `memorymesh://overview`
- `memorymesh://entities`
- `memorymesh://memory/statistics`
- `memorymesh://memory/recent`
- `memorymesh://system/status`

### Reusable Prompts
- `understand_stored_context`
- `review_memory_changes`
- `explain_entity_history`
- `analyze_dependencies`

---

## 6. Permissions & Security Safeguards

1. **Read-only by default**: `add_memory` fails with a permission error unless explicitly enabled in the Integrations UI or via `MEMORYMESH_MCP_ALLOW_WRITE=true`.
2. **Source-trust enforcement**: External MCP clients can only submit `engineer_note` (`0.6`), `meeting_notes` (`0.5`), or `chat_message` (`0.3`). Claims of `manual_override`, `config_file`, `deploy_log`, or `architecture_doc` are rejected.
3. **Remote Bearer Authentication**: Streamable HTTP `/mcp` is disabled by default and requires a valid `Authorization: Bearer <token>` verified via constant-time comparison against `MEMORYMESH_MCP_TOKEN` or a salted scrypt hash. Tokens are never displayed again after initial creation.
4. **No SQL / Filesystem / Secret Exposure**: No generic SQL tool exists, all queries are parameterized, `additionalProperties: false` blocks unexpected tool fields, and API keys/DB paths/tokens are excluded from MCP responses and activity logs.

---

## 7. Working Example Demonstration

### Scenario 1: Resolving Current Python Version
1. MemoryMesh records:
   - `Server A uses Python 3.10` (source: `config_file`, `2026-01-10`).
   - Later deployment update: `Server A upgraded to Python 3.12` (source: `deploy_log`, `2026-06-10`).
2. User asks an MCP client: *"Which Python version does Server A currently use?"*
3. Client calls `search_memory(query="Which Python version does Server A currently use?")`.
4. MemoryMesh returns:
   - Current record: `value = "3.12"`, `status = "current"`, `source = "deploy_log"`, `previous_value = "3.10"`.

### Scenario 2: Explaining Why the Version Changed
1. User asks: *"Why did the Python version change?"*
2. Client calls `explain_memory_decision(memory_id=<current_memory_id>)`.
3. MemoryMesh returns the real `decision_log` audit entry:
   - `outcome = "REPLACE"`, `applied_rule = "R9"`
   - `previous_memory`: `Python 3.10` (`config_file`, `2026-01-10`)
   - `timestamp_comparison`: `newer_than_previous`
   - `explanation`: exact engine decision reason.

---

## 8. Troubleshooting

- **`add_memory` returns Permission Denied**: Enable writes in the **Integrations** tab or set `MEMORYMESH_MCP_ALLOW_WRITE=true`.
- **HTTP `/mcp` returns `401 Unauthorized`**: Enable **Remote Streamable HTTP**, generate a token (or set `MEMORYMESH_MCP_TOKEN`), and pass `Authorization: Bearer <token>`.
- **Client hangs over STDIO**: Verify `cwd` points to `memorymesh/` and no extra wrapper scripts print banners to `stdout`.
