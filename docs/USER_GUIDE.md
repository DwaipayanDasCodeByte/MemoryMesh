# MemoryMesh User & Operator Guide

MemoryMesh provides three user-facing surfaces:
1. **Landing Page (`/`)**: Commercial product overview, live architectural walk-through, rule showcase, and workspace launch CTA (`src/components/LandingPage.tsx`).
2. **React Web Workspace (`/app`)**: Primary interactive operator console with 10 navigation sections (`src/App.tsx`).
3. **Standalone Streamlit Dashboard (`memorymesh/app.py`)**: Alternative 7-page Python/Streamlit UI for direct local Python usage.

> **Environment Note**: Live browser screenshots are omitted because no headless browser (`playwright`/`chromium`) is installed in the build container. Screenshot placeholders below indicate the exact view and UI elements captured when viewing `http://localhost:3000`.

---

## 1. Landing Page (`/`)

Navigating to `http://localhost:3000/` opens the MemoryMesh landing experience (`LandingPage.tsx`), featuring:
- Top navigation bar with section jumps (`Capabilities`, `Engine`, `Architecture`, `Security`) and **Launch Workspace** CTA routing to `/app`.
- Theme switch (`light` / `dark`) persisted via `src/theme.ts`.
- Interactive architecture and rule previews summarizing bitemporal versioning, deterministic `R0`–`R11` evaluation, and MCP cross-client sharing.

> `[SCREENSHOT PLACEHOLDER: Landing Page Hero & Interactive Architecture Preview at http://localhost:3000/]`

---

## 2. React Web Workspace (`/app`)

The left sidebar (`App.tsx`) organizes workflows into 10 views plus global demo controls (`Load Scenarios`, `Step`, `Reset DB`) and an Engine Health (`Verify Integrity`) banner.

### 2.1 Overview (`overview`)
- Displays KPI summary cards: Total Memories, Canonical Entities, Active Truths, Historical Archive, Open Conflicts, and Decisions Logged.
- Shows a status breakdown (`current`, `historical`, `plan`, `conflict`, `rejected`), action breakdown (`ADD`, `REPLACE`, `MODIFY`, `COEXIST`, `REJECT`, `FLAG_CONFLICT`, `PLAN`, `UNDO`), recent decision activity feed, and quick entity/memory lookup cards.

> `[SCREENSHOT PLACEHOLDER: Overview Dashboard with KPI Cards, Breakdown Bars, and Recent Decisions Feed]`

### 2.2 Ingest (`ingest`)
Allows ingesting statements in 4 explicit formats (`text`, `log`, `json`, `csv`):
1. **Input Format Selector**: Choose `Natural Text`, `Deployment Log`, `JSON Config`, or `CSV Rows`.
2. **Source Selector** *(applicable to Text / default source for JSON/CSV)*:
   - `config_file` (`1.0`), `deploy_log` (`0.9`), `architecture_doc` (`0.8`), `engineer_note` (`0.6`), `meeting_notes` (`0.5`), `chat_message` (`0.3`).
   - Note: `manual_override` is intentionally **excluded** from automated ingestion and rejected by `SECURITY_REJECT`.
3. **Effective Timestamp**: Optional ISO timestamp (`YYYY-MM-DDTHH:MM:SS`). Note that in `Deployment Log` mode, **per-line log timestamps override the form fallback timestamp**.
4. **LLM Extraction Toggle (`use_llm`)**: Enables `google-genai` structured extraction when `GEMINI_API_KEY` is configured (`geminiActive === true`); silently falls back to deterministic rules when disabled or unkeyed.
5. **Decision Feedback Card (`DecisionSummaryCard.tsx`)**: Immediately shows extracted entity/attribute/value, applied rule ID (`R0`–`R11`), explanation, provenance merge or superseded value, and any downstream compatibility warnings.

> `[SCREENSHOT PLACEHOLDER: Ingest View with Format Tabs (Text / Log / JSON / CSV) and Decision Summary Card]`

#### Supported Ingestion Examples
- **Natural Text**: `"Billing Service migrated to Python 3.12"` or `"We might upgrade Server A to Python 3.13"` (`PLAN`).
- **Deployment Log**:
  ```text
  2026-12-04 10:30:00 INFO api-gateway upgraded to Python 3.12
  [2026-12-04T11:00:00Z] WARN deploy API-Gateway postgres=15.4 scope=prod
  2026-12-04 12:15:00 ERROR Server-A deployment to Python 3.13 failed; rolled back
  ```
  *(Failed/`ERROR`/`CRITICAL` lines emit `R0` "No fact: failure event"; `DEBUG` lines are skipped unless `LOG_INCLUDE_DEBUG=true`; `WARN` reduces confidence by `LOG_WARN_CONFIDENCE_DELTA=0.10`.)*
- **JSON Config**: Nested (`{"server": "Server A", "environment": "production", "runtime": {"language": "Python", "version": "3.12"}}`), array of objects, or entity-keyed map.
- **CSV Rows**: EAV (`entity,attribute,value,scope`) or wide tabular headers (`server,environment,language,version`).

### 2.3 Manual Entry (`manual`)
Implemented in `src/components/ManualEntryView.tsx` and `UndoOverrideModal.tsx`:
- **When to Use**: When an authorized human operator must assert, correct, or supersede an active/conflicting fact with `confidence = 1.0` and `source_trust = 1.0`.
- **Mandatory Fields**: `Entity`, `Attribute` (with registry autocomplete), `Value`, `Asserted By` (human operator name), and `Reason for Override` (stored in `decision_log.metadata_json`).
- **Force Replace Checkbox**: Replaces the active same-scope memory (`MANUAL / FORCE_REPLACE`), **unless** an equal-timestamp (`<= 60s`) equal/higher-trust (`>= 0.85`) memory differs, which triggers the equal-timestamp safeguard (`FLAG_CONFLICT`) instead.
- **Preserved System Confidence**: When invoked from an existing decision/memory row (`Override` shortcut), `system_confidence` is saved alongside `confidence = 1.0` for audit comparison.
- **Reversible Undo (`UndoOverrideModal.tsx`)**: Safely closes the manual override as `historical` (`valid_to = undo_ts`) and restores the superseded record (`MANUAL_UNDO`)—blocked (`UNDO_BLOCKED`) if newer truths have already superseded it.

> `[SCREENSHOT PLACEHOLDER: Manual Entry Form & Undo Override Modal]`

### 2.4 Entity Timeline (`timeline`)
- Select any active canonical entity (`entities` where `merged_into IS NULL`) and optional attribute/scope filters.
- Inspect every `current`, `historical`, `plan`, `conflict`, and (optionally) `rejected` memory ordered chronologically, complete with `valid_from` -> `valid_to`, `supersedes_id` lineage, corroborating `memory_sources` badges, `Override` shortcuts, and entity type reclassification (`server | app | service | database | cache | person | org | device | other`).

### 2.5 Ask Memory (`ask`)
- Enter natural-language questions across 5 deterministic intents (`retrieval.py`):
  - **Current**: `"What does Server A run now?"` / `"What does Billing Service run in prod?"`
  - **Point-in-Time (`as_of`)**: `"What did Server A run in March?"` or `"as of 2026-06-15"`
  - **Timeline/History**: `"Show Python version history for Server A"`
  - **Downstream Impact**: `"What breaks if Server A changes?"`
  - **Upstream Dependencies / Reverse Lookup**: `"What does App B depend on?"` or `"Which services use Python 3.12?"`
- Includes optional toggles for `Include Plans` and `Use Gemini Question Parser`.
- Renders a synthesized narrative banner, provenance cards with `previous_value` transitions, and conflict banners if the queried attribute is currently in `conflict`.

> `[SCREENSHOT PLACEHOLDER: Ask Memory Q&A View with Temporal Query Result & Provenance Cards]`

### 2.6 Memory Graph (`graph`)
Implemented in `MemoryGraphCanvas.tsx` and `graphLayout.ts`:
- **Interactive SVG Canvas**: Displays **all** active entities (including isolated nodes with `0` dependencies), directed `depends_on` edges with arrowheads, Bezier curves + label collision avoidance, and red/amber badges highlighting **circular dependencies** (Tarjan strongly connected components).
- **Layout Modes**: Toggle between **Hierarchical** (cycle-safe Sugiyama-style layered layout) and **Force-Directed** simulation.
- **Navigation & Controls**: Smooth mouse-wheel zoom, drag pan, Fit-to-Screen, Fullscreen toggle, interactive Minimap, node-type filter pills, cycle-only filter, search jump, and clickable edge/node inspection drawer showing `up` / `down` degrees, `impact_of_change()`, and compatibility constraints (e.g., `requires Python >= 3.11`).

> `[SCREENSHOT PLACEHOLDER: Interactive Memory Graph Canvas in Hierarchical Mode with Cycle Highlight & Minimap]`

### 2.7 Conflicts & Duplicate Alias Queue (`conflicts`)
- **Open & Resolved Conflicts**: Side-by-side comparison of competing `memory_a` and `memory_b` (`value`, `source`, `source_trust`, `valid_from`, `confidence`). Operators can pick **Keep A**, **Keep B**, or **Both Valid in Different Scopes** (assigning distinct scope names like `staging` / `prod`).
- **Alias Merge & Suggestions**: Review pending fuzzy-duplicate suggestions (`0.80 <= similarity <= 0.95`) generated by `resolve_entity_with_details()`, click **Merge into Canonical** (`ALIAS_MERGE`), or **Keep Separate** (`ALIAS_KEEP_SEPARATE`), or run manual alias merges.

### 2.8 Decision Log (`decisions`)
- Full reverse-chronological audit ledger (`decision_log`) filterable by action (`ADD`, `REPLACE`, `MODIFY`, `COEXIST`, `REJECT`, `FLAG_CONFLICT`, `PLAN`, `UNDO`), rule ID, extractor (`rules`, `llm`, `structured`, `manual`), and free-text search.
- Each entry expands to reveal `input_text`, `affected_memory_ids`, `warnings`, `metadata_json`, and one-click `Override` / `Undo` actions.

### 2.9 Evaluation Suite (`evaluation`)
Implemented in `EvaluationSuiteView.tsx` with two tabs:
1. **Standard Regression**: Runs inside an isolated in-memory SQLite database (`:memory:`), verifying all `13` scenarios (`16` steps), `2` manual override/undo checks, and `20` input-format benchmark cases (`Text`, `Log`, `JSON`, `CSV`), reporting 6 core metrics and `Verify Integrity` invariant results.
2. **My Data Evaluation**: Read-only verification against live database records (supporting `Recent`, `Date Range`, and `Evaluate All` filters with deterministic SHA-256 fingerprint caching + manual `Refresh`).

> `[SCREENSHOT PLACEHOLDER: Evaluation Suite View Showing Standard Regression Metrics and Input Format Breakdown]`

### 2.10 Integrations — MCP (`integrations`)
Implemented in `IntegrationsView.tsx`:
- Inspect MCP server status (`MemoryMesh 1.0.0`, SDK vs built-in JSON-RPC mode, `7` tools, `5` resources, `4` prompts).
- Toggle **Allow MCP Writes** (defaults to Read-Only; disables `add_memory` when off) and **Enable Streamable HTTP (`/mcp`)**.
- Generate (one-time copy) or revoke a remote Bearer token (`mm_mcp_...`), copy pre-built client snippets for Claude Desktop, Cursor, VS Code, or curl, and monitor/clear the sanitized MCP Activity Log.

---

## 3. Standalone Streamlit Dashboard (`memorymesh/app.py`)

Running `streamlit run app.py` inside `memorymesh/` launches a 7-page Python dashboard sharing the same core `memorymesh` engine:
1. `Overview`
2. `Ingest Memory`
3. `Entity Timeline`
4. `Ask Memory`
5. `Memory Graph` (`streamlit-agraph` with `networkx` fallback summary)
6. `Conflicts` (includes manual alias merge)
7. `Decision Log & Evaluation`

> **Feature Parity Note**: The Streamlit UI omits the dedicated `Manual Entry & Undo` page (`ManualEntryView.tsx`), the `Integrations (MCP)` page (`IntegrationsView.tsx`), and the `My Data` / `Input Formats` sub-tabs present in the React web UI.
