# MemoryMesh — Complete A-to-Z Technical Documentation

**Document Version:** 1.0  
**Project Name:** MemoryMesh (`metadata.json`: *"Conflict-aware long-term AI memory system"*)  
**Codebase Scope:** React 19 + TypeScript SPA, Express/Vite Host (`server.ts`), Python 3.10+ Memory Engine (`memorymesh/`), Optional Streamlit UI (`memorymesh/app.py`), and Model Context Protocol Server (`mcp_server.py` / `mcp_service.py`)

---

## Table of Contents

1. Executive Summary
2. System Overview & Problem Statement
3. Functional & Non-Functional Requirements
4. High-Level System Architecture (with Mermaid Diagrams)
5. End-to-End Workflows & Component Interactions
6. Technology Stack & Dependencies
7. Repository & Directory Structure
8. Database Design, Schema v4 & Temporal Data Model
9. Ingestion Adapters & Extraction Pipeline
10. Entity Resolution, Alias Suggestions & Canonical Merging
11. Deterministic Contradiction Engine (`MANUAL` & `R0`–`R11`)
12. Provenance, Source Trust & Audit Trail (`decision_log`)
13. Conflict Queue & Human Manual Override / Safe Undo
14. Memory Dependency Graph, Cycle Detection & Layout Visualization
15. Retrieval Engine & Natural-Language Question Answering
16. Model Context Protocol (MCP) Cross-Platform Integration
17. Frontend Architecture & User Interface Guide (Web SPA & Streamlit)
18. Evaluation Suite, Local Verification & Testing Inventory
19. Security, Privacy & Discrepancy Analysis
20. Setup, Installation & Deployment Operations
21. Future Roadmap, Limitations & Recommendations

- **Appendix A:** Glossary of Terms
- **Appendix B:** Complete Environment Variable Reference
- **Appendix C:** Documentation Coverage & Discrepancy Audit Table

---

## Chapter 1 — Executive Summary

**MemoryMesh** is a deterministic, conflict-aware, bitemporal long-term AI memory infrastructure built to prevent silent state corruption in evolving engineering environments and cross-platform AI assistants. Conventional retrieval-augmented memory stores treat facts as flat text chunks, allowing outdated chat messages, speculative plans, or conflicting deployments to coexist silently or overwrite authoritative configuration state.

MemoryMesh resolves this by separating **probabilistic extraction** from **deterministic judgment**:

- **Multi-Format Ingestion (`adapters.py`, `extractor.py`)**: Converts natural text, application/deployment logs, JSON configurations, and CSV rows into strongly typed `Fact` models (`models.py`), optionally leveraging the Google Gemini API (`google-genai`) while guaranteeing deterministic regex/rule fallback offline.
- **Deterministic Contradiction Engine (`contradiction_engine.py`)**: Evaluates incoming facts top-to-bottom across `SECURITY_REJECT`, `MANUAL` (validated human override), and rules `R0`–`R11` to emit an explicit `Decision` (`ADD`, `REPLACE`, `MODIFY`, `COEXIST`, `REJECT`, `FLAG_CONFLICT`, `PLAN`, or `UNDO`).
- **Non-Destructive Bitemporal Storage (`db.py`, `temporal.py`)**: Persists every fact in SQLite Schema v4 with `valid_from`, `valid_to`, `recorded_at`, `supersedes_id`, corroborating `memory_sources`, open/resolved `conflicts`, and an immutable `decision_log`.
- **Entity & Dependency Graph (`entities.py`, `graph.py`, `MemoryGraphCanvas.tsx`)**: Normalizes entity aliases without unsafe fuzzy auto-merging, constructs a directed dependency graph (`NetworkX` or stdlib fallback), flags strongly connected cycles via Tarjan's algorithm, and warns operators of transitive downstream impact (`impact_of_change()`).
- **Cross-Platform Access**: Accessible via a React 19 SPA (`/` commercial landing page + `/app` 10-view console), an optional 7-page Streamlit dashboard (`memorymesh/app.py`), Express REST endpoints (`/api/*`), and an MCP server (`stdio` and Bearer-authenticated Streamable HTTP `/mcp`) exposing 7 tools, 5 resources, and 4 prompts.

---

## Chapter 2 — System Overview & Problem Statement

### 2.1 Why Flat AI Memory Fails
Engineering knowledge changes over time and arrives from heterogeneous channels of unequal authority (`config_file`, `deploy_log`, `architecture_doc`, `engineer_note`, `meeting_notes`, `chat_message`). Naive append-only memory suffers from five failure modes:
1. **Stale Override**: An old chat quote or historical log overwrites a newer production deployment.
2. **Low-Trust Pollution**: A casual message overrides an authoritative configuration file.
3. **Scope Collapse**: A staging experiment (`Python 3.10`) collides with production (`Python 3.12`) instead of coexisting per scope.
4. **Plan vs. Fact Confusion**: Speculative intent (*"We might upgrade to Python 3.13"*) is treated as live state.
5. **Silent Contradiction & Missing Auditability**: Equal-tier disagreements vanish without flagging human review or explaining why an answer changed.

### 2.2 Core Design Pillars in MemoryMesh
- **Bitemporal Validity**: Distinguishes *when a fact was true in reality* (`valid_from` / `valid_to`) from *when MemoryMesh recorded it* (`recorded_at`).
- **Trust vs. Confidence Separation**: Separates source reliability (`source_trust` fixed in `SOURCE_TRUST`) from claim certainty (`confidence`), preserving `system_confidence` whenever a human sets `confidence = 1.0` via `manual_override()`.
- **Idempotent Transactions & Replay Protection**: Every `ingest()` executes inside an explicit SQLite `BEGIN ... COMMIT` transaction and detects identical `(input_text, timestamp, source)` replays (`_check_idempotent_replay()`).
- **Shared Cross-Client Brain (MCP)**: AI IDEs and assistants query one centralized SQLite memory graph under read-only defaults and explicit authorization gates.

---

## Chapter 3 — Functional & Non-Functional Requirements

### 3.1 Functional Requirements (Verified Implemented)
- **FR-1 Multi-Format Ingestion**: Accept `text`, `log`, `json`, and `csv` up to `256 KB` (`MAX_INPUT_BYTES`), normalizing attributes against `ATTRIBUTE_REGISTRY` (`config.py`).
- **FR-2 Deterministic Rule Evaluation**: Classify every fact using `SECURITY_REJECT`, `MANUAL`, and `R0`–`R11` with zero LLM participation in conflict decisions.
- **FR-3 Temporal Queries & Q&A**: Support current state (`get_current`), point-in-time (`get_as_of`), ordered lineage (`get_history`/`timeline`), and natural-language Q&A (`retrieval.answer()`).
- **FR-4 Human Governance**: Support `manual_override`, `undo_manual_override` (`MANUAL_UNDO` / `UNDO_BLOCKED`), conflict resolution (`A`, `B`, `both_valid_different_scopes`), alias merging (`ALIAS_MERGE`), suggestion dismissal (`ALIAS_KEEP_SEPARATE`), and entity type overrides.
- **FR-5 Dependency & Cycle Analysis**: Track `depends_on` edges, detect cycles, inspect compatibility notes (`requires <tech> <op> <ver>`), and visualize nodes/edges interactively.
- **FR-6 Cross-Platform MCP Server**: Serve 7 tools, 5 resources, and 4 prompts over `stdio` and Streamable HTTP `/mcp`.
- **FR-7 Self-Auditing Evaluation**: Run Standard Regression (`13` scenarios + manual checks + `20` input-format cases) and read-only My Data checks plus `verify_database_integrity()`.

### 3.2 Non-Functional Requirements
- **Determinism & Offline Resilience**: `memorymesh/_compat.py` supplies pure-Python stdlib fallbacks for `python-dotenv`, `python-dateutil`, `pydantic`, and `networkx`, allowing offline deterministic execution even without external pip wheels.
- **Data Integrity**: Enforced via SQLite `PRAGMA foreign_keys = ON`, non-destructive updates, and 10+ automated invariants in `verify_database_integrity()`.
- **Security**: No `GEMINI_API_KEY` in client JS bundles; external MCP writes disabled by default (`allow_writes=false`); remote HTTP tokens stored strictly as salted `scrypt` (`n=16384, r=8, p=1`) hashes verified via `hmac.compare_digest`.

---

## Chapter 4 — High-Level System Architecture

MemoryMesh uses a multi-tier local host architecture on port `3000`:

```mermaid
flowchart TB
    subgraph Clients["Client Surfaces"]
        Browser["React 19 SPA\n/ Landing & /app Workspace"]
        Streamlit["Optional Streamlit UI\n(memorymesh/app.py)"]
        MCPClient["External MCP Clients\n(STDIO or Bearer HTTP)"]
    end

    subgraph Host["Node.js / Express Host (server.ts :3000)"]
        Vite["Vite Dev Middleware\nor dist/ Static SPA"]
        RestAPI["Express REST API\n/api/* routes"]
        MCPRoute["Streamable HTTP Proxy\nALL /mcp"]
    end

    subgraph Python["Python Bridge & Core Engine (memorymesh/)"]
        Bridge["cli_bridge.py\n(JSON stdin/stdout)"]
        MCP["mcp_server.py + mcp_service.py"]
        Core["pipeline / adapters / extractor / entities\ncontradiction_engine / temporal / retrieval / graph"]
    end

    subgraph Data["Storage & External LLM"]
        SQLite[("memorymesh.db\nSQLite Schema v4")]
        RuntimeJSON[("mcp_runtime.json")]
        Gemini["Google Gemini API\n(Optional Server-Side)"]
    end

    Browser --> Vite
    Browser --> RestAPI
    MCPClient -->|STDIO| MCP
    MCPClient -->|HTTP POST + Bearer| MCPRoute
    RestAPI -->|spawn python3| Bridge
    MCPRoute -->|spawn python3| Bridge
    Bridge --> Core
    Bridge --> MCP
    Streamlit --> Core
    MCP --> Core
    MCP --> RuntimeJSON
    Core --> SQLite
    Core -.->|use_llm & key set| Gemini
```

### Component Breakdown Diagram

```mermaid
flowchart LR
    subgraph Frontend["src/ Frontend"]
        Router["RootRouter.tsx"] --> Landing["LandingPage.tsx"]
        Router --> Workspace["App.tsx (10 Views)"]
        Workspace --> GraphUI["MemoryGraphCanvas.tsx + graphLayout.ts"]
        Workspace --> EvalUI["EvaluationSuiteView.tsx"]
        Workspace --> MCPUI["IntegrationsView.tsx"]
        Workspace --> ManualUI["ManualEntryView.tsx + UndoOverrideModal.tsx"]
    end
    subgraph Engine["memorymesh/memorymesh/"]
        Config["config.py"] --> Contradict["contradiction_engine.py"]
        Compat["_compat.py"] --> Models["models.py"]
        DB["db.py"] --> Pipeline["pipeline.py"]
        Adapters["adapters.py"] --> Extractor["extractor.py"]
        Extractor --> Pipeline
        Entities["entities.py"] --> Pipeline
        Contradict --> Pipeline
        Graph["graph.py"] --> Pipeline
    end
```

---

## Chapter 5 — End-to-End Workflows & Component Interactions

### 5.1 Ingestion Workflow

```mermaid
sequenceDiagram
    actor Operator
    participant UI as React / MCP / Streamlit
    participant Bridge as server.ts -> cli_bridge.py
    participant Adapt as adapters.py / extractor.py
    participant Engine as entities.py + contradiction_engine.py
    participant DB as SQLite (pipeline.py)

    Operator->>UI: Input payload + source + input_type + timestamp
    UI->>Bridge: POST /api/ingest
    Bridge->>Adapt: Parse (text / log / json / csv)
    Note over Adapt: Enforce 256 KB max & reject source='manual_override'
    Adapt-->>Bridge: list[Fact]
    Bridge->>DB: BEGIN Transaction
    loop Each Fact
        Bridge->>Engine: Resolve entity (exact/alias or new + suggestion)
        Bridge->>Engine: Fetch candidates & evaluate MANUAL / R0-R11
        Engine-->>Bridge: Decision (action, rule_id, reason, close_old)
        Bridge->>DB: Insert/close memories, merge provenance, add dependency/conflict, log decision
    end
    Bridge->>DB: COMMIT & export refreshed state
    Bridge-->>UI: decisions[] + state
```

### 5.2 Question Answering & Retrieval Workflow

```mermaid
flowchart TD
    Q["User Question"] --> Parse{"use_llm=True &\nGemini active?"}
    Parse -->|Yes| Gem["_parse_question_with_gemini()"]
    Parse -->|No / Error| Rules["_parse_question_rules()\nLongest entity/alias match + regex intent/attr/scope/date"]
    Gem --> EntCheck{"Entity found?"}
    Rules --> EntCheck
    EntCheck -->|No| Rev["_reverse_lookup_by_attribute_or_value()"]
    EntCheck -->|Yes| Intent{"Intent"}
    Intent -->|impact| Imp["graph.impact_of_change()"]
    Intent -->|history| Hist["temporal.get_history() / timeline()"]
    Intent -->|as_of| AsOf["temporal.get_as_of() (scope -> global)"]
    Intent -->|current| Curr["temporal.get_current() (scope -> global)"]
```

### 5.3 Deployment & Runtime Topology

```mermaid
flowchart TB
    Env[".env (GEMINI_API_KEY, MEMORYMESH_MCP_*)"] --> Node["Express + Vite / dist (port 3000)"]
    Node -->|execFile python3| PyBridge["memorymesh/cli_bridge.py"]
    PyBridge --> DB[("memorymesh/memorymesh.db")]
    PyBridge --> RT[("mcp_runtime.json")]
    ST["Streamlit (app.py :8501)"] --> DB
    IDE["AI IDE (STDIO)"] --> MCPPy["mcp_server.py --transport stdio"] --> DB
```

---

## Chapter 6 — Technology Stack & Dependencies

### 6.1 Node.js / Frontend Dependencies (`package.json`)
- **Runtime**: `react` (`^19.0.1`), `react-dom` (`^19.0.1`), `express` (`^4.21.2`), `vite` (`^8.3.0`), `@tailwindcss/vite` (`^4.3.3`), `tailwindcss` (`^4.3.3`), `@vitejs/plugin-react` (`^6.1.1`), `lucide-react` (`^0.546.0`), `motion` (`^12.23.24`), `dotenv` (`^17.2.3`), `@google/genai` (`^2.4.0` — listed in `package.json`, though LLM calls are performed by the Python backend).
- **Dev**: `typescript` (`^7.0.2`), `tsx` (`^4.21.0`), `esbuild` (`^0.25.0`), `@types/node`, `@types/react`, `@types/react-dom`, `@types/express`, `autoprefixer`.
- **NPM Scripts**:
  - `dev`: `tsx server.ts`
  - `start`: `node server.ts` *(Verified on Node `v22.23.5` via native TypeScript stripping; Node `<22.18` requires `tsx`)*
  - `build`: `vite build`
  - `preview`: `vite preview`
  - `lint`: `tsc --noEmit`

### 6.2 Python Dependencies (`memorymesh/requirements.txt`)
- Required/Supported libraries: `streamlit`, `networkx`, `pydantic>=2.0`, `google-genai`, `python-dotenv`, `pandas`, `pytest`, `streamlit-agraph`, `python-dateutil`, `mcp>=1.2.0`.
- Commented out (not implemented): `# sentence-transformers`.
- **Stdlib Portability**: Core memory ingestion, rule evaluation, MCP JSON-RPC server, and evaluation benchmark all run on bare Python `>=3.10` via `_compat.py`.

---

## Chapter 7 — Repository & Directory Structure

| Path | Role |
| --- | --- |
| `server.ts` | Express server (`:3000`), Vite middleware (dev) / `dist/` static hosting (prod), `/api/*` + `/mcp` endpoints spawning `cli_bridge.py` |
| `src/RootRouter.tsx`, `src/App.tsx` | SPA router (`/` Landing, `/app` Workspace) and 10-view React console |
| `src/components/LandingPage.tsx` | Commercial landing page with interactive rule/architecture demos |
| `src/components/MemoryGraphCanvas.tsx`, `graphLayout.ts` | Custom SVG graph canvas, cycle-safe hierarchical & force layouts, minimap, edge label collision avoidance |
| `src/components/EvaluationSuiteView.tsx` | Standard Regression & My Data UI dashboards |
| `src/components/IntegrationsView.tsx` | MCP controls, Bearer token generator/revoker, activity log, IDE config snippets |
| `src/components/ManualEntryView.tsx`, `UndoOverrideModal.tsx` | Validated human override form & safe undo modal |
| `src/memoryFormatters.ts`, `UiPrimitives.tsx`, `DecisionSummaryCard.tsx` | Display formatters, status badges, decision breakdown cards |
| `memorymesh/cli_bridge.py` | JSON stdin/stdout bridge for Express |
| `memorymesh/app.py` | Optional 7-page Streamlit dashboard |
| `memorymesh/data/scenarios.py`, `seed_scenarios.py` | 13 regression scenarios and 8 seed scenarios |
| `memorymesh/memorymesh/*.py` | 18 Python modules composing the core memory, MCP, and evaluation engine |
| `memorymesh/tests/test_*.py` | 13 test files totaling 91 `pytest` functions |
| `docs/` | Technical documentation package & existing `MCP_INTEGRATION.md` |

---

## Chapter 8 — Database Design, Schema v4 & Temporal Data Model

Database initialization and idempotent forward migrations live in `memorymesh/memorymesh/db.py` (`SCHEMA_VERSION = 4`, `PRAGMA foreign_keys = ON`).

### 8.1 Schema Tables

1. **`schema_migrations(version PK, applied_at)`**: Tracks versions `1` -> `4`.
2. **`entities(id PK, canonical_name UNIQUE, type, created_at, merged_into FK->entities.id)`**:
   - Entity types: `server`, `app`, `service`, `database`, `cache`, `person`, `org`, `device`, `other`.
   - Merged entities remain in the table with `merged_into` pointing to the surviving canonical entity (never deleted).
3. **`entity_aliases(id PK, entity_id FK CASCADE, alias_normalized UNIQUE)`**: Maps normalized lowercased/singularized names to `entity_id`.
4. **`entity_alias_suggestions(id PK, entity_id FK, suggested_entity_id FK, score, status, created_at, resolved_at)`** *(Schema v4)*: Stores borderline similarity pairs (`0.80 <= score <= 0.95`) with status `pending`, `dismissed`, or `merged`.
5. **`memories(...)`**:
   - Core keys: `id`, `entity_id FK`, `attribute`, `value`, `value_normalized`, `scope` (`global`, `prod`, `staging`, `dev`, etc.).
   - Bitemporal keys: `valid_from`, `valid_to` (`NULL` while active), `recorded_at`.
   - Governance keys: `status` (`current | historical | rejected | plan | conflict`), `confidence` (`[0, 1]`), `system_confidence` *(v2)*, `asserted_by` *(v2)*, `source`, `source_trust`, `extractor` (`llm | rules | structured | manual`), `supersedes_id FK->memories.id`, `raw_text`.
6. **`memory_sources(id PK, memory_id FK CASCADE, source, source_trust, timestamp, raw_text)`**: Appended on every insert and whenever `R3` merges corroborating provenance.
7. **`dependencies(id PK, from_entity_id FK, to_entity_id FK, relation, valid_from, valid_to, source, compatibility_note)`**: Stores active (`valid_to IS NULL`) and closed dependency edges.
8. **`decision_log(id PK, timestamp, input_text, action, rule_id, reason, memory_id FK, affected_memory_ids, extractor, warnings_json, metadata_json)`**: Complete audit trail (`metadata_json` added in v2).
9. **`conflicts(id PK, entity_id FK, attribute, scope, memory_id_a FK, memory_id_b FK, status, resolution, resolved_at)`**: Pairs conflicting `memory_id_a` and `memory_id_b` with status `open` or `resolved`.
10. **`ai_evaluation_runs(...)`** *(Legacy v3 table)*: Retained in `SCHEMA_SQL` and migration v3 for backward compatibility; currently unused by `evaluation.py` or React UI after the AI Performance module removal.

### 8.2 Verified Database Invariants (`verify_database_integrity`)
Checks 10 named checks (`checks` list) plus active self-loop/dangling-merged-entity checks:
- Single active `current` memory per single-valued `(entity_id, attribute, scope)`.
- Valid `supersedes_id` links (no broken FKs or self-references).
- Every `memories` row referenced in `decision_log`.
- `manual_override` invariants: `asserted_by` non-empty, `confidence == 1.0`, valid `system_confidence`, mandatory `override_reason` in `decision_log.metadata_json`.
- Every `supersedes_id` target of a `current` row is `status='historical'` with `valid_to` set; undone `MANUAL_UNDO` rows remain `historical` with `valid_to`.
- `build_graph(conn).number_of_edges() == len(get_all_dependencies(conn))` and zero active self-loops or dangling `merged_into` memory pointers.

---

## Chapter 9 — Ingestion Adapters & Extraction Pipeline

Implemented in `memorymesh/memorymesh/adapters.py`, `extractor.py`, `config.py`, and `pipeline.py`.

### 9.1 Canonical Attribute Registry (`ATTRIBUTE_REGISTRY` in `config.py`)

| Cardinality | Attributes & Notable Synonyms |
| --- | --- |
| **`single`** | `python_version` (`python`, `py`), `node_version` (`node`, `nodejs`), `postgres_version` (`postgres`, `postgresql`, `pg`), `os` (`operating system`, `distro`), `location` (`city`, `lives in`, `based in`), `job` (`role`, `title`, `occupation`), `status` (`state`, `health`, `lifecycle`), `owner` (`maintainer`, `lead`, `team`) |
| **`multi`** | `preference` (`prefers`, `likes`, `favorite`), `installed_package` (`package`, `pkg`, `library`, `module`), `open_port` (`port`, `listening_port`, `tcp_port`), `depends_on` (`depends on`, `requires`, `upstream`) |

Unknown attributes normalize cleanly to `snake_case` with single-valued cardinality (`is_multi_valued()` returns `False`).

### 9.2 Input Adapters (`adapters.py`)
All adapters enforce `MAX_INPUT_BYTES = 262,144` (`256 KB`) and block `source == "manual_override"`:
1. **Natural Text (`from_text`)**: Calls `extract_facts()`. When `use_llm=True` and `is_gemini_active()` (`GEMINI_API_KEY` valid and `google-genai` installed), invokes `extract_with_gemini()` with Pydantic schema `_LLMExtractedFactList` and **1 automatic retry** on invalid JSON. Falls back transparently to `extract_rules()` (`extractor="rules"`).
2. **Deployment / Application Logs (`parse_log_lines` / `from_log_line`)**: Supports both standard logs (`YYYY-MM-DD HH:MM:SS LEVEL message` or bracketed ISO `[2026-12-04T11:00:00Z]`) and legacy KV deployment lines (`deploy billing-server python=3.12 scope=prod`).
   - Validates date/time strictly (`_parse_log_header`); rejects lines > `LOG_MAX_LINE_LENGTH` (`4096`).
   - Filters `DEBUG` unless `LOG_INCLUDE_DEBUG=true`.
   - Prevents storing failed deployments: `ERROR`/`CRITICAL` lines or messages matching `_LOG_FAIL_WORDS` (`failed`, `rolled back`, `timeout`, `crashed`, etc.) emit `no_fact` (`"No fact: failure event"`).
   - Adjusts `WARN` confidence by subtracting `LOG_WARN_CONFIDENCE_DELTA` (default `0.10`, clamped to `[0.0, 0.5]`).
   - Detects stated old value mismatches (`extract_migration_old_value()`) and emits warnings (e.g., `"Log states old value 3.10, but memory had ..."`).
   - Multi-line logs execute in a single atomic transaction via `_ingest_log_batch()` and attach a batch summary (`log_summary`, `log_summary_counts`) on `decisions[0].metadata`.
3. **JSON Configurations (`from_json_config`)**: Supports single entity objects (`server`, `service`, `app`, `entity`, etc.), arrays of objects, entity-keyed dictionaries (`{"Server A": {"python": "3.10"}}`), nested `scope`/`environment` overrides, and `{language/tech, version}` pairs. Rejects missing entity identifiers and syntax errors as `INPUT_ERROR`.
4. **CSV Rows (`from_csv`)**: Supports EAV (`entity,attribute,value,scope`) and tabular multi-column schemas (`server,environment,language,version`), skipping blank cells while enforcing unique non-empty headers and valid data rows.

### 9.3 Deterministic Regex Extractor (`extract_rules` in `extractor.py`)
Supports hedged detection (`might`, `may`, `plan to`, `considering`, `probably`, etc. -> `confidence=0.35`, `hedged=True`), relative date calculation (`yesterday`, `last week`, `last month`, `N days ago`), dependencies (`A depends on B (requires Python >= 3.11)`), upgrades (`upgraded from Python 3.10 to 3.12`), inline KV (`Server A python=3.8`), status (`Service X is deprecated`), and personal location/job/preference assertions.

---

## Chapter 10 — Entity Resolution, Alias Suggestions & Canonical Merging

Implemented in `memorymesh/memorymesh/entities.py`.

1. **Normalization (`normalize_entity_name`)**: Lowercases, converts `-` and `_` to spaces, collapses whitespace, strips leading articles (`the`, `a`, `an`), and applies conservative plural-to-singular stemming (`_singularize_word`, protecting `_NON_PLURAL_WORDS` such as `postgres`, `redis`, `nodejs`, `kubernetes`, `status`, `alias`, `analytics`). Example: `"Billing-Services"` -> `"billing service"`.
2. **Strict Lookup & No Fuzzy Auto-Merge (`find_entity_id`, `resolve_entity_with_details`)**:
   - First matches `entity_aliases.alias_normalized` (following `entities.merged_into` chains safely via `_follow_merged_entity`).
   - Next checks active `entities.canonical_name` normalized values.
   - If unmatched, computes `difflib.SequenceMatcher(None, norm, cand_norm).ratio()` against all active entities/aliases, **creates a distinct new entity** (never auto-merges fuzzy matches—fixing the historical *"Report Service" vs "Export Service"* false-merge bug!), and if `0.80 <= best_score <= 0.95` (`ENTITY_SUGGESTION_MIN_SCORE`..`MAX_SCORE`), inserts a `'pending'` row in `entity_alias_suggestions`.
3. **Contextual Bare Environment Binding (`_resolve_contextual_entity` in `pipeline.py`)**: If a fact names a bare environment (`staging`, `prod`, `production`, `dev`) with `scope != 'global'` and no explicit entity exists for that name, binds to the most recent `global` active entity sharing `fact.attribute` (e.g., `"Staging uses Python 3.10"` binds to `Server A` with `scope="staging"`).
4. **Non-Destructive Merge (`merge_aliases`) & Dismiss (`dismiss_entity_alias_suggestion`)**: Reassigns `memories`, `dependencies`, `conflicts`, `entity_aliases`, and suggestions to the target entity, closes any resultant self-loop or duplicate dependencies (`_close_redundant_dependencies_after_merge`), sets `merged_into = target_id`, and logs `ALIAS_MERGE` (or `ALIAS_KEEP_SEPARATE`).

---

## Chapter 11 — Deterministic Contradiction Engine (`MANUAL` & `R0`–`R11`)

Evaluated top-to-bottom in `memorymesh/memorymesh/contradiction_engine.py`:

```mermaid
flowchart TD
    In["Incoming Fact"] --> Sec{"Automated fact claiming\nmanual_override / manual?"}
    Sec -->|Yes| SR["SECURITY_REJECT -> REJECT"]
    Sec -->|No| Man{"Validated human\nmanual_override?"}
    Man -->|Yes| MVal{"Valid entity, attr, val,\nasserted_by & reason?"}
    MVal -->|No| MInv["MANUAL_INVALID -> REJECT"]
    MVal -->|Yes| Force{"force_replace &\nsame-scope active?"}
    Force -->|Yes & equal-ts <=60s & trust>=0.85| MConflict["MANUAL (R8) -> FLAG_CONFLICT"]
    Force -->|Yes & safe| MForce["MANUAL (FORCE_REPLACE) -> REPLACE"]
    Force -->|No| R2
    Man -->|No| R0{"R0: missing fields\nor entity=='Unknown'?"}
    R0 -->|Yes| R0Out["R0 -> REJECT"]
    R0 -->|No| R2{"R2: hedged==True?"}
    R2 -->|Yes| R2Out["R2 -> PLAN"]
    R2 -->|No| R1{"R1: No active memory?"}
    R1 -->|Yes| R1Out["R1 -> ADD"]
    R1 -->|No| R3{"R3: Same scope &\nsame normalized value?"}
    R3 -->|Yes| R3Out["R3 -> REJECT + merge_provenance"]
    R3 -->|No| R4{"R4: target_ts - new_ts > 60s?"}
    R4 -->|Yes & backfill slot| R4Back["R4 -> ADD (historical)"]
    R4 -->|Yes & stale| R4Rej["R4 -> REJECT"]
    R4 -->|No| R5{"R5: multi-valued attr?"}
    R5 -->|Yes| R5Out["R5 -> COEXIST"]
    R5 -->|No| R7["R7 -> MODIFY if scope/value refinement"]
    R7 -->|Else| R6["R6 -> COEXIST if different scope"]
    R6 -->|Else| R8["R8 -> FLAG_CONFLICT if |dt|<=60s & |dtrust|<0.15"]
    R8 -->|Else| R9["R9 -> REPLACE if newer & trust >= old-0.15"]
    R9 -->|Else| R10["R10 -> REJECT if newer & trust < old-0.15"]
    R10 -->|Else| R11["R11 -> REJECT fallback"]
```

### Key Thresholds (`config.py`)
- `CONFLICT_TIMESTAMP_TOLERANCE_SECONDS = 60`
- `CONFLICT_TRUST_DIFF_THRESHOLD = 0.15`
- `LOWER_TRUST_REJECT_THRESHOLD = 0.15`
- `PROVENANCE_CONFIDENCE_BOOST = 0.05`
- `PLAN_MAX_CONFIDENCE = 0.40`
- `ENTITY_FUZZY_THRESHOLD = 0.86` (API compatibility), `ENTITY_SUGGESTION_MIN_SCORE = 0.80`, `ENTITY_SUGGESTION_MAX_SCORE = 0.95`

---

## Chapter 12 — Provenance, Source Trust & Audit Trail

Implemented in `memorymesh/memorymesh/provenance.py` and `config.py`.

### 12.1 Source Trust Hierarchy (`SOURCE_TRUST`)

| Source Identifier | Trust Score | Automated Ingestion? | External MCP `add_memory`? |
| --- | --- | --- | --- |
| `manual_override` | `1.0` | **Blocked** (`SECURITY_REJECT`) | **Blocked** (`PermissionError`) |
| `config_file` | `1.0` | Allowed | **Blocked** (`PermissionError`) |
| `deploy_log` | `0.9` | Allowed | **Blocked** (`PermissionError`) |
| `architecture_doc` | `0.8` | Allowed | **Blocked** (`PermissionError`) |
| `engineer_note` | `0.6` | Allowed | Allowed |
| `meeting_notes` | `0.5` | Allowed | Allowed |
| `chat_message` | `0.3` | Allowed | Allowed |
| *(unrecognized fallback)* | `0.4` (`DEFAULT_SOURCE_TRUST`) | Allowed via `get_source_trust` | Rejected (`ValueError`) |

### 12.2 Provenance Merging (`merge_provenance`) & `decision_log`
- On duplicate `R3` rejection, `merge_provenance()` checks if `(memory_id, source, timestamp, raw_text)` already exists in `memory_sources`. If new, it inserts a provenance row and boosts the active memory's `confidence` by `+0.05` when `source_trust > existing_trust`, or `+0.025` otherwise (clamped at `1.0`).
- Every evaluation writes a `decision_log` row containing `input_text`, `action`, `rule_id`, `reason`, `memory_id`, `affected_memory_ids`, `extractor`, `warnings_json`, and `metadata_json`.

---

## Chapter 13 — Conflict Queue & Human Manual Override / Safe Undo

### 13.1 Conflict Resolution (`conflicts.py`)
When `R8` triggers `FLAG_CONFLICT`, both the existing active memory and the incoming memory are set to `status = 'conflict'` and linked in `conflicts(status='open')`. `resolve_conflict(conn, conflict_id, choice, scope_a, scope_b)` resolves the pair:
- **`choice = "A"` or `"B"`**: Marks loser `historical` (`valid_to = resolved_at`), promotes winner `current` (`valid_to = NULL`), logs `HUMAN_RESOLVE` (`REPLACE`).
- **`choice = "both_valid_different_scopes"`**: Assigns distinct normalized scopes `scope_a`/`scope_b` (auto-suffixing `_1`/`_2` if equal), restores both to `current`, logs `HUMAN_RESOLVE` (`COEXIST`).

### 13.2 Manual Override & Reversible Undo (`pipeline.py`, `ManualEntryView.tsx`)
- `manual_override(...)` requires non-empty `entity`, `attribute`, `value`, `asserted_by`, and `reason`. Stores `confidence = 1.0`, `source = 'manual_override'`, `source_trust = 1.0`, and preserves `system_confidence` alongside `rule_id = 'MANUAL'`.
- `undo_manual_override(...)` validates that the target is a `current` manual override with no child `supersedes_id` row and no conflicting active row for the same single-valued `(entity, attribute, scope)`. On success, it closes the manual memory (`status = 'historical'`, `valid_to = undo_ts`), restores `supersedes_id` to `status = 'current'` (`valid_to = NULL`), and logs `MANUAL_UNDO`. Failed invariants log `UNDO_BLOCKED` and raise `ValueError` (`HTTP 409`).

---

## Chapter 14 — Memory Dependency Graph, Cycle Detection & Layout Visualization

### 14.1 Backend Graph Engine (`memorymesh/memorymesh/graph.py`)
- **`build_graph(conn)`**: Creates a directed graph (`nx.DiGraph`) containing **all** active entities (`merged_into IS NULL`)—ensuring isolated entities (such as services with zero dependencies) appear as nodes—and all active `dependencies` edges (`from_entity_id -> to_entity_id` where `valid_to IS NULL` and `from_entity_id != to_entity_id`).
- **`detect_cycle_info(graph)`**: Runs Tarjan's Strongly Connected Components (SCC) algorithm to identify multi-node cycles (e.g., `Report Service <-> Export Service`) and self-loops (`nodes_in_cycles`, `edges_in_cycles`).
- **`impact_of_change(conn, entity)`**: BFS over reverse edges (predecessors) using a `visited` set seeded with the target node so cyclic graphs return all transitive dependents safely without infinite loops or self-inclusion.
- **`check_compatibility_warnings(...)`**: On `REPLACE` or `FLAG_CONFLICT`, warns of all downstream `dependents` and parses edge `compatibility_note` constraints matching `requires <tech> (<=|>=|==|<|>) <ver>` (tuple-padded numeric version comparison).

### 14.2 Interactive Frontend Visualization (`MemoryGraphCanvas.tsx` & `graphLayout.ts`)
- **Edge Convention**: Directed arrow `u -> v` means **`u` depends on `v`** (impact flows in reverse from `v` to `u`).
- **Layout Modes**:
  1. **Hierarchical (`graphLayout.ts`)**: Cycle-safe topological condensation / Sugiyama-style layer assignment with barycenter crossing minimization (`rankdir` horizontal/layered tiers) that breaks cycles cleanly without infinite loops.
  2. **Force-Directed**: Iterative repulsion/attraction spring layout for organic clusters.
- **Readability & UX Features**: Cubic Bezier curved edges with bidirectional arc separation (so 2-node cycles render as two non-overlapping curved arrows), greedy bounding-box label collision avoidance, interactive zoom/pan/fit-to-view, fullscreen mode, overview minimap, entity type badges (`server`, `service`, `database`, `cache`, `app`, etc.), red cycle indicators, and a node/edge inspector panel with upstream/downstream dependency badges and impact lists.

---

## Chapter 15 — Retrieval Engine & Natural-Language Question Answering

Implemented in `memorymesh/memorymesh/temporal.py` and `retrieval.py`.

### 15.1 Temporal Queries (`temporal.py`)
- `get_current(conn, entity, attribute, scope, include_plans)`: Queries `status IN ('current', 'conflict'[, 'plan'])` trying `[scope, "global"]`.
- `get_as_of(conn, entity, attribute, date, scope, include_plans)`: Parses full dates, `YYYY-MM` (end-of-month), `Month YYYY`, or bare month names (like `"March"`, anchored to the latest recorded memory year) and matches `valid_from <= target_dt < valid_to` (or `valid_to IS NULL`).
- `get_history(...)` and `timeline(...)`: Chronological (`valid_from ASC, id ASC`) view enriched with decision reasons from `decision_log`.

### 15.2 Question Answering (`retrieval.answer()`)
1. Parses question via `_parse_question_with_gemini()` (only if `use_llm=True` and Gemini active) or deterministic `_parse_question_rules()`:
   - **Longest-first entity/alias scan** (`_detect_entity_in_question`), with `>= 0.88` `SequenceMatcher` sliding-window fallback for entities `>= 5` chars.
   - **Intent classification**: `impact` (`break`, `impact`, `affect`, `downstream`, *"what depends on X"*), `current` with `attribute="depends_on"` (*"what does X depend on"*), `history` (`history`, `timeline`, `over time`), `as_of` (`in/on/as of/during/at <date>`), or default `current`.
2. **Entityless Reverse Lookup (`_reverse_lookup_by_attribute_or_value`)**: When no subject entity is named (e.g., *"Which servers use Python 3.12?"*), scans active memories by attribute/value tokens across requested scope + `global`.
3. **Output Synthesis**: Formats provenance counts, `source_trust`, `confidence`, `previous_value`, and explicit conflict alerts (`status="conflict"`, `"conflict: needs review"`) whenever active claims disagree.

---

## Chapter 16 — Model Context Protocol (MCP) Cross-Platform Integration

Implemented in `memorymesh/memorymesh/mcp_service.py` and `mcp_server.py` (see also `/docs/MCP_INTEGRATION.md`).

- **Protocol Support**: Official `mcp.server.fastmcp.FastMCP` (`mcp>=1.2.0`) when installed, plus built-in JSON-RPC 2.0 handler (`MemoryMeshMCPHandler`, protocol versions `2025-03-26`, `2024-11-05`) running on pure Python stdlib.
- **Transports**:
  - `stdio`: Local subprocess for Claude Desktop, Cursor, VS Code (`PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport stdio`).
  - `http` / Express `/mcp`: Streamable HTTP (`POST /mcp` JSON-RPC / batch, `DELETE` session close) guarded by `remote_enabled=true` and `Authorization: Bearer <token>`.
- **Security Controls**:
  - **Read-Only Default**: `allow_writes=false` (`is_write_authorized()`) blocks `add_memory` (`-32001`) unless enabled in Integrations UI or `MEMORYMESH_MCP_ALLOW_WRITE=true`.
  - **Source Restriction**: `add_memory` permits only `engineer_note`, `meeting_notes`, `chat_message`; `manual_override`, `config_file`, `deploy_log`, and `architecture_doc` are rejected with `PermissionError`.
  - **Token Storage**: `generate_mcp_auth_token()` generates `mm_mcp_<urlsafe>` and stores only `token_salt` + `hashlib.scrypt(..., n=16384, r=8, p=1)` inside `mcp_runtime.json`; plaintext token is returned once with `Cache-Control: no-store`.
  - **Activity Redaction**: `record_mcp_activity()` keeps the latest `100` events and masks any `Bearer ...` substrings (`Bearer [REDACTED]`).
- **Surface Area**: `7` Tools (`search_memory`, `get_entity`, `get_entity_timeline`, `get_memory_relationships`, `explain_memory_decision`, `check_memory_conflicts`, `add_memory`), `5` Resources (`memorymesh://overview`, `entities`, `memory/statistics`, `memory/recent`, `system/status`), and `4` Prompts (`memory_lookup`, `change_impact_analysis`, `entity_history_review`, `conflict_diagnosis`).

---

## Chapter 17 — Frontend Architecture & User Interface Guide

- **Entry & Routing (`src/main.tsx`, `src/RootRouter.tsx`)**: `/` renders `LandingPage.tsx` (marketing hero, interactive rule/architecture demos); `/app` (and `/app/*`) renders `App.tsx`.
- **10 Workspace Views (`App.tsx`)**:
  1. `Overview` — KPI metrics, status/action breakdown charts, recent decisions feed.
  2. `Ingest` — Multi-format forms (`Text`, `Deployment Log`, `JSON`, `CSV`), source selector, LLM toggle, `DecisionSummaryCard`.
  3. `Manual Entry` (`ManualEntryView.tsx` + `UndoOverrideModal.tsx`) — Human assertion form, `force_replace`, audit history, safe undo.
  4. `Entity Timeline` — Scoped chronological attribute history, `supersedes_id` chain, entity type reclassification.
  5. `Ask Memory` — Conversational temporal/impact Q&A with provenance cards & conflict banners.
  6. `Memory Graph` (`MemoryGraphCanvas.tsx` + `graphLayout.ts`) — Interactive SVG graph with Hierarchical/Force modes, Minimap, cycle filter, node inspector.
  7. `Conflicts` — Side-by-side resolution (`Keep A`, `Keep B`, `Scope Split`) + duplicate entity alias suggestions (`Merge` / `Keep Separate`).
  8. `Decision Log` — Filterable ledger of all engine, manual, undo, and error decisions.
  9. `Evaluation` (`EvaluationSuiteView.tsx`) — Two tabs: **My Data Evaluation** and **Standard Regression** (including 4-format Input Pipeline breakdown) + `Verify Integrity`. *(Note: The former "AI Performance & Reliability" benchmarking tab was intentionally removed.)*
  10. `Integrations` (`IntegrationsView.tsx`) — MCP status, read/write policy toggle, remote `/mcp` toggle, one-time Bearer token manager, copyable client configs, sanitized activity log.
- **UI Screenshot Status**: Live browser screenshots are replaced with structured `[SCREENSHOT PLACEHOLDER]` callouts in `USER_GUIDE.md` because neither `playwright` nor `chromium` is installed in the build container.
- **Alternative UI (`memorymesh/app.py`)**: 7-page Streamlit dashboard (`Overview`, `Ingest Memory`, `Entity Timeline`, `Ask Memory`, `Memory Graph`, `Conflicts`, `Decision Log & Evaluation`). Omits Manual Entry/Undo, Integrations (MCP), and the React-specific My Data / Input Format sub-views.

---

## Chapter 18 — Evaluation Suite, Local Verification & Testing Inventory

### 18.1 Evaluation Suite (`evaluation.py`)
Supports exactly two modes via `/api/evaluate?mode=...`:
1. **`regression` (Standard Regression)**:
   - Replays all `13` scenarios (`16` steps) from `data/scenarios.py` inside a fresh `:memory:` SQLite DB.
   - Runs `2` isolated manual override + undo checks (`manual_override_regression`, `manual_override_undo_regression`).
   - Runs `evaluate_input_formats(use_llm=False)` (`20` cases: `5` Natural Text, `5` Deployment Log, `5` JSON Config, `5` CSV Rows).
2. **`my_data` (My Data Evaluation)**:
   - Strictly **read-only** replay/verification of live DB decisions (`filter_kind` options: `recent`, `all`, `latest`, `conflicts`, `replacements`, `rejections`, `coexisting`, `manual_overrides`, `undo_operations`, plus `date_from`/`date_to` and `evaluate_all`).
   - Caches results keyed by SHA-256 `compute_data_fingerprint(conn)` in RAM (`_EVAL_CACHE`) and `/tmp/memorymesh_eval_cache.json` (`_DISK_CACHE_PATH`, bounded to 32 entries), invalidated automatically on mutating `cli_bridge.py` actions.

### 18.2 Verified Live Build & Deterministic Run Results (Observed In-Container)

| Check / Benchmark | Result | Details |
| --- | --- | --- |
| `npm run lint` (`tsc --noEmit`) | **PASS** | Exit code `0`, zero TypeScript errors |
| `npm run build` (`vite build`) | **PASS** | Built in `856 ms` (`dist/index.html`, CSS `69.25 kB`, JS `804.68 kB`) |
| `run_evaluation(use_llm=False)` | **PASS (100.0%)** | `13 / 13` scenarios, `2 / 2` manual override checks; `conflict_detection_accuracy` `9/9`, `resolution_decision_accuracy` `16/16`, `historical_preservation` `4/4`, `retrieval_accuracy` `7/7`, `provenance_availability` `12/12`, `confidence_calibration` `6/6` |
| `evaluate_input_formats(use_llm=False)` | **PASS (100.0%)** | `20 / 20` cases: Text `5/5` (`0.68 ms` avg), Log `5/5` (`0.95 ms` avg), JSON `5/5` (`0.34 ms` avg), CSV `5/5` (`0.39 ms` avg) |
| `pytest` test suite (`memorymesh/tests/`) | **NOT RUN** | `pytest` binary/package not installed in container; **91 test functions** verified by static inspection across **13 files** (`test_ask_memory.py` 5, `test_deployment_logs.py` 12, `test_entity_resolution_and_cycles.py` 6, `test_evaluation_modes.py` 15, `test_input_formats.py` 7, `test_manual_override.py` 10, `test_mcp_integration.py` 7, `test_phase1_db.py` 3, `test_phase2_extraction_entities.py` 4, `test_phase3_rules.py` 13, `test_phase4_temporal_graph_conflicts.py` 3, `test_phase5_scenarios.py` 3, `test_phase6_gemini_fallback.py` 3) |

---

## Chapter 19 — Security, Privacy & Discrepancy Analysis

### 19.1 Security Controls Implemented
- **Secret Isolation**: `GEMINI_API_KEY` is loaded via `dotenv` solely on the Node/Python backend (`os.getenv`), never embedded in `src/` client bundles.
- **Anti-Impersonation Guard**: Automated ingestion (`pipeline.py`, `adapters.py`, `extractor.py`) and contradiction evaluation (`contradiction_engine.py`) block `source="manual_override"` (`SECURITY_REJECT`).
- **MCP Hardening**: Default read-only mode; restricted external write sources; salted `scrypt` bearer token hashing + `hmac.compare_digest`; `Cache-Control: no-store` on token generation & `/mcp` responses; bearer redaction in `activity_log`.
- **SQL Injection Safety**: Core runtime queries use parameterized `?` SQLite bindings (`_table_columns` and dynamic `ORDER BY`/status filters interpolate strictly allowlisted table/column identifiers).

### 19.2 Documented Code-vs-Doc Discrepancies & Gaps
1. **Hardcoded `DB_PATH` in `cli_bridge.py` line 55**: Uses `str(ROOT_DIR / "memorymesh.db")` rather than `DEFAULT_DB_PATH`, ignoring `MEMORYMESH_DB_PATH` for Express web requests (while `config.py`, `app.py`, and `mcp_server.py` honor `MEMORYMESH_DB_PATH`).
2. **No Web `/api/*` Authentication**: Local workspace REST endpoints assume trusted single-operator localhost/host access; only `/mcp` HTTP enforces Bearer authentication.
3. **`package.json` `"start": "node server.ts"`**: Requires Node.js `>= 22.18` (native TS stripping). Older Node 20.x environments must invoke `npx tsx server.ts`.
4. **Scenario Count Stale Comments**: `memorymesh/data/scenarios.py` line 1 and `memorymesh/README.md` say *"1–12"* / *"12 scripted scenarios"*, whereas `SCENARIOS` actually contains **13 scenarios**.
5. **Dormant `ai_evaluation_runs` Table**: Retained in `db.py` Schema v3/v4 even though the AI benchmarking UI was removed.
6. **Commented-Out Embeddings (`requirements.txt`)**: `# sentence-transformers` is inactive; there is no vector database or dense embedding retrieval.

---

## Chapter 20 — Setup, Installation & Deployment Operations

1. **Install Dependencies**:
   ```bash
   npm install
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r memorymesh/requirements.txt
   ```
2. **Configure `.env`**: Copy `.env.example` to `.env` (keep `GEMINI_API_KEY` optional; leave blank for deterministic rule extraction).
3. **Run Web App (Dev)**: `npm run dev` -> `http://localhost:3000`.
4. **Build & Run Production**: `npm run build && npm start` (Node `>= 22.18`).
5. **Run Streamlit Dashboard**: `cd memorymesh && streamlit run app.py`.
6. **Run Standalone MCP**: `PYTHONPATH=memorymesh python3 memorymesh/memorymesh/mcp_server.py --transport stdio` (or `--transport http --host 127.0.0.1 --port 8765`).

---

## Chapter 21 — Future Roadmap, Limitations & Recommendations

1. **Unify `cli_bridge.py` with `DEFAULT_DB_PATH`**: Replace hardcoded `ROOT_DIR / "memorymesh.db"` with `from memorymesh.config import DEFAULT_DB_PATH` so `.env` DB overrides apply consistently across Express, Streamlit, and MCP.
2. **Add Optional Web Workspace Authentication**: Protect mutating `/api/*` routes if deploying MemoryMesh on shared/team networks.
3. **Long-Lived Worker or Unix Socket Option**: Replace subprocess-per-request `execFile('python3', ...)` with a pooled local Python worker if high-concurrency throughput is required.
4. **Optional Semantic Synonym Layer**: Enable local embeddings (`sentence-transformers`) strictly for read-only retrieval hints while keeping entity merging and `R0`–`R11` deterministic.
5. **Clean Up Legacy Comments & Schema**: Update `scenarios.py` docstring (`1–13`) and evaluate archiving `ai_evaluation_runs` in a future Schema v5 migration.

---

## Appendix A — Glossary of Terms

- **Bitemporal Storage**: Tracking both *valid time* (`valid_from`..`valid_to`) and *transaction/recorded time* (`recorded_at`).
- **Canonical Entity**: Primary active row in `entities` (`merged_into IS NULL`) to which normalized aliases and merged duplicates resolve.
- **Cardinality (`single` / `multi`)**: Property of an attribute determining whether newer facts replace (`R9`) or coexist (`R5`).
- **Contradiction Engine**: Deterministic rule stack (`SECURITY_REJECT`, `MANUAL`, `R0`–`R11`) inside `contradiction_engine.py`.
- **MCP (Model Context Protocol)**: Standard JSON-RPC 2.0 protocol allowing external AI assistants/IDEs to read and optionally propose memories to MemoryMesh.
- **Provenance Merging (`R3`)**: Appending corroborating source rows into `memory_sources` and boosting confidence when an identical value is re-observed.
- **Scope**: Environment qualifier (`global`, `prod`, `staging`, `dev`) enabling environment-specific overrides with `global` fallback on reads.
- **System Confidence**: Preserved pre-override confidence stored alongside `confidence = 1.0` when a human executes `manual_override()`.

---

## Appendix B — Environment Variable Reference

| Variable | Default | Used By | Purpose |
| --- | --- | --- | --- |
| `GEMINI_API_KEY` | *(empty)* | `extractor.py`, `retrieval.py` | Enables `google-genai` server-side extraction & NL question parsing |
| `GEMINI_MODEL` | `gemini-4-hydrogen` | `config.py`, `extractor.py`, `retrieval.py` | Gemini model ID |
| `MEMORYMESH_DB_PATH` | `memorymesh.db` | `config.py`, `mcp_server.py`, `app.py` | SQLite path *(ignored by `cli_bridge.py`)* |
| `LOG_INCLUDE_DEBUG` | `false` | `adapters.py` | Whether `DEBUG` application log lines are ingested |
| `LOG_WARN_CONFIDENCE_DELTA` | `0.10` | `adapters.py` | Confidence penalty applied to `WARN` log facts (`[0.0, 0.5]`) |
| `LOG_MAX_LINE_LENGTH` | `4096` | `adapters.py` | Max log line character length before `INPUT_ERROR` |
| `MEMORYMESH_MCP_ALLOW_WRITE` | `false` | `mcp_service.py` | Env override enabling/disabling MCP `add_memory` |
| `MEMORYMESH_MCP_REMOTE_ENABLED` | `false` | `mcp_service.py` | Env override enabling Streamable HTTP `/mcp` |
| `MEMORYMESH_MCP_TOKEN` | *(empty)* | `mcp_service.py` | Static bearer token override for HTTP `/mcp` |
| `MEMORYMESH_MCP_CONFIG_PATH` | `mcp_runtime.json` | `mcp_service.py` | Custom runtime state JSON file path |

---

## Appendix C — Documentation Coverage & Discrepancy Audit Table

| File / Subsystem | Covered In | Verification Status |
| --- | --- | --- |
| `server.ts`, `package.json`, `vite.config.ts`, `metadata.json` | Ch. 4, 6, 7, 19, 20; `API_DOCUMENTATION.md` | Verified by full read + `tsc --noEmit` + `vite build` |
| `memorymesh/cli_bridge.py` | Ch. 4, 5, 7, 19; `API_DOCUMENTATION.md` | Verified by full read (noted hardcoded `DB_PATH` line 55) |
| `config.py`, `models.py`, `_compat.py`, `db.py` | Ch. 6, 8, 9, 11, 12; `DEVELOPER_GUIDE.md` | Verified by full read + live stdlib execution |
| `adapters.py`, `extractor.py`, `entities.py` | Ch. 9, 10; `DEVELOPER_GUIDE.md` | Verified by full read + `evaluate_input_formats` `20/20` run |
| `contradiction_engine.py`, `provenance.py`, `conflicts.py`, `pipeline.py` | Ch. 11, 12, 13; `ARCHITECTURE.md` | Verified by full read + `run_evaluation` `13/13` + manual checks `2/2` |
| `graph.py`, `temporal.py`, `retrieval.py` | Ch. 14, 15; `ARCHITECTURE.md`, `USER_GUIDE.md` | Verified by full read + regression retrieval checks `7/7` |
| `mcp_service.py`, `mcp_server.py` | Ch. 16, 19; `API_DOCUMENTATION.md`, `MCP_INTEGRATION.md` | Verified by full read |
| `evaluation.py`, `data/scenarios.py`, `data/seed_scenarios.py` | Ch. 18, 19 | Verified by full read + live execution (`100%` pass) |
| `src/RootRouter.tsx`, `App.tsx`, `LandingPage.tsx`, `src/components/*`, `memorymesh/app.py` | Ch. 7, 14, 17; `USER_GUIDE.md` | Verified by full read + TypeScript/Vite build (live browser screenshots unavailable without Playwright/Chromium) |
| `memorymesh/tests/test_*.py` | Ch. 18; `DEVELOPER_GUIDE.md` | 91 test functions across 13 files inventoried; `pytest` execution **not run** (package absent in container) |
