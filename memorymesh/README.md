# MemoryMesh (SNH-AI-03)

MemoryMesh is a conflict-aware long-term AI memory system. Instead of blindly appending facts (`Store -> Retrieve -> Generate`), MemoryMesh evaluates every incoming fact against active, historical, scoped, and conflicting memories using deterministic Python rules (`ADD`, `REPLACE`, `MODIFY`, `COEXIST`, `REJECT`, `FLAG_CONFLICT`, `PLAN`). Historical facts are never deleted—they are closed with `valid_to` and `status = "historical"`, while every decision is recorded in `decision_log` with the rule ID, human-readable reason, and affected memory IDs.

## Architecture Diagram

```text
+-------------------------------------------------------------------------+
|                           Input Adapters                                |
|   from_text (natural text) | from_json_config | from_csv | from_log_line|
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|                        Fact Extractor (extractor.py)                    |
|   Gemini API (google-genai JSON schema) ---> silent fallback ---> rules |
+------------------------------------+------------------------------------+
                                     |  list[Fact] (extractor_used)
                                     v
+-------------------------------------------------------------------------+
|                  Entity & Attribute Normalization                       |
|   config.ATTRIBUTE_REGISTRY  |  entities.py (aliases + difflib fuzzy)   |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|              Deterministic Contradiction Engine (R0 - R11)              |
|   contradiction_engine.decide(fact, candidates)  [NO LLM IN DECISIONS]  |
+----+-----------------------+-----------------------+--------------------+
     |                       |                       |
     v                       v                       v
+---------+           +--------------+        +--------------------+
| SQLite  |           | Provenance & |        | NetworkX Graph     |
| Bitemp. |           | Conflict Q   |        | impact_of_change   |
| db.py   |           | conflicts.py |        | compat warnings    |
+----+----+           +--------------+        +--------------------+
     |
     v
+-------------------------------------------------------------------------+
|               Temporal & Context-Aware Retrieval                        |
|   get_current (scope -> global) | get_as_of | get_history | answer()    |
+-------------------------------------------------------------------------+
```

## Pipeline Flow

```text
raw_input -> extract (Gemini or rules) -> normalize_attribute -> resolve_entity
-> fetch candidates -> decide (R0-R11) -> single SQLite transaction
(close_old / insert / provenance merge / dependency edge / conflict case)
-> impact_of_change warnings -> write decision_log -> return list[Decision]
```

## Module-to-Deliverable Mapping

| Required Output | Module(s) | Responsibility |
| --- | --- | --- |
| 1. Memory Graph | `memorymesh/graph.py`, `memorymesh/entities.py` | NetworkX `DiGraph` over canonical entities and active `depends_on` edges, transitive `impact_of_change`, and version compatibility checks. |
| 2. Contradiction Engine | `memorymesh/contradiction_engine.py`, `memorymesh/config.py` | Deterministic 12-rule (`R0`–`R11`) evaluator returning `ADD`, `REPLACE`, `MODIFY`, `COEXIST`, `REJECT`, `FLAG_CONFLICT`, or `PLAN`. |
| 3. Temporal Reasoning | `memorymesh/temporal.py`, `memorymesh/db.py` | Bitemporal storage (`valid_from`, `valid_to`, `recorded_at`), `get_current`, `get_as_of`, `get_history`, and `timeline`. |
| 4. Provenance Tracker | `memorymesh/provenance.py`, `memorymesh/db.py` | Separates `confidence` from `source_trust`, merges duplicate provenance into `memory_sources`, and writes `decision_log`. |
| 5. Context-Aware Retrieval | `memorymesh/retrieval.py` | Scoped retrieval (`prod`/`staging` falling back to `global`) and natural-language `answer()` with conflict alerts. |
| 6. Conflict Demo | `data/scenarios.py`, `memorymesh/evaluation.py`, `memorymesh/conflicts.py`, `app.py` | 12 scripted scenarios, automated evaluation pass-rate scorer, human conflict resolution, and 7-page Streamlit UI. |

## Decision Rules (Evaluated Top-to-Bottom)

| Rule | Condition | Action | Notes |
| --- | --- | --- | --- |
| `R0` | Missing entity, attribute, value, or `entity == "Unknown"` | `REJECT` | Reason `"no extractable fact"`; never pollutes entity table. |
| `R2` | `fact.hedged == True` | `PLAN` | Stored with low confidence (`<= 0.4`); never closes active truth. |
| `R1` | No existing active memory for `(entity, attribute)` | `ADD` | Creates new `current` memory. |
| `R3` | Same normalized value in same scope | `REJECT` | Merges corroborating provenance into `memory_sources` and boosts confidence. |
| `R4` | Timestamp older than existing `valid_from` | `REJECT` / `ADD` | Rejects as stale, or backfills as `historical` if trusted and strictly between two records. |
| `R5` | Attribute cardinality is `multi` | `COEXIST` | Allows multiple concurrent values (e.g., `open_port`, `preference`). |
| `R7` | Same value with narrower scope or added detail | `MODIFY` | Closes previous record and records `supersedes_id`. |
| `R6` | Scope differs from all existing memories | `COEXIST` | Keeps e.g. `staging` alongside `global`/`prod`. |
| `R8` | Near-equal timestamp and trust diff `< 0.15` with differing values | `FLAG_CONFLICT` | Marks both records `conflict` and opens a `conflicts` row. |
| `R9` | Newer timestamp and `new_trust >= existing_trust - 0.15` | `REPLACE` | Closes old memory (`valid_to`, `historical`), attaches impact warnings. |
| `R10` | Newer timestamp with trust lower by `> 0.15` | `REJECT` | Reason `"lower trust than existing"`, stored as `rejected` for audit. |
| `R11` | Fallback | `REJECT` | Explicit reason quoting values, timestamps, and trust scores. |

## Setup & Running

```bash
cd memorymesh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional: set GEMINI_API_KEY for LLM extraction
```

Run the full test suite (runs offline without calling Gemini):

```bash
pytest -v tests
```

Launch the Streamlit dashboard:

```bash
streamlit run app.py
```

## Demo Script

1. Open the sidebar and click **Load demo scenarios**, then step through Scenarios **1–12** using **Next** (or run the **Evaluation** page).
2. Observe `Server A`: `Python 3.10` (`ADD`) -> `3.12` (`REPLACE`) -> `3.9` (`REJECT` stale) -> `Staging 3.10` (`COEXIST`) -> `might 3.13` (`PLAN`) -> paraphrased `3.12` (`REJECT` + provenance merge) -> `App B depends on Server A` (`ADD` edge) -> `3.13` (`REPLACE` + `App B` warning).
3. Inspect **Conflicts** for Scenario 9 (`Server C` Node 18 vs Node 20) and resolve it to `B` or split across scopes.
4. Open **Ask Memory** and run:
   - `"What does Server A run now?"` -> `3.13`
   - `"What did Server A run in March?"` -> `3.10`
   - `"What breaks if Server A changes?"` -> `App B`
5. Verify Scenario 11 (`"I live in Pune"` -> `"I moved to Hyderabad"`) and Scenario 12 (`"I use a ps5"` rejected without creating `"Unknown"`).

## Known Limitations & Future Work

- **Semantic Entity & Attribute Matching**: `entities.py` includes a hook for embedding-based similarity (`sentence-transformers`, commented out in `requirements.txt`) beyond `difflib`.
- **Additional Input Adapters**: Document/PDF, email thread, and voice/audio transcript adapters can emit `list[Fact]` into the same deterministic pipeline.
- **Automated Conflict Escalation**: Time-boxed SLA alerts for unresolved conflicts.
