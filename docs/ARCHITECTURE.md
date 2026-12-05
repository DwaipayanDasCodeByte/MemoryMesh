# MemoryMesh Architecture Reference

This document details the system architecture, component topology, runtime bridges, and data/decision flows verified in the MemoryMesh codebase.

---

## 1. Architectural Principles

1. **Deterministic Judgment, Probabilistic Parsing**: Optional LLM usage (`google-genai`) is strictly limited to *fact extraction* (`extractor.py`) and *question intent parsing* (`retrieval.py`). Contradiction detection, temporal ordering, confidence/trust evaluation, and database persistence are 100% deterministic Python (`contradiction_engine.py`, `pipeline.py`).
2. **Non-Destructive Bitemporal History**: Superseded or reversed facts are never `DELETE`d. They are closed with `valid_to` and `status = 'historical'` while preserving `recorded_at`, `supersedes_id` chains, `memory_sources` provenance, and `decision_log` records.
3. **Strict Identity & Boundary Isolation**: Automated inputs cannot assert `source = 'manual_override'`; external MCP clients default to read-only and may only submit `engineer_note`, `meeting_notes`, or `chat_message`; entity resolution never silently merges distinct fuzzy names.
4. **Zero-Lock-In Compatibility (`_compat.py`)**: Core engine modules import `dotenv`, `dateutil.parser`, `pydantic`, and `networkx` via `memorymesh/_compat.py`, seamlessly falling back to pure-Python implementations if third-party wheels are absent.

---

## 2. Diagram 1 — High-Level System Architecture

```mermaid
flowchart TB
    subgraph Clients["Client Surfaces"]
        Browser["React 19 SPA\n/ Landing & /app Workspace\n(src/App.tsx)"]
        Streamlit["Optional Streamlit UI\n7 Pages\n(memorymesh/app.py)"]
        MCPClient["External AI Clients\nClaude Desktop / Cursor / IDE\n(STDIO or Bearer HTTP)"]
    end

    subgraph NodeLayer["Node.js / Express Host (server.ts :3000)"]
        Vite["Vite Middleware (dev)\nor dist/ Static SPA (prod)"]
        RestAPI["Express REST API\n/api/* routes"]
        MCPRoute["Streamable HTTP Proxy\nALL /mcp"]
    end

    subgraph BridgeLayer["Process & Protocol Bridges"]
        CLIBridge["CLI JSON Bridge\nmemorymesh/cli_bridge.py\n(stdin/stdout subprocess)"]
        MCPServer["MCP Server\nmemorymesh/mcp_server.py\n(FastMCP or JSON-RPC 2.0)"]
    end

    subgraph CoreEngine["MemoryMesh Core Python Engine (memorymesh/memorymesh/)"]
        Adapters["adapters.py\nText / Log / JSON / CSV"]
        Extractor["extractor.py\nGemini + Regex Rules"]
        Entities["entities.py\nCanonicalize + Alias Suggestions"]
        Engine["contradiction_engine.py\nMANUAL & R0-R11 Rules"]
        Pipeline["pipeline.py\ningest / manual_override / undo"]
        Temporal["temporal.py\nget_current / get_as_of / get_history"]
        Retrieval["retrieval.py\nquery_memory / answer"]
        Graph["graph.py\nNetworkX DiGraph / Tarjan SCC"]
        MCPService["mcp_service.py\nAuth / Write Gate / 7 Tools"]
        Eval["evaluation.py\nRegression + My Data Audit"]
    end

    subgraph Storage["Persistence & External Services"]
        SQLite[("SQLite DB (Schema v4)\nentities, memories, dependencies,\ndecision_log, conflicts, sources")]
        MCPRuntime[("mcp_runtime.json\nscrypt token hash + settings")]
        GeminiAPI["Google Gemini API\n(google-genai SDK)"]
    end

    Browser --> Vite
    Browser --> RestAPI
    MCPClient -->|STDIO| MCPServer
    MCPClient -->|HTTPS + Bearer| MCPRoute
    RestAPI -->|spawn python3| CLIBridge
    MCPRoute -->|spawn python3| CLIBridge
    CLIBridge --> MCPServer
    CLIBridge --> CoreEngine
    Streamlit --> CoreEngine
    MCPServer --> MCPService
    MCPService --> Pipeline
    MCPService --> Retrieval
    MCPService --> Graph
    MCPService --> MCPRuntime
    Adapters --> Extractor
    Extractor -.->|if GEMINI_API_KEY & use_llm| GeminiAPI
    Retrieval -.->|optional NL parse| GeminiAPI
    Pipeline --> Adapters
    Pipeline --> Entities
    Pipeline --> Engine
    Pipeline --> Graph
    Pipeline --> SQLite
    Temporal --> SQLite
    Retrieval --> Temporal
    Eval --> SQLite
```

---

## 3. Diagram 2 — Component & Module Architecture

```mermaid
flowchart LR
    subgraph Frontend["src/ Frontend Components"]
        Router["RootRouter.tsx\n/ & /app/*"] --> Landing["LandingPage.tsx\nlanding.css"]
        Router --> Workspace["App.tsx (10 Views)"]
        Workspace --> MemFmt["memoryFormatters.ts\nRule Badges & Text"]
        Workspace --> Manual["ManualEntryView.tsx\n+ UndoOverrideModal.tsx"]
        Workspace --> GraphCanvas["MemoryGraphCanvas.tsx\n+ graphLayout.ts (SVG)"]
        Workspace --> EvalUI["EvaluationSuiteView.tsx\nMy Data + Regression"]
        Workspace --> MCPUI["IntegrationsView.tsx\nTokens & Presets"]
        Workspace --> Card["DecisionSummaryCard.tsx\n+ UiPrimitives.tsx"]
    end

    subgraph EngineModules["memorymesh/memorymesh/ Python Package"]
        Config["config.py\nTRUST, ATTRIBUTE_REGISTRY,\nThresholds"]
        Models["models.py\nFact, MemoryRecord,\nDecision, ConflictCase"]
        Compat["_compat.py\nStdlib Fallbacks"]
        DB["db.py\nSchema v4 + 10 Invariants"]
        Prov["provenance.py\nmerge_provenance + log_decision"]
        Conf["conflicts.py\nlist_conflicts + resolve_conflict"]
        PipelineMod["pipeline.py\ningest / override / undo"]
        Contradict["contradiction_engine.py\nMANUAL & R0-R11"]
        EntitiesMod["entities.py\nnormalize + alias merge"]
        GraphMod["graph.py\nDiGraph + impact_of_change"]
    end

    Config --> Contradict
    Config --> DB
    Compat --> Models
    Compat --> Contradict
    Compat --> GraphMod
    Models --> PipelineMod
    DB --> PipelineMod
    EntitiesMod --> PipelineMod
    Contradict --> PipelineMod
    Prov --> PipelineMod
    Conf --> PipelineMod
    GraphMod --> PipelineMod
```

---

## 4. Diagram 3 — Data-Flow & Bitemporal Schema Diagram

```mermaid
flowchart LR
    Raw["Raw Input\n(Text / Log / JSON / CSV / Override)"] --> Adapt["adapters.py\nProduce list[Fact]"]
    Adapt --> NormAttr["config.normalize_attribute()\nMap synonyms -> canonical key"]
    NormAttr --> ResEnt["entities.resolve_entity_with_details()\nExact/Normalized Match OR New Row\n+ difflib [0.80, 0.95] Suggestions"]
    ResEnt --> Fetch["db.get_candidate_memories()\n& get_historical_memories()"]
    Fetch --> Decide["contradiction_engine.decide()\nEvaluate SECURITY -> MANUAL -> R0-R11"]

    Decide --> WriteTx["Single SQLite Transaction (_apply_decision_in_tx)"]
    WriteTx --> MemTbl[("memories\nvalid_from, valid_to,\nrecorded_at, status,\nsupersedes_id")]
    WriteTx --> SrcTbl[("memory_sources\nCorroborating sources\n& trust history")]
    WriteTx --> DepTbl[("dependencies\nfrom_entity_id -> to_entity_id\ncompatibility_note")]
    WriteTx --> ConfTbl[("conflicts\nmemory_id_a vs memory_id_b\nstatus = open/resolved")]
    WriteTx --> LogTbl[("decision_log\nrule_id, action, reason,\naffected_memory_ids, metadata_json")]
```

---

## 5. Diagram 4 — End-to-End Memory Ingestion Workflow

```mermaid
sequenceDiagram
    actor User
    participant UI as App.tsx / MCP Client
    participant API as server.ts -> cli_bridge.py
    participant Adp as adapters.py / extractor.py
    participant Ent as entities.py
    participant CE as contradiction_engine.py
    participant DB as SQLite (db.py)

    User->>UI: Submit payload + source + input_type + timestamp
    UI->>API: POST /api/ingest (or MCP add_memory)
    API->>Adp: Dispatch (text / log / json / csv)
    Note over Adp: Enforce 256 KB limit & block manual_override source
    alt Text or fallback Log message with GEMINI_API_KEY & use_llm=true
        Adp->>Adp: extract_with_gemini() -> validate Pydantic schema (1 retry)
    else Rules / Offline / Structured
        Adp->>Adp: extract_rules() / from_json_config() / from_csv() / _try_parse_kv_log_message()
    end
    Adp-->>API: list[Fact]
    API->>DB: BEGIN Transaction
    loop Each Fact
        API->>Ent: _resolve_contextual_entity() / resolve_entity_with_details()
        Ent->>DB: Lookup entity_aliases; compute difflib ratio if new
        API->>DB: Fetch candidate & historical memories
        API->>CE: decide(fact, candidates, trust, historical)
        CE-->>API: Decision (action, rule_id, reason, close_old)
        API->>DB: Apply insert/close_memory/merge_provenance/add_dependency/create_conflict
        API->>DB: Write decision_log entry
    end
    API->>DB: COMMIT
    API-->>UI: decisions[] + refreshed _export_state()
```

---

## 6. Diagram 5 — Natural-Language Query & Retrieval Workflow

```mermaid
flowchart TD
    Q["User Question\n(e.g., 'What did Server A run in March?')"] --> Entry["retrieval.answer(conn, question, scope, include_plans, use_llm)"]
    Entry --> ParseCheck{"use_llm=True &\nGemini active?"}
    ParseCheck -->|Yes| GemParse["_parse_question_with_gemini()\nJSON {intent, entity, attribute, scope, date, include_plans}"]
    ParseCheck -->|No or error| RuleParse["_parse_question_rules()\nLongest entity/alias match + regex attribute/scope/date/intent"]
    GemParse --> NormEnt
    RuleParse --> NormEnt["Resolve canonical entity via find_entity_id()"]

    NormEnt --> HasEntity{"Entity\nidentified?"}
    HasEntity -->|No| Reverse["_reverse_lookup_by_attribute_or_value()\nScan active rows by attribute/value"]
    Reverse --> ReturnRes

    HasEntity -->|Yes| IntentSwitch{"Detected\nIntent?"}
    IntentSwitch -->|impact| GraphImp["graph.impact_of_change()\nBFS over predecessor edges (cycle-safe)"]
    IntentSwitch -->|history| Hist["temporal.get_history() / timeline()\nAscending valid_from order"]
    IntentSwitch -->|as_of + date| AsOf["temporal.get_as_of()\nvalid_from <= target < valid_to\n(target scope -> global fallback)"]
    IntentSwitch -->|current| Curr["temporal.get_current()\nstatus IN (current, conflict[, plan])\n(target scope -> global fallback)"]

    GraphImp --> ReturnRes
    Hist --> CheckConf
    AsOf --> CheckConf
    Curr --> CheckConf{"Any row\nstatus == 'conflict'?"}
    CheckConf -->|Yes| ReturnConf["Return status='conflict' + alert narrative"]
    CheckConf -->|No| ReturnRes["Format provenance, source_trust,\nprevious_value & narrative"]
```

---

## 7. Diagram 6 — Deterministic Conflict-Resolution Workflow (`MANUAL` & `R0`–`R11`)

```mermaid
flowchart TD
    FactIn["Incoming Fact"] --> SecCheck{"!is_manual_override &\n(source=='manual_override' or extractor=='manual')?"}
    SecCheck -->|Yes| SecRej["SECURITY_REJECT -> REJECT"]
    SecCheck -->|No| ManCheck{"is_manual_override &\nextractor=='manual' &\nsource=='manual_override'?"}

    ManCheck -->|Yes| ManValid{"Required fields &\nasserted_by &\nreason valid?"}
    ManValid -->|No| ManInv["MANUAL_INVALID -> REJECT"]
    ManValid -->|Yes| ForceCheck{"force_replace=True &\nsame-scope active exists?"}
    ForceCheck -->|Yes| EqGuard{"ts diff <= 60s &\nexisting_trust >= 0.85?"}
    EqGuard -->|Yes| ManFlag["MANUAL (R8 safeguard) -> FLAG_CONFLICT"]
    EqGuard -->|No| ManForce["MANUAL (FORCE_REPLACE) -> REPLACE"]
    ForceCheck -->|No| CoreR1

    ManCheck -->|No| R0Check{"R0: missing entity/attr/value\nor entity == 'Unknown'?"}
    R0Check -->|Yes| R0Rej["R0 -> REJECT"]
    R0Check -->|No| CoreR1

    CoreR1{"R2: fact.hedged?"} -->|Yes| R2Plan["R2 -> PLAN (conf <= 0.40)"]
    CoreR1 -->|No| R1Check{"R1: No active candidates\nfor (entity, attr)?"}
    R1Check -->|Yes| R1Add["R1 -> ADD"]
    R1Check -->|No| R3Check{"R3: Same scope &\nsame normalized value?"}
    R3Check -->|Yes| R3Dup["R3 -> REJECT + merge_provenance()"]
    R3Check -->|No| R4Check{"R4: same_scope &\nnew_ts older by > 60s?"}
    R4Check -->|Yes| Backfill{"Strictly between 2 historical\nrecords with trust >= prev - 0.15?"}
    Backfill -->|Yes| R4Back["R4 -> ADD (historical backfill)"]
    Backfill -->|No| R4Stale["R4 -> REJECT (stale)"]
    R4Check -->|No| R5Check{"R5: is_multi_valued(attr)?"}
    R5Check -->|Yes| R5Co["R5 -> COEXIST"]
    R5Check -->|No| R7Cross{"R7: Narrower scope matches\nglobal value OR extends same-scope value?"}
    R7Cross -->|Yes| R7Mod["R7 -> MODIFY (close_old=True)"]
    R7Cross -->|No| R6Check{"R6: Different scope\nfrom all active records?"}
    R6Check -->|Yes| R6Co["R6 -> COEXIST"]
    R6Check -->|No| R8Check{"R8: |ts diff| <= 60s &\n|trust diff| < 0.15 &\nvalues differ?"}
    R8Check -->|Yes| R8Flag["R8 -> FLAG_CONFLICT"]
    R8Check -->|No| R9Check{"R9: new_ts > target_ts &\nnew_trust >= target_trust - 0.15?"}
    R9Check -->|Yes| R9Rep["R9 -> REPLACE (close_old=True)"]
    R9Check -->|No| R10Check{"R10: new_ts > target_ts &\ntarget_trust - new_trust > 0.15?"}
    R10Check -->|Yes| R10Rej["R10 -> REJECT (lower trust)"]
    R10Check -->|No| R11Rej["R11 -> REJECT (fallback)"]
```

---

## 8. Diagram 7 — Deployment & Process Architecture

```mermaid
flowchart TB
    subgraph SingleHost["Single-Host Deployment (Port 3000)"]
        direction TB
        ENV[".env Configuration\nGEMINI_API_KEY, GEMINI_MODEL,\nMEMORYMESH_MCP_*"]
        NodeProc["Node.js Process (server.ts)\nDev: tsx server.ts (Vite middleware)\nProd: node server.ts (serves dist/)"]
        PySub["On-Demand Python Subprocesses\ncli_bridge.py via execFile('python3')\n10 MB maxBuffer"]
        LocalDB[("memorymesh/memorymesh.db\nSQLite + mcp_runtime.json")]
    end

    subgraph ExternalRuntimes["Optional Co-Located Runtimes"]
        ST["Streamlit Server (:8501)\nstreamlit run memorymesh/app.py"]
        MCPStdio["External IDE / Claude Desktop\nSpawns mcp_server.py --transport stdio"]
        RemoteMCP["Remote MCP Client\nPOST http://<host>:3000/mcp\nHeader: Authorization: Bearer mm_mcp_..."]
    end

    ENV --> NodeProc
    ENV --> ST
    NodeProc --> PySub
    PySub --> LocalDB
    ST --> LocalDB
    MCPStdio -->|direct SQLite access| LocalDB
    RemoteMCP --> NodeProc
```

---

## 9. Key Architectural Discrepancies & Constraints

1. **Process-per-Request Bridge (`server.ts` -> `cli_bridge.py`)**: Every `/api/*` and `/mcp` call spawns a fresh Python process (`execFile('python3', [BRIDGE_PATH])`). This isolates crashes and avoids long-lived Python GIL/state drift, at the cost of subprocess startup latency per HTTP request.
2. **Hardcoded Bridge Database Path (`cli_bridge.py` line 55)**: `cli_bridge.py` sets `DB_PATH = str(ROOT_DIR / "memorymesh.db")`, ignoring `MEMORYMESH_DB_PATH`, whereas `config.py`, `mcp_server.py`, and `app.py` respect `MEMORYMESH_DB_PATH`.
3. **Production Runtime Requirement (`package.json`)**: `"start": "node server.ts"` relies on Node.js native TypeScript type-stripping (`>= v22.18`; verified working on `v22.23.5` in-container). Running on Node 20 requires `npx tsx server.ts`.
4. **No Multi-Tenant Web Auth**: Web endpoints `/api/*` are open to the host origin for single-operator usage; Bearer authentication applies specifically to remote Streamable HTTP `/mcp` when enabled.
