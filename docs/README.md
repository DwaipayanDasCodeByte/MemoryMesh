# MemoryMesh Documentation Package

**MemoryMesh** is a deterministic, conflict-aware, bitemporal long-term AI memory engine and full-stack workbench. Instead of blindly appending statements into flat storage, MemoryMesh extracts structured assertions, normalizes attributes and entities, evaluates incoming facts against active, historical, scoped, and conflicting state using deterministic Python rules (`MANUAL` and `R0`–`R11`), preserves superseded history in SQLite, tracks multi-source provenance and entity dependencies, and shares memory across a React web workspace, an optional Streamlit dashboard, and a Model Context Protocol (MCP) server.

---

## Documentation Index

| Document | Audience | Contents |
| --- | --- | --- |
| [MemoryMesh_Technical_Documentation.md](MemoryMesh_Technical_Documentation.md) | Architects, Reviewers, Engineers | Complete A-to-Z 21-chapter engineering manual + Glossary & Coverage Audit Table |
| [MemoryMesh_Technical_Documentation.pdf](MemoryMesh_Technical_Documentation.pdf) | Evaluators, Leadership, Academic Submission | Multi-page formatted PDF edition of the complete technical manual |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Software Architects & Senior Engineers | System topology, 7 Mermaid diagrams, `cli_bridge.py` & MCP data flows, design decisions |
| [API_DOCUMENTATION.md](API_DOCUMENTATION.md) | Integrators & Backend Developers | Express REST routes (`/api/*`), `cli_bridge.py` JSON actions, MCP 7 tools / 5 resources / 4 prompts |
| [USER_GUIDE.md](USER_GUIDE.md) | Operators, QA, Product Reviewers | Landing page, all 10 React UI tabs, Streamlit dashboard, troubleshooting |
| [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md) | Maintainers & Contributors | Module map, DB schema v4, rule engine extension, `_compat.py`, tests & debugging |
| [MCP_INTEGRATION.md](MCP_INTEGRATION.md) | MCP Client Users | Existing STDIO and Streamable HTTP client setup guide (Claude Desktop, Cursor, VS Code) |

---

## Key Capabilities (Verified in Codebase)

- **Multi-Format Ingestion Adapters (`memorymesh/memorymesh/adapters.py`)**: Parses natural text (`text`), application/deployment log lines (`log`), nested/tabular/array JSON configurations (`json`), and EAV or wide-column CSV payloads (`csv`), enforcing a `256 KB` payload guard (`MAX_INPUT_BYTES`) and blocking `manual_override` spoofing.
- **Gemini Structured Extraction + Deterministic Fallback (`extractor.py`)**: Calls server-side `google-genai` (`GEMINI_MODEL`, defaulting to `gemini-4-hydrogen` in `config.py`) when `GEMINI_API_KEY` is valid and `use_llm=True`; falls back transparently to deterministic regex/pattern extraction (`extract_rules`) when offline, unkeyed, or throttled.
- **Deterministic Contradiction Engine (`contradiction_engine.py`)**: Evaluates `Fact` objects strictly top-to-bottom through `SECURITY_REJECT` -> `MANUAL` -> `R0`–`R11`, yielding `ADD`, `REPLACE`, `MODIFY`, `COEXIST`, `REJECT`, `FLAG_CONFLICT`, `PLAN`, or `UNDO` (handled by `undo_manual_override` in `pipeline.py`).
- **Bitemporal SQLite Storage & Integrity Auditor (`db.py`, `temporal.py`)**: Tracks `valid_from`, `valid_to`, and `recorded_at` across Schema v4 (`9` core/legacy tables), closes superseded records non-destructively (`status='historical'`), records corroborating rows in `memory_sources`, logs every action in `decision_log`, and validates 10+ invariants via `verify_database_integrity()`.
- **Entity Resolution & Cycle-Safe Dependency Graph (`entities.py`, `graph.py`, `graphLayout.ts`)**: Performs deterministic canonicalization + singularization, records borderline fuzzy matches (`0.80 <= score <= 0.95`, `difflib.SequenceMatcher`) in `entity_alias_suggestions` without auto-merging, tracks `depends_on` edges in a NetworkX `DiGraph`, detects strongly connected components via Tarjan's algorithm, computes transitive `impact_of_change()`, and renders an interactive hierarchical/force canvas in React.
- **Natural-Language & Point-in-Time Retrieval (`retrieval.py`)**: Answers current, `as_of`, timeline/history, upstream dependency, downstream impact, and entityless reverse-lookup questions deterministically (or via optional Gemini parsing), with scope fallback (`prod`/`staging`/`dev` -> `global`).
- **Cross-Platform MCP Server (`mcp_server.py`, `mcp_service.py`)**: Exposes `7` tools, `5` read-only resources, and `4` prompts via `stdio` or Bearer-authenticated Streamable HTTP (`/mcp`), defaulting to **read-only mode** and blocking external high-trust source spoofing.
- **Dual-Mode Evaluation Suite (`evaluation.py`, `EvaluationSuiteView.tsx`)**: Benchmarks **Standard Regression** (`13` scenarios + `2` manual-override checks + `20` input-format cases across `text`, `log`, `json`, `csv`) and read-only **My Data Evaluation** against live SQLite snapshots.

---

## Technology Stack Summary

| Layer | Technologies | Notes |
| --- | --- | --- |
| **Frontend SPA** | React 19, TypeScript, Vite 8, Tailwind CSS v4, `lucide-react`, `motion` | Commercial Landing Page (`/`) + 10-view Workspace (`/app`) |
| **HTTP API & Process Bridge** | Node.js (v22+ for `start`), Express 4, `tsx`, `dotenv` | `server.ts` on port `3000` spawns `memorymesh/cli_bridge.py` (`python3`) per request |
| **Core Memory Engine** | Python 3.10+, `sqlite3`, `_compat.py` stdlib fallbacks | Runs either with full `requirements.txt` deps or bare Python stdlib (`_compat.py`) |
| **AI SDK (Optional)** | `google-genai` (server-side Python + declared in `package.json`) | Strictly gated behind `GEMINI_API_KEY`; never called from browser JS |
| **Alt Python Dashboard** | Streamlit (`memorymesh/app.py`), `streamlit-agraph`, `pandas` | 7-page Python UI (omits Manual Entry, Integrations, and Evaluation Input-Format sub-views) |
| **MCP Integration** | `mcp>=1.2.0` (`FastMCP`) + built-in JSON-RPC 2.0 fallback (`mcp_server.py`) | Dual transport: `stdio` and Streamable HTTP (`POST /mcp`) |

---

## Quick Start

### 1. Install Dependencies

```bash
# Node.js frontend + Express server
npm install

# Python backend & optional extras
python3 -m venv .venv
source .venv/bin/activate
pip install -r memorymesh/requirements.txt
```

### 2. Configure Environment (Local `.env`)

```bash
cp .env.example .env
# Optional: set GEMINI_API_KEY=<your_google_ai_studio_key> inside .env
```

### 3. Run the Full-Stack Application

```bash
# Development server (Express + Vite SPA on http://localhost:3000)
npm run dev

# Or production build & run (requires Node.js >= 22.18 for native TypeScript execution)
npm run build
npm start
```

### 4. Optional Interfaces

```bash
# Standalone Streamlit UI (run inside memorymesh/)
cd memorymesh && streamlit run app.py

# STDIO MCP Server for AI clients
PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport stdio

# Offline Python test suite (91 tests across 13 files)
pytest -v memorymesh/tests
```

---

## Verified Local Evaluation Snapshot

Executed deterministically inside this workspace (`Python 3.11.2`, `_compat.py` stdlib mode, `use_llm=False`):

- **TypeScript & Vite Build**: `npm run lint` (`tsc --noEmit`) passed (`exit 0`); `npm run build` (`vite build`) compiled cleanly in `856 ms`.
- **Standard Regression (`run_evaluation(use_llm=False)`)**: `13 / 13` scenarios passed (`100.0%`), `16 / 16` steps passed across all 6 metrics (`conflict_detection_accuracy` `9/9`, `resolution_decision_accuracy` `16/16`, `historical_preservation` `4/4`, `retrieval_accuracy` `7/7`, `provenance_availability` `12/12`, `confidence_calibration` `6/6`), plus `2 / 2` manual override/undo checks.
- **Input Format Pipeline (`evaluate_input_formats(use_llm=False)`)**: `20 / 20` cases (`100.0%`) passed across Natural Text (`5/5`), Deployment Log (`5/5`), JSON Configuration (`5/5`), and CSV Rows (`5/5`).
- **Note**: `pytest` is not installed in the verification container, so the `91` pytest functions in `memorymesh/tests/` are inventoried and documented by inspection rather than executed live.

---

*Documentation generated strictly from inspected codebase files. See [MemoryMesh_Technical_Documentation.md](MemoryMesh_Technical_Documentation.md) for the complete 21-chapter engineering specification and Coverage Audit Table.*
