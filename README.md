# MemoryMesh

MemoryMesh is a conflict-aware, bitemporal long-term AI memory system. Instead of blindly appending facts, MemoryMesh extracts structured assertions, normalizes attributes and entities, evaluates incoming updates against active, historical, and scoped memories using deterministic rules (`R0`–`R11` and `MANUAL`), preserves superseded history in SQLite, tracks provenance and dependencies, and exposes shared memory over a web UI, Streamlit dashboard, and Model Context Protocol (MCP) server.

## Main Features

- **Multi-Format Ingestion**: Supports Natural Text, Deployment Log Lines, JSON Configurations, and CSV Rows through dedicated input adapters (`adapters.py`).
- **Gemini Extraction with Deterministic Fallback**: Uses the server-side Google GenAI Python SDK (`google-genai`) when `GEMINI_API_KEY` is configured, and falls back transparently to regex/rule-based extraction (`extract_rules`) when offline or unkeyed.
- **Deterministic Conflict Engine (`R0`–`R11`)**: Evaluates additions, replacements, modifications, scoped coexistence, multi-valued coexistence, hedged plans (`PLAN`), stale/low-trust rejections (`REJECT`), and trust-tie conflicts (`FLAG_CONFLICT`).
- **Human Override & Safe Undo (`MANUAL` / `MANUAL_UNDO`)**: Allows authorized operators to add, correct, or force-replace memories with mandatory attribution (`asserted_by`) and reason tracking, plus reversible undo that preserves audit history.
- **Bitemporal SQLite Storage & Audit Log**: Never deletes superseded records—closes them with `valid_to` and `status="historical"`, merges corroborating provenance in `memory_sources`, and logs every decision in `decision_log`.
- **Interactive Dependency Graph**: Builds a NetworkX `DiGraph` over canonical entities and `depends_on` edges, highlights cycles and transitive impact (`impact_of_change`), and renders an interactive graph canvas in the React UI.
- **Dual-Mode Evaluation Suite**:
  - **My Data Evaluation**: Read-only verification of live ingested records, replacements, rejections, overrides, and undo operations.
  - **Standard Regression**: Executes 13 predefined test scenarios and input-format pipeline checks inside an isolated in-memory SQLite database.
- **MCP Cross-Platform Integration**: Exposes 7 MCP tools, 5 read-only resources, and 4 evidence prompts over STDIO and Bearer-authenticated Streamable HTTP (`/mcp`), read-only by default with explicit write authorization.

## Technology Stack

- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS v4, Lucide Icons, Motion
- **Node Server / API Bridge**: Express (`server.ts`), `tsx`, `dotenv`
- **Python Backend**: Python 3.10+, SQLite (`sqlite3`), Pydantic v2, NetworkX, `google-genai`, `python-dotenv`, `python-dateutil`
- **Alternative UI**: Streamlit (`memorymesh/app.py`), `streamlit-agraph`, `pandas`
- **Protocol & Testing**: Model Context Protocol (`mcp>=1.2.0` + stdlib JSON-RPC fallback), `pytest`

## Project Directory Structure

```text
.
├── .env.example                 # Root environment variable template (placeholders only)
├── .gitignore                   # Repository exclusion rules (secrets, DBs, build/cache files)
├── README.md                    # Project documentation and setup guide
├── package.json                 # Node.js / frontend scripts and dependencies
├── bun.lock                     # Node dependency lockfile
├── server.ts                    # Express server + Vite dev/static middleware + Python CLI bridge
├── index.html                   # SPA entry HTML
├── vite.config.ts               # Vite & Tailwind CSS configuration
├── tsconfig.json                # TypeScript configuration
├── docs/
│   └── MCP_INTEGRATION.md       # Detailed MCP client & transport guide
├── src/
│   ├── main.tsx                 # React entry point
│   ├── RootRouter.tsx           # Commercial landing page / workspace switcher
│   ├── App.tsx                  # Main MemoryMesh web workspace
│   ├── memoryFormatters.ts      # Display formatters and rule explanations
│   ├── theme.ts                 # Light/dark theme state
│   └── components/              # LandingPage, EvaluationSuiteView, MemoryGraphCanvas, IntegrationsView, etc.
└── memorymesh/
    ├── .env.example             # Standalone Python/Streamlit env template
    ├── .gitignore               # Python-local exclusion rules
    ├── requirements.txt         # Python dependencies
    ├── app.py                   # Standalone Streamlit dashboard
    ├── cli_bridge.py            # JSON stdin/stdout bridge called by server.ts
    ├── data/
    │   ├── scenarios.py         # 13 deterministic regression scenarios
    │   └── seed_scenarios.py    # Helper script for scenario seeding
    ├── memorymesh/
    │   ├── __init__.py          # Public Python package exports
    │   ├── _compat.py           # Package imports + stdlib fallbacks (dotenv, dateutil, pydantic, networkx)
    │   ├── adapters.py          # Natural text, log line, JSON config, and CSV row parsers
    │   ├── config.py            # Source trust scores, attribute registry, thresholds, env config
    │   ├── conflicts.py         # Open conflict listing & resolution helpers
    │   ├── contradiction_engine.py # Deterministic R0–R11 decision rules
    │   ├── db.py                # SQLite schema, migrations, CRUD, and integrity checks
    │   ├── entities.py          # Canonical entity resolution, aliases, and fuzzy matching
    │   ├── extractor.py         # Gemini structured extraction + deterministic rule fallback
    │   ├── graph.py             # NetworkX dependency graph & transitive impact analysis
    │   ├── mcp_server.py        # MCP STDIO & Streamable HTTP server
    │   ├── mcp_service.py       # Shared MCP tool/resource handlers & token auth
    │   ├── models.py            # Pydantic models (Fact, MemoryRecord, Decision, ConflictCase)
    │   ├── pipeline.py          # Ingestion, manual_override, undo_manual_override transactions
    │   ├── provenance.py        # Trust weights & corroborating source tracking
    │   ├── retrieval.py         # Scoped/temporal queries & natural-language answer()
    │   └── temporal.py          # Bitemporal get_current, get_as_of, get_history, timeline
    └── tests/                   # Automated unit & integration test suite
```

## Prerequisites

- **Node.js**: 20.x or newer (`npm` or `bun`)
- **Python**: 3.10 or newer (`pip` / `venv`)
- **Optional**: A Google AI Studio Gemini API key (if omitted, MemoryMesh runs using its deterministic rule-based extractor)

## Installation

### 1. Clone the repository

```bash
git clone <your-repository-url>
cd <repository-folder>
```

### 2. Install Node.js dependencies

Using `npm`:

```bash
npm install
```

Or using `bun`:

```bash
bun install
```

### 3. Install Python dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r memorymesh/requirements.txt
```

On Windows PowerShell, activate the virtual environment with:

```powershell
.venv\Scripts\Activate.ps1
```

## Environment Variable Setup

Create your local `.env` file by copying `.env.example` in the repository root. **Never commit `.env` to Git.**

```bash
cp .env.example .env
```

Available variables:

| Variable | Description | Default / Example |
| --- | --- | --- |
| `GEMINI_API_KEY` | Google AI Studio API key for server-side Gemini extraction & NL parsing | `your_gemini_api_key_here` |
| `GEMINI_MODEL` | Gemini model identifier | `gemini-4-hydrogen` |
| `MEMORYMESH_DB_PATH` | SQLite database path (resolved relative to `memorymesh/` or absolute) | `memorymesh.db` |
| `APP_URL` | Public URL if hosted behind a proxy | `http://localhost:3000` |
| `MEMORYMESH_MCP_ALLOW_WRITE` | Allow authorized MCP clients to call `add_memory` (`true`/`false`) | `false` |
| `MEMORYMESH_MCP_REMOTE_ENABLED` | Enable remote `/mcp` Streamable HTTP endpoint (`true`/`false`) | `false` |
| `MEMORYMESH_MCP_TOKEN` | Bearer token for standalone/remote `/mcp` HTTP access | *(empty)* |
| `MEMORYMESH_MCP_HOST` | Host bind for standalone MCP HTTP server | `127.0.0.1` |
| `MEMORYMESH_MCP_PORT` | Port for standalone MCP HTTP server | `8765` |
| `DISABLE_HMR` | Disable Vite HMR file watching (`true`/`false`) | `false` |

### Configuring the Gemini API Key Locally

1. Generate an API key in Google AI Studio.
2. Open your local `.env` file and set:
   ```dotenv
   GEMINI_API_KEY=your_actual_key
   ```
3. Restart the server so the updated environment variable is loaded.

`GEMINI_API_KEY` is read **exclusively on the backend** (`memorymesh/memorymesh/extractor.py` and `retrieval.py` via Python `os.getenv`, with `.env` loaded by Express `dotenv/config` and Python `python-dotenv`). No API key is exposed to frontend JavaScript/React bundles.

## Running the Application

### Full-Stack Web Application (Express Backend + React/Vite Frontend)

Development mode (serves backend API routes and Vite frontend together on port `3000`):

```bash
npm run dev
```

Open `http://localhost:3000` in your browser.

Production build & start:

```bash
npm run build
npm start
```

TypeScript check:

```bash
npm run lint
```

### Standalone Streamlit Dashboard (Optional)

```bash
cd memorymesh
streamlit run app.py
```

### MCP Server (Optional)

For STDIO or Streamable HTTP MCP client setup (Claude Desktop, Cursor, VS Code, etc.), see [docs/MCP_INTEGRATION.md](docs/MCP_INTEGRATION.md):

```bash
PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport stdio
```

## Running Tests

Run the offline Python test suite (Gemini calls are mocked or fall back cleanly to rules):

```bash
pytest -v memorymesh/tests
```

If running from inside `memorymesh/`:

```bash
cd memorymesh
pytest -v tests
```
