# MemoryMesh Developer & Maintainer Guide

This guide covers repository internals, compatibility layers, database migrations, rule evaluation, extension patterns, and troubleshooting for engineers maintaining MemoryMesh.

---

## 1. Repository & Module Map

```text
.
├── server.ts                              # Express host (:3000), Vite dev/prod middleware, /api/* & /mcp -> cli_bridge.py
├── package.json                           # Scripts: dev (tsx server.ts), start (node server.ts), build, lint
├── vite.config.ts / tsconfig.json         # Vite + Tailwind v4 + React 19 TypeScript config
├── src/
│   ├── RootRouter.tsx                     # Routes '/' -> LandingPage, '/app*' -> App
│   ├── App.tsx                            # Main 10-view operator workspace (3,094 lines)
│   ├── memoryFormatters.ts                # Rule badges, human formatting, narrative helpers
│   └── components/
│       ├── LandingPage.tsx / landing.css  # Commercial landing page
│       ├── MemoryGraphCanvas.tsx          # Interactive SVG graph canvas (1,708 lines)
│       ├── graphLayout.ts                 # Hierarchical + Force layout + Bezier edge/label avoidance (1,010 lines)
│       ├── EvaluationSuiteView.tsx        # Standard Regression & My Data UI (968 lines)
│       ├── IntegrationsView.tsx           # MCP config generator, security toggles & activity log (829 lines)
│       ├── ManualEntryView.tsx            # Manual Override form & invariant badges (450 lines)
│       ├── UndoOverrideModal.tsx          # Safe MANUAL_UNDO confirmation modal (185 lines)
│       └── DecisionSummaryCard.tsx / UiPrimitives.tsx
└── memorymesh/
    ├── cli_bridge.py                      # JSON stdin/stdout bridge for server.ts (604 lines)
    ├── app.py                             # Optional 7-page Streamlit UI (573 lines)
    ├── requirements.txt                   # Python dependencies
    ├── data/
    │   ├── scenarios.py                   # 13 scripted evaluation scenarios
    │   └── seed_scenarios.py              # 8 seed demo scenarios
    ├── memorymesh/
    │   ├── _compat.py                     # Stdlib fallbacks for dotenv, dateutil, pydantic, networkx
    │   ├── config.py                      # Constants, SOURCE_TRUST, ATTRIBUTE_REGISTRY, thresholds
    │   ├── models.py                      # Fact, MemoryRecord, Decision, ConflictCase
    │   ├── db.py                          # SQLite Schema v4, migrations, CRUD, verify_database_integrity()
    │   ├── adapters.py                    # from_text, from_log_line / parse_log_lines, from_json_config, from_csv
    │   ├── extractor.py                   # extract_with_gemini + deterministic extract_rules
    │   ├── entities.py                    # normalize_entity_name, resolve_entity_with_details, merge_aliases
    │   ├── contradiction_engine.py        # Deterministic decide() (SECURITY_REJECT, MANUAL, R0-R11)
    │   ├── provenance.py                  # get_source_trust, merge_provenance, log_decision
    │   ├── conflicts.py                   # list_conflicts, create_conflict_case, resolve_conflict
    │   ├── graph.py                       # build_graph, detect_cycle_info (Tarjan), impact_of_change, compat check
    │   ├── temporal.py                    # get_current, get_as_of, get_history, timeline
    │   ├── retrieval.py                   # query_memory, answer(), reverse lookup, optional Gemini parser
    │   ├── pipeline.py                    # ingest(), manual_override(), undo_manual_override()
    │   ├── evaluation.py                  # evaluate_suite(), My Data fingerprint cache, 20 input-format cases
    │   ├── mcp_service.py                 # MCP tool/resource logic, scrypt token auth, activity log
    │   └── mcp_server.py                  # FastMCP + built-in JSON-RPC 2.0 STDIO/HTTP server
    └── tests/                             # 13 test files (91 pytest functions)
```

---

## 2. Database Schema (Version 4) & Migrations

Managed idempotently by `migrate(conn)` in `memorymesh/memorymesh/db.py` (`SCHEMA_VERSION = 4`):

| Table | Key Columns | Purpose |
| --- | --- | --- |
| `schema_migrations` | `version` (PK), `applied_at` | Tracks schema versions `1 -> 2 -> 3 -> 4` |
| `entities` | `id`, `canonical_name` (UNIQUE), `type`, `created_at`, `merged_into` (v4 FK) | Canonical entities (`merged_into IS NULL` = active) |
| `entity_aliases` | `id`, `entity_id` (FK), `alias_normalized` (UNIQUE) | Deterministic normalized names mapped to `entity_id` |
| `entity_alias_suggestions` | `id`, `entity_id`, `suggested_entity_id`, `score`, `status`, `created_at`, `resolved_at` | Borderline duplicate queue (`pending`, `dismissed`, `merged`) added in v4 |
| `memories` | `id`, `entity_id`, `attribute`, `value`, `value_normalized`, `scope`, `valid_from`, `valid_to`, `recorded_at`, `status`, `confidence`, `system_confidence` (v2), `asserted_by` (v2), `source`, `source_trust`, `extractor`, `supersedes_id`, `raw_text` | Bitemporal fact store |
| `memory_sources` | `id`, `memory_id` (FK), `source`, `source_trust`, `timestamp`, `raw_text` | Multi-source corroboration log (populated on insert & `R3` merge) |
| `dependencies` | `id`, `from_entity_id`, `to_entity_id`, `relation`, `valid_from`, `valid_to`, `source`, `compatibility_note` | Active & historical dependency edges |
| `decision_log` | `id`, `timestamp`, `input_text`, `action`, `rule_id`, `reason`, `memory_id`, `affected_memory_ids`, `extractor`, `warnings_json`, `metadata_json` (v2) | Immutable audit trail for every engine, manual, undo, alias, and error event |
| `conflicts` | `id`, `entity_id`, `attribute`, `scope`, `memory_id_a`, `memory_id_b`, `status`, `resolution`, `resolved_at` | Competing memory pairs awaiting/recorded with human decision |
| `ai_evaluation_runs` | `id`, `run_uid`, `model_id`, `metrics_json`, `report_json`, ... | **Legacy v3 table retained for backward schema compatibility** (unused since AI Performance UI removal) |

### Integrity Invariants (`verify_database_integrity`)
Checks 10+ invariants across the live database:
1. At most one `status='current'` memory per single-valued `(entity_id, attribute, scope)`.
2. Valid `supersedes_id` references (no missing targets or self-cycles).
3. Every `memories` row appears as `memory_id` or inside `affected_memory_ids` of at least one `decision_log` entry.
4. `manual_override` records always have non-empty `asserted_by`, `confidence == 1.0`, valid `system_confidence` (`[0, 1]` if set), and mandatory `override_reason` in `decision_log.metadata_json`.
5. Superseded predecessors of `current` records are `historical` with non-null `valid_to`.
6. Undone `MANUAL_UNDO` records remain `historical` with `valid_to`.
7. `build_graph(conn).number_of_edges() == len(get_all_dependencies(conn))`.
8. Zero active self-loops (`from_entity_id == to_entity_id`) and zero memories pointing to merged entities (`entities.merged_into IS NOT NULL`).

---

## 3. `_compat.py` Stdlib Portability Layer

`memorymesh/memorymesh/_compat.py` allows the core engine and `evaluation.py` to execute even on bare Python 3.10+ environments without pip packages:
- `python-dotenv` -> parses `.env` files with `os.environ.setdefault(...)`.
- `python-dateutil` -> parses ISO-8601 + common date strings (`%Y-%m-%d`, `%B %d, %Y`, month names).
- `pydantic` -> lightweight `BaseModel` + `Field(ge, le, default_factory)` supporting `model_dump()`, `model_copy(update=...)`, and nested `model_validate()`.
- `networkx` -> `_FallbackDiGraph` supporting `add_node`, `add_edge`, `has_edge`, `number_of_nodes/edges`, and `nx.ancestors()`. *(Note: `detect_cycle_info()` in `graph.py` implements its own Tarjan SCC algorithm directly over `graph.nodes()`/`edges()`, so cycle detection works identically under both real NetworkX and `_FallbackDiGraph`.)*

---

## 4. Extending MemoryMesh Safely

### Adding a Canonical Attribute
1. Add the entry to `ATTRIBUTE_REGISTRY` in `memorymesh/memorymesh/config.py`:
   ```python
   "java_version": {
       "cardinality": "single",  # or "multi" for R5 coexistence
       "synonyms": ["java", "jdk", "java version", "java_version"],
   }
   ```
2. Optionally add display labels in `retrieval.py` (`_ATTRIBUTE_LABELS`) and `src/memoryFormatters.ts`.
3. Add extraction regex support in `extractor.py` if needed (note `_UPGRADE_FROM_TO_PATTERN` and `_TECH_VERSION_PATTERN` list `Java` explicitly, and `_LOG_STATE_OR_UPGRADE_PATTERN` already normalizes generic `<tech> <version>` -> `<tech>_version`).

### Adding an Input Adapter
1. Implement `from_<format>(raw_input, source=..., timestamp=...) -> list[Fact]` in `adapters.py`.
2. Call `_check_payload_size()` and `_assert_not_manual_source(source)`.
3. Normalize every attribute via `normalize_attribute()`, set `extractor="structured"` (or `"rules"`), and `is_manual_override=False`.
4. Register the new `input_type` branch inside `pipeline.ingest()` (`pipeline.py`) and add UI tabs/tests (`evaluation.py`, `tests/test_input_formats.py`).

---

## 5. Testing & Build Verification

```bash
# TypeScript type-check & production Vite bundle
npm run lint
npm run build

# Full Python unit & integration suite (91 tests across 13 files)
pytest -v memorymesh/tests

# Direct stdlib evaluation check (works even without pytest installed)
PYTHONPATH=memorymesh python3 -c "from memorymesh.evaluation import run_evaluation; print(run_evaluation(use_llm=False)['metrics'])"
```

---

## 6. Known Limitations & Developer Gotchas

1. **`cli_bridge.py` Database Override**: `cli_bridge.py` line 55 uses hardcoded `ROOT_DIR / "memorymesh.db"`, ignoring `MEMORYMESH_DB_PATH`! If you run multiple environments via `.env`, update `cli_bridge.py` to read `DEFAULT_DB_PATH` from `memorymesh.config` or configure the SQLite path consistently.
2. **No Vector Embeddings / Semantic ANN Search**: `sentence-transformers` is commented out in `memorymesh/requirements.txt`. Entity similarity uses `difflib.SequenceMatcher` (`ENTITY_SUGGESTION_MIN_SCORE=0.80`, `ENTITY_SUGGESTION_MAX_SCORE=0.95`), and entityless retrieval uses token `LIKE` queries + regex.
3. **Node.js `start` Script**: `"start": "node server.ts"` in `package.json` requires Node.js `>= 22.18` (native TypeScript type-stripping). On Node 20, run `npx tsx server.ts` or compile `server.ts`.
4. **Dormant `ai_evaluation_runs` Table**: Retained in `db.py` schema v3/v4 even though the AI Benchmarking module and UI were removed. Do not break migrations `1 -> 4` when modifying `db.py`.
5. **`scenarios.py` Header Docstring vs Contents**: The docstring in `memorymesh/data/scenarios.py` and `memorymesh/README.md` still mentions `1–12` scenarios, whereas `SCENARIOS` actually defines **13** scenarios (Scenario 13 tests `R7` `MODIFY` refinement).
