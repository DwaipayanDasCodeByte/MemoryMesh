"""Evaluation runner supporting Standard Regression and read-only My Data Evaluation."""

import copy
import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from data.scenarios import SCENARIOS
from memorymesh.adapters import from_csv, from_json_config, from_log_line, from_text
from memorymesh.config import MANUAL_OVERRIDE_SOURCE, is_multi_valued, normalize_attribute
from memorymesh.db import get_connection, init_db, now_iso
from memorymesh.extractor import is_gemini_active
from memorymesh.graph import impact_of_change
from memorymesh.models import Fact
from memorymesh.pipeline import ingest, manual_override, undo_manual_override
from memorymesh.retrieval import answer
from memorymesh.temporal import get_as_of, get_current, get_history

_CACHE_LOCK = threading.Lock()
_EVAL_CACHE: dict[str, dict[str, Any]] = {}
_DISK_CACHE_PATH = Path(tempfile.gettempdir()) / "memorymesh_eval_cache.json"

_LOG_LINE_PREFIX = re.compile(
    r"^\[?\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\]?\s+\S+.*$"
)

VALID_FILTERS = {
    "recent",
    "all",
    "latest",
    "conflicts",
    "replacements",
    "rejections",
    "coexisting",
    "manual_overrides",
    "undo_operations",
}

FILTER_LABELS = {
    "recent": "All recent activity",
    "all": "All eligible records",
    "latest": "Latest ingestion",
    "conflicts": "Conflict decisions",
    "replacements": "Replacements",
    "rejections": "Rejections",
    "coexisting": "Coexisting memories",
    "manual_overrides": "Manual overrides",
    "undo_operations": "Undo operations",
}


def invalidate_evaluation_cache() -> None:
    """Clear in-memory and temporary disk evaluation caches."""
    with _CACHE_LOCK:
        _EVAL_CACHE.clear()
        try:
            if _DISK_CACHE_PATH.exists():
                _DISK_CACHE_PATH.unlink()
        except OSError:
            pass


def _get_db_identity(conn: sqlite3.Connection) -> tuple[str, bool]:
    """Return (db_identity, is_file_backed) via read-only PRAGMA database_list."""
    try:
        rows = conn.execute("PRAGMA database_list").fetchall()
        for r in rows:
            if r["name"] == "main":
                file_path = str(r["file"] or "").strip()
                if file_path:
                    return (os.path.abspath(file_path), True)
    except sqlite3.Error:
        pass
    return (f"mem:{id(conn)}", False)


def compute_data_fingerprint(conn: sqlite3.Connection) -> str:
    """Compute a deterministic SHA-256 fingerprint of live DB contents using read-only SELECTs."""
    hasher = hashlib.sha256()
    queries = [
        ("entities", "SELECT id, canonical_name, type FROM entities ORDER BY id"),
        ("aliases", "SELECT id, entity_id, alias_normalized FROM entity_aliases ORDER BY id"),
        (
            "memories",
            "SELECT id, entity_id, attribute, value, scope, valid_from, valid_to, status, confidence, system_confidence, asserted_by, source, supersedes_id FROM memories ORDER BY id",
        ),
        ("sources", "SELECT id, memory_id, source, timestamp FROM memory_sources ORDER BY id"),
        ("deps", "SELECT id, from_entity_id, to_entity_id, relation, valid_to FROM dependencies ORDER BY id"),
        ("decisions", "SELECT id, timestamp, action, rule_id, memory_id, extractor FROM decision_log ORDER BY id"),
        ("conflicts", "SELECT id, status, resolution, resolved_at FROM conflicts ORDER BY id"),
    ]
    for label, sql in queries:
        try:
            rows = conn.execute(sql).fetchall()
            payload = [[r[idx] for idx in range(len(r))] for r in rows]
        except sqlite3.Error:
            payload = []
        hasher.update(label.encode("utf-8"))
        hasher.update(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return hasher.hexdigest()


def _read_disk_cache(cache_key: str, fingerprint: str) -> Optional[dict[str, Any]]:
    try:
        if not _DISK_CACHE_PATH.exists():
            return None
        data = json.loads(_DISK_CACHE_PATH.read_text(encoding="utf-8"))
        entry = data.get(cache_key)
        if entry and entry.get("fingerprint") == fingerprint and isinstance(entry.get("report"), dict):
            return copy.deepcopy(entry["report"])
    except (OSError, ValueError, TypeError):
        return None
    return None


def _write_disk_cache(cache_key: str, fingerprint: str, report: dict[str, Any]) -> None:
    try:
        data: dict[str, Any] = {}
        if _DISK_CACHE_PATH.exists():
            try:
                loaded = json.loads(_DISK_CACHE_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, ValueError):
                data = {}
        # Keep disk cache bounded
        if len(data) > 32:
            data = {}
        data[cache_key] = {"fingerprint": fingerprint, "report": report}
        _DISK_CACHE_PATH.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _run_regression_manual_override_checks() -> list[dict[str, Any]]:
    """Verify Manual Override + Undo Override flows in a separate isolated :memory: DB."""
    iso = get_connection(":memory:")
    init_db(iso)
    checks: list[dict[str, Any]] = []
    try:
        # Step 1: initial config fact + low-trust rejected fact
        ingest(iso, "Server A uses Python 3.10", source="config_file", timestamp="2026-01-10T09:00:00", use_llm=False)
        rej = ingest(iso, "Server A uses Python 3.9", source="chat_message", timestamp="2026-02-10T09:00:00", use_llm=False)[0]

        # Step 2: manual override replaces active memory & preserves system_confidence
        ov = manual_override(
            iso,
            entity="Server A",
            attribute="python_version",
            value="3.11-lts",
            scope="global",
            timestamp="2026-03-01T10:00:00",
            asserted_by="Alice",
            reason="Verified custom LTS runtime",
            force_replace=True,
            system_confidence=0.30,
            original_decision_id=rej.decision_id,
            original_memory_id=rej.memory_id,
        )
        ov_mem = iso.execute("SELECT * FROM memories WHERE id = ?", (ov.memory_id,)).fetchone()
        old_mem = iso.execute("SELECT * FROM memories WHERE value = '3.10'").fetchone()
        ov_ok = bool(
            ov.action == "REPLACE"
            and ov.rule_id == "MANUAL"
            and ov_mem is not None
            and ov_mem["source"] == MANUAL_OVERRIDE_SOURCE
            and ov_mem["confidence"] == 1.0
            and ov_mem["system_confidence"] == 0.30
            and old_mem is not None
            and old_mem["status"] == "historical"
            and old_mem["valid_to"] is not None
        )
        checks.append(
            {
                "id": "manual_override_regression",
                "title": "Human Override & Provenance Preservation",
                "input_text": "[Manual Override by Alice] Server A python_version=3.11-lts",
                "source": MANUAL_OVERRIDE_SOURCE,
                "entity": "Server A",
                "attribute": "python_version",
                "previous_value": "3.10",
                "new_value": "3.11-lts",
                "expected_outcome": "REPLACE",
                "actual_outcome": ov.action,
                "rule_id": ov.rule_id,
                "verdict": "PASS" if ov_ok else "FAIL",
                "explanation": (
                    "Manual override stored human-asserted value with confidence 1.00, preserved prior system confidence 0.30, and closed 3.10 as historical."
                    if ov_ok
                    else "Manual override failed provenance or historical closure invariant checks."
                ),
            }
        )

        # Step 3: undo manual override restores 3.10 and closes 3.11-lts as historical
        undo_res = undo_manual_override(
            iso,
            memory_id=int(ov.memory_id),  # type: ignore[arg-type]
            undone_by="Alice",
            reason="Reverting LTS test",
            effective_time="2026-03-02T10:00:00",
        )
        ov_after = iso.execute("SELECT * FROM memories WHERE id = ?", (ov.memory_id,)).fetchone()
        restored = iso.execute("SELECT * FROM memories WHERE id = ?", (undo_res["restored_memory_id"],)).fetchone()
        undo_ok = bool(
            undo_res.get("ok")
            and ov_after is not None
            and ov_after["status"] == "historical"
            and ov_after["valid_to"] is not None
            and restored is not None
            and restored["status"] == "current"
            and restored["valid_to"] is None
            and restored["value"] == "3.10"
        )
        checks.append(
            {
                "id": "manual_override_undo_regression",
                "title": "Undo Manual Override & Timeline Restoration",
                "input_text": "Undo override by Alice: Reverting LTS test",
                "source": MANUAL_OVERRIDE_SOURCE,
                "entity": "Server A",
                "attribute": "python_version",
                "previous_value": "3.11-lts",
                "new_value": "3.10",
                "expected_outcome": "UNDO",
                "actual_outcome": "UNDO" if undo_res.get("ok") else "REJECT",
                "rule_id": "MANUAL_UNDO",
                "verdict": "PASS" if undo_ok else "FAIL",
                "explanation": (
                    "Undo closed the manual override as historical and safely restored the superseded active value (3.10)."
                    if undo_ok
                    else "Undo operation failed to restore the previous active memory or close the override."
                ),
            }
        )
    finally:
        iso.close()
    return checks


_FORMAT_LABELS = {
    "text": "Natural Text",
    "log": "Deployment Log Line",
    "json": "JSON Configuration",
    "csv": "CSV Rows",
}


def _validate_decision_schema(dec: Any) -> bool:
    """Validate structural and schema invariants on an emitted Decision object."""
    if dec.action not in ("ADD", "REPLACE", "MODIFY", "COEXIST", "REJECT", "PLAN", "FLAG_CONFLICT"):
        return False
    if not dec.rule_id or not str(dec.rule_id).strip():
        return False
    if not dec.reason or not str(dec.reason).strip():
        return False
    ef = dec.extracted_fact
    if ef is not None:
        conf = ef.get("confidence")
        if conf is not None and not (0.0 <= float(conf) <= 1.0):
            return False
        attr = ef.get("attribute")
        if attr is not None and normalize_attribute(str(attr)) != str(attr):
            return False
    return True


def evaluate_input_formats(use_llm: bool = False) -> dict[str, Any]:
    """Benchmark all 4 input formats (text, log, json, csv) in isolated :memory: SQLite DBs."""
    suites: list[tuple[str, list[dict[str, Any]]]] = [
        (
            "text",
            [
                {
                    "title": "Baseline Fact Statement",
                    "raw_input": "Server A uses Python 3.10",
                    "source": "config_file",
                    "timestamp": "2026-01-10T09:00:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [("Server A", "python_version", "3.10", "global")],
                },
                {
                    "title": "Migration Update Statement",
                    "raw_input": "Server A migrated to Python 3.12",
                    "source": "deploy_log",
                    "timestamp": "2026-06-10T10:00:00",
                    "expected_error": False,
                    "expected_action": "REPLACE",
                    "expected_facts": [("Server A", "python_version", "3.12", "global")],
                },
                {
                    "title": "Hedged Future Plan",
                    "raw_input": "We might upgrade Server A to Python 3.14",
                    "source": "meeting_notes",
                    "timestamp": "2026-07-01T10:00:00",
                    "expected_error": False,
                    "expected_action": "PLAN",
                    "expected_facts": [("Server A", "python_version", "3.14", "global")],
                },
                {
                    "title": "Non-Factual Text Guard (R0)",
                    "raw_input": "Let us grab coffee at noon",
                    "source": "chat_message",
                    "timestamp": "2026-07-02T10:00:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "R0",
                },
                {
                    "title": "Empty Text Rejection",
                    "raw_input": "   ",
                    "source": "engineer_note",
                    "timestamp": "2026-07-03T10:00:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "INPUT_ERROR",
                },
            ],
        ),
        (
            "log",
            [
                {
                    "title": "Timestamped Migration Event Log",
                    "raw_input": "2026-12-04 10:30:00 INFO Server-A migrated Python from 3.10 to 3.12",
                    "source": "deploy_log",
                    "timestamp": "2026-12-04T10:30:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [("Server-A", "python_version", "3.12", "global")],
                },
                {
                    "title": "Bracketed ISO KV Config Log",
                    "raw_input": "[2026-12-04T11:00:00Z] WARN deploy API-Gateway postgres=15.4 scope=prod",
                    "source": "deploy_log",
                    "timestamp": "2026-12-04T11:00:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [("API-Gateway", "postgres_version", "15.4", "prod")],
                },
                {
                    "title": "Multi-Line Deployment Batch",
                    "raw_input": (
                        "2026-12-04 12:00:00 INFO Server-B upgraded to Python 3.12\n"
                        "2026-12-04 12:01:00 INFO Server-B region=us-east"
                    ),
                    "source": "deploy_log",
                    "timestamp": "2026-12-04T12:00:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [
                        ("Server-B", "python_version", "3.12", "global"),
                        ("Server-B", "region", "us-east", "global"),
                    ],
                },
                {
                    "title": "Failed Deployment Guard (Do Not Store)",
                    "raw_input": "2026-12-04 12:15:00 ERROR Server-A deployment to Python 3.13 failed; rolled back",
                    "source": "deploy_log",
                    "timestamp": "2026-12-04T12:15:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "R0",
                    "forbid_value": "3.13",
                },
                {
                    "title": "Malformed Log Line Error",
                    "raw_input": "not a structured log line",
                    "source": "deploy_log",
                    "timestamp": "2026-12-04T12:20:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "INPUT_ERROR",
                },
            ],
        ),
        (
            "json",
            [
                {
                    "title": "Nested Server & Runtime JSON",
                    "raw_input": json.dumps(
                        {
                            "server": "Server A",
                            "environment": "production",
                            "runtime": {"language": "Python", "version": "3.12"},
                        }
                    ),
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:00:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [("Server A", "python_version", "3.12", "prod")],
                },
                {
                    "title": "JSON Array Multi-Entity Config",
                    "raw_input": json.dumps(
                        [
                            {"server": "Server A", "environment": "prod", "postgres": "15.4"},
                            {
                                "server": "Server B",
                                "environment": "staging",
                                "runtime": {"language": "Node.js", "version": "22"},
                            },
                        ]
                    ),
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:05:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [
                        ("Server A", "postgres_version", "15.4", "prod"),
                        ("Server B", "node_version", "22", "staging"),
                    ],
                },
                {
                    "title": "Flat Config With Null Skipping",
                    "raw_input": json.dumps({"entity": "Cache-1", "redis": "7.2", "region": None}),
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:10:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [("Cache-1", "redis", "7.2", "global")],
                },
                {
                    "title": "JSON Missing Entity Guard",
                    "raw_input": json.dumps({"environment": "prod", "python": "3.12"}),
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:15:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "INPUT_ERROR",
                },
                {
                    "title": "Invalid JSON Syntax Error",
                    "raw_input": '{"server": "Server A", bad_json}',
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:20:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "INPUT_ERROR",
                },
            ],
        ),
        (
            "csv",
            [
                {
                    "title": "Tabular Multi-Row Config CSV",
                    "raw_input": (
                        "server,environment,language,version\n"
                        "Server A,production,Python,3.12\n"
                        "Server B,staging,Node.js,22"
                    ),
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:00:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [
                        ("Server A", "python_version", "3.12", "prod"),
                        ("Server B", "node_version", "22", "staging"),
                    ],
                },
                {
                    "title": "EAV CSV With Quoted Special Chars",
                    "raw_input": 'entity,attribute,value,scope\nServer C,os,"Ubuntu 22.04, LTS",prod',
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:05:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [("Server C", "os", "Ubuntu 22.04, LTS", "prod")],
                },
                {
                    "title": "Sparse / Missing Trailing Columns CSV",
                    "raw_input": (
                        "server,environment,python,postgres\n"
                        "Server D,dev,3.11\n"
                        "Server E,prod,,16.1"
                    ),
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:10:00",
                    "expected_error": False,
                    "expected_action": "ADD",
                    "expected_facts": [
                        ("Server D", "python_version", "3.11", "dev"),
                        ("Server E", "postgres_version", "16.1", "prod"),
                    ],
                },
                {
                    "title": "Header-Only CSV Error",
                    "raw_input": "server,environment,python\n",
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:15:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "INPUT_ERROR",
                },
                {
                    "title": "Duplicate CSV Header Error",
                    "raw_input": "server,server,python\nServer A,Server B,3.12",
                    "source": "config_file",
                    "timestamp": "2026-12-04T09:20:00",
                    "expected_error": True,
                    "expected_action": "REJECT",
                    "expected_rule_id": "INPUT_ERROR",
                },
            ],
        ),
    ]

    categories: dict[str, dict[str, Any]] = {}
    category_list: list[dict[str, Any]] = []
    total_cases = 0
    total_passed = 0

    for fmt, cases in suites:
        iso = get_connection(":memory:")
        init_db(iso)
        case_results: list[dict[str, Any]] = []
        parse_ok_count = 0
        extract_ok_count = 0
        schema_ok_count = 0
        error_count = 0
        total_ms = 0.0

        try:
            for case in cases:
                total_cases += 1
                t0 = time.perf_counter()
                decisions = ingest(
                    conn=iso,
                    raw_input=case["raw_input"],
                    source=case["source"],
                    timestamp=case["timestamp"],
                    input_type=fmt,
                    use_llm=(use_llm if fmt == "text" else False),
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                total_ms += elapsed_ms

                schema_valid = bool(decisions) and all(_validate_decision_schema(d) for d in decisions)
                if fmt in ("json", "csv") and decisions:
                    schema_valid = schema_valid and all(
                        d.extractor == "structured" for d in decisions
                    )
                elif fmt == "log" and decisions:
                    schema_valid = schema_valid and all(
                        d.extractor in ("rules", "llm") for d in decisions
                    )

                if case["expected_error"]:
                    expected_rule = case.get("expected_rule_id")
                    parsed_ok = (
                        bool(decisions)
                        and all(d.action == case["expected_action"] for d in decisions)
                        and (
                            expected_rule is None
                            or any(d.rule_id == expected_rule for d in decisions)
                        )
                    )
                    if case.get("forbid_value"):
                        stored = iso.execute(
                            "SELECT COUNT(*) FROM memories WHERE value = ? AND status != 'rejected'",
                            (case["forbid_value"],),
                        ).fetchone()[0]
                        parsed_ok = parsed_ok and (stored == 0)
                    extract_ok = parsed_ok
                else:
                    expected_tuples = list(case.get("expected_facts") or [])
                    actual_tuples = []
                    for d in decisions:
                        ef = d.extracted_fact or {}
                        actual_tuples.append(
                            (
                                ef.get("entity"),
                                ef.get("attribute"),
                                ef.get("value"),
                                ef.get("scope"),
                            )
                        )
                    parsed_ok = bool(decisions) and decisions[0].action == case["expected_action"]
                    extract_ok = actual_tuples == expected_tuples

                passed = parsed_ok and extract_ok and schema_valid
                if parsed_ok:
                    parse_ok_count += 1
                if extract_ok:
                    extract_ok_count += 1
                if schema_valid:
                    schema_ok_count += 1
                if not passed:
                    error_count += 1
                else:
                    total_passed += 1

                case_results.append(
                    {
                        "title": case["title"],
                        "input_preview": str(case["raw_input"]).splitlines()[0][:80],
                        "expected_action": case["expected_action"],
                        "actual_action": decisions[0].action if decisions else "NONE",
                        "rule_id": decisions[0].rule_id if decisions else "NONE",
                        "fact_count": len(decisions),
                        "parsed_ok": parsed_ok,
                        "extraction_ok": extract_ok,
                        "schema_valid": schema_valid,
                        "passed": passed,
                        "processing_ms": elapsed_ms,
                        "reason": decisions[0].reason if decisions else "",
                    }
                )
        finally:
            iso.close()

        n = len(cases)
        summary = {
            "category": fmt,
            "label": _FORMAT_LABELS[fmt],
            "total_cases": n,
            "passed_cases": n - error_count,
            "parsing_accuracy": round((parse_ok_count / n) * 100.0, 1) if n else 0.0,
            "extraction_accuracy": round((extract_ok_count / n) * 100.0, 1) if n else 0.0,
            "schema_validity": round((schema_ok_count / n) * 100.0, 1) if n else 0.0,
            "avg_processing_ms": round(total_ms / n, 2) if n else 0.0,
            "error_rate": round((error_count / n) * 100.0, 1) if n else 0.0,
            "cases": case_results,
        }
        categories[fmt] = summary
        category_list.append(summary)

    return {
        "total_cases": total_cases,
        "passed_cases": total_passed,
        "overall_accuracy": round((total_passed / total_cases) * 100.0, 1) if total_cases else 0.0,
        "categories": categories,
        "category_list": category_list,
    }


def run_evaluation(
    conn: Optional[sqlite3.Connection] = None,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Run all 13 scripted regression scenarios in an isolated SQLite DB."""
    owns_conn = conn is None
    if conn is None:
        conn = get_connection(":memory:")
        init_db(conn)

    scenario_results: list[dict[str, Any]] = []
    flat_records: list[dict[str, Any]] = []
    passed = 0
    total_steps = 0
    passed_steps = 0
    conflict_steps_total = 0
    conflict_steps_passed = 0
    operation_counts: dict[str, int] = {
        "ADD": 0,
        "REPLACE": 0,
        "MODIFY": 0,
        "COEXIST": 0,
        "REJECT": 0,
        "PLAN": 0,
        "FLAG_CONFLICT": 0,
    }

    for scenario in SCENARIOS:
        step_details = []
        scenario_passed = True
        for step_idx, step in enumerate(scenario["steps"]):
            total_steps += 1
            decisions = ingest(
                conn=conn,
                raw_input=step["raw_input"],
                source=step["source"],
                timestamp=step["timestamp"],
                input_type=step.get("input_type", "text"),
                use_llm=use_llm,
            )
            dec = decisions[0]
            operation_counts[dec.action] = operation_counts.get(dec.action, 0) + 1

            ok = dec.action == step["expected_action"]
            if "expected_warning_entity" in step:
                ok = ok and any(step["expected_warning_entity"] in w for w in dec.warnings)
            if "forbid_entity" in step:
                row = conn.execute(
                    "SELECT COUNT(*) FROM entities WHERE LOWER(canonical_name) = ?",
                    (step["forbid_entity"].lower(),),
                ).fetchone()
                ok = ok and (row[0] == 0)

            if ok:
                passed_steps += 1
            else:
                scenario_passed = False

            if step["expected_action"] in ("REPLACE", "MODIFY", "REJECT", "FLAG_CONFLICT"):
                conflict_steps_total += 1
                if ok:
                    conflict_steps_passed += 1

            verdict = "PASS" if ok else "FAIL"
            extracted = dec.extracted_fact or {}
            step_obj = {
                "raw_input": step["raw_input"],
                "source": step["source"],
                "timestamp": step["timestamp"],
                "expected_action": step["expected_action"],
                "actual_action": dec.action,
                "rule_id": dec.rule_id,
                "reason": dec.reason,
                "warnings": dec.warnings,
                "extractor": dec.extractor,
                "passed": ok,
                "verdict": verdict,
            }
            step_details.append(step_obj)
            flat_records.append(
                {
                    "id": f"reg-{scenario['id']}-{step_idx}",
                    "scenario_title": scenario["title"],
                    "input_text": step["raw_input"],
                    "source": step["source"],
                    "timestamp": step["timestamp"],
                    "entity": extracted.get("entity"),
                    "attribute": extracted.get("attribute"),
                    "previous_value": dec.previous_value,
                    "new_value": extracted.get("value"),
                    "expected_outcome": step["expected_action"],
                    "actual_outcome": dec.action,
                    "rule_id": dec.rule_id,
                    "verdict": verdict,
                    "explanation": dec.reason,
                }
            )

        if scenario_passed:
            passed += 1
        scenario_results.append(
            {
                "id": scenario["id"],
                "title": scenario["title"],
                "passed": scenario_passed,
                "steps": step_details,
            }
        )

    # End-of-demo temporal, retrieval, and graph checks
    current_py = get_current(conn, "Server A", "python_version")
    march_py = get_as_of(conn, "Server A", "python_version", "2026-03-15")
    hist_py = get_history(conn, "Server A", "python_version")
    impact_srv_a = impact_of_change(conn, "Server A")
    current_pg = get_current(conn, "Server D", "postgres_version")
    qa_current = answer(conn, "Which Python version does Server A currently use?", use_llm=False)
    qa_march = answer(conn, "What did Server A run in March?", use_llm=False)

    retrieval_assertions = [
        bool(current_py and current_py[0]["value"] == "3.13"),
        bool(march_py and march_py[0]["value"] == "3.10"),
        bool(len(hist_py) >= 3),
        "App B" in impact_srv_a,
        bool(current_pg and current_pg[0]["value"] == "15.4"),
        bool(qa_current.get("status") == "ok" and qa_current.get("answers") and qa_current["answers"][0]["value"] == "3.13"),
        bool(qa_march.get("status") == "ok" and qa_march.get("answers") and qa_march["answers"][0]["value"] == "3.10"),
    ]
    ret_num = sum(1 for flag in retrieval_assertions if flag)
    ret_den = len(retrieval_assertions)
    retrieval_accuracy = round((ret_num / ret_den) * 100.0, 1)

    superseded_rows = conn.execute(
        "SELECT supersedes_id FROM memories WHERE supersedes_id IS NOT NULL"
    ).fetchall()
    superseded_ids = [r["supersedes_id"] for r in superseded_rows]
    hist_den = len(superseded_ids)
    if superseded_ids:
        placeholders = ", ".join("?" for _ in superseded_ids)
        hist_num = conn.execute(
            f"""
            SELECT COUNT(*) FROM memories
            WHERE id IN ({placeholders}) AND status = 'historical' AND valid_to IS NOT NULL
            """,
            superseded_ids,
        ).fetchone()[0]
        historical_preservation = round((hist_num / hist_den) * 100.0, 1)
    else:
        hist_num = 0
        historical_preservation = 100.0

    non_rejected_total = conn.execute(
        "SELECT COUNT(*) FROM memories WHERE status != 'rejected'"
    ).fetchone()[0]
    with_provenance = conn.execute(
        """
        SELECT COUNT(DISTINCT m.id)
        FROM memories m
        JOIN memory_sources ms ON ms.memory_id = m.id
        WHERE m.status != 'rejected' AND m.source IS NOT NULL AND m.source != ''
        """
    ).fetchone()[0]
    provenance_availability = (
        round((with_provenance / non_rejected_total) * 100.0, 1) if non_rejected_total else 100.0
    )

    cal_rows = conn.execute(
        "SELECT status, confidence FROM memories WHERE status IN ('current', 'plan')"
    ).fetchall()
    cal_ok = sum(
        1
        for r in cal_rows
        if (r["status"] == "plan" and r["confidence"] <= 0.40)
        or (r["status"] == "current" and r["confidence"] >= 0.70)
    )
    confidence_calibration = round((cal_ok / len(cal_rows)) * 100.0, 1) if cal_rows else 100.0

    demo_checks = {
        "current_server_a": current_py[0]["value"] if current_py else None,
        "as_of_march_server_a": march_py[0]["value"] if march_py else None,
        "history_count_server_a": len(hist_py),
        "impact_server_a": impact_srv_a,
        "current_server_d_postgres": current_pg[0]["value"] if current_pg else None,
    }

    if owns_conn:
        conn.close()

    # Run isolated regression checks for manual override + undo override without touching conn
    regression_extras = _run_regression_manual_override_checks()
    input_formats = evaluate_input_formats(use_llm=use_llm)

    total = len(SCENARIOS)
    pass_rate = round((passed / total) * 100.0, 1) if total else 0.0
    conflict_detection_accuracy = (
        round((conflict_steps_passed / conflict_steps_total) * 100.0, 1)
        if conflict_steps_total
        else 100.0
    )
    resolution_decision_accuracy = (
        round((passed_steps / total_steps) * 100.0, 1) if total_steps else 100.0
    )

    return {
        "mode": "regression",
        "mode_label": "Standard Regression",
        "data_source": "Isolated SQLite Test Database (Controlled Fixtures)",
        "evaluated_at": now_iso(),
        "empty_state": False,
        "empty_reason": None,
        "cache_hit": False,
        "passed": passed,
        "total": total,
        "pass_rate": pass_rate,
        "total_steps": total_steps,
        "passed_steps": passed_steps,
        "evaluated_count": total_steps,
        "verifiable_count": total_steps,
        "status_counts": {
            "PASS": passed_steps,
            "FAIL": total_steps - passed_steps,
            "PARTIALLY_VERIFIED": 0,
            "NOT_VERIFIABLE": 0,
            "NOT_APPLICABLE": 0,
        },
        "metrics": {
            "conflict_detection_accuracy": conflict_detection_accuracy,
            "resolution_decision_accuracy": resolution_decision_accuracy,
            "historical_preservation": historical_preservation,
            "retrieval_accuracy": retrieval_accuracy,
            "provenance_availability": provenance_availability,
            "confidence_calibration": confidence_calibration,
        },
        "metric_details": {
            "conflict_detection_accuracy": {
                "value": conflict_detection_accuracy,
                "numerator": conflict_steps_passed,
                "denominator": conflict_steps_total,
                "status": "measured",
            },
            "resolution_decision_accuracy": {
                "value": resolution_decision_accuracy,
                "numerator": passed_steps,
                "denominator": total_steps,
                "status": "measured",
            },
            "historical_preservation": {
                "value": historical_preservation,
                "numerator": hist_num,
                "denominator": hist_den,
                "status": "measured",
            },
            "retrieval_accuracy": {
                "value": retrieval_accuracy,
                "numerator": ret_num,
                "denominator": ret_den,
                "status": "measured",
            },
            "provenance_availability": {
                "value": provenance_availability,
                "numerator": with_provenance,
                "denominator": non_rejected_total,
                "status": "measured",
            },
            "confidence_calibration": {
                "value": confidence_calibration,
                "numerator": cal_ok,
                "denominator": len(cal_rows),
                "status": "measured",
            },
        },
        "operation_counts": operation_counts,
        "scenarios": scenario_results,
        "records": flat_records,
        "regression_extras": regression_extras,
        "input_formats": input_formats,
        "demo_checks": demo_checks,
    }


def _describe_record_scenario(dec_row: dict[str, Any], mem_row: Optional[dict[str, Any]], meta: dict[str, Any]) -> str:
    action = dec_row["action"]
    rule = dec_row["rule_id"]
    if rule == "MANUAL":
        if meta.get("force_replace"):
            return "Human Override (Force Replace)"
        return "Human Override Entry"
    if rule == "MANUAL_UNDO" or action == "UNDO":
        return "Undo Manual Override"
    if rule == "UNDO_BLOCKED":
        return "Blocked Undo Protection"
    if rule == "SECURITY_REJECT":
        return "Unauthorized Source Rejection"
    if rule in ("HUMAN_RESOLVE", "CONFLICT_RESOLVE"):
        return "Manual Conflict Resolution"
    if rule == "R0":
        return "Unstructured / Non-Factual Input Guard"
    if rule == "R3":
        return "Duplicate Corroboration"
    if rule == "R4":
        return "Stale Update / Chronological Backfill"
    if rule == "R10":
        return "Low-Trust Source Rejection"
    if action == "PLAN":
        return "Hedged / Planned Update"
    if action == "FLAG_CONFLICT":
        return "Simultaneous Equal-Trust Conflict"
    if action == "REPLACE":
        return "Authoritative Memory Replacement"
    if action == "MODIFY":
        return "Precision Refinement"
    if action == "COEXIST":
        return "Multi-Valued / Scoped Coexistence"
    if action == "ADD":
        return "New Memory Ingestion"
    return f"Memory Decision ({action})"


def _normalize_date_str(ts: Optional[str]) -> str:
    if not ts:
        return ""
    return str(ts).strip()[:10]


def _filter_decisions(
    all_decisions: list[dict[str, Any]],
    mem_by_id: dict[int, dict[str, Any]],
    filter_kind: str,
    date_from: Optional[str],
    date_to: Optional[str],
    evaluate_all: bool,
) -> list[dict[str, Any]]:
    kind = filter_kind if filter_kind in VALID_FILTERS else "recent"
    if evaluate_all and kind in ("recent", "latest"):
        kind = "all"

    selected = list(all_decisions)

    if kind == "latest" and selected:
        last_ts = selected[-1]["timestamp"]
        last_batch = [d for d in selected if d["timestamp"] == last_ts]
        # If the latest decision is part of an ingestion batch or standalone, keep at least the latest item
        selected = last_batch if last_batch else [selected[-1]]
    elif kind == "conflicts":
        selected = [
            d for d in selected
            if d["action"] == "FLAG_CONFLICT" or d["rule_id"] in ("R8", "HUMAN_RESOLVE", "CONFLICT_RESOLVE")
        ]
    elif kind == "replacements":
        selected = [d for d in selected if d["action"] in ("REPLACE", "MODIFY")]
    elif kind == "rejections":
        selected = [d for d in selected if d["action"] == "REJECT"]
    elif kind == "coexisting":
        selected = [d for d in selected if d["action"] == "COEXIST"]
    elif kind == "manual_overrides":
        selected = [
            d for d in selected
            if d["rule_id"] == "MANUAL"
            or (
                d["memory_id"] in mem_by_id
                and mem_by_id[d["memory_id"]].get("source") == MANUAL_OVERRIDE_SOURCE
                and d["rule_id"] not in ("MANUAL_UNDO", "UNDO_BLOCKED")
            )
        ]
    elif kind == "undo_operations":
        selected = [
            d for d in selected
            if d["action"] == "UNDO" or d["rule_id"] in ("MANUAL_UNDO", "UNDO_BLOCKED")
        ]

    d_from = _normalize_date_str(date_from)
    d_to = _normalize_date_str(date_to)
    if d_from:
        selected = [d for d in selected if _normalize_date_str(d["timestamp"]) >= d_from]
    if d_to:
        selected = [d for d in selected if _normalize_date_str(d["timestamp"]) <= d_to]

    if kind == "recent" and not evaluate_all and len(selected) > 25:
        selected = selected[-25:]

    return selected


def _build_pre_decision_snapshot(
    prod_conn: sqlite3.Connection,
    target_dec_id: int,
    all_decisions: list[dict[str, Any]],
    all_memories: list[dict[str, Any]],
    all_entities: list[dict[str, Any]],
    all_aliases: list[dict[str, Any]],
    all_sources: list[dict[str, Any]],
    all_deps: list[dict[str, Any]],
    all_conflicts: list[dict[str, Any]],
) -> tuple[sqlite3.Connection, dict[int, int]]:
    """Build an isolated :memory: SQLite DB mirroring the exact pre-decision state."""
    sim = get_connection(":memory:")
    init_db(sim)

    # Determine creation decision id for each memory
    creation_dec_id: dict[int, int] = {}
    creation_dec_row: dict[int, dict[str, Any]] = {}
    for dec in all_decisions:
        mid = dec.get("memory_id")
        if mid is None:
            continue
        if dec["rule_id"] in ("R3", "MANUAL_UNDO", "UNDO_BLOCKED", "HUMAN_RESOLVE", "CONFLICT_RESOLVE") or dec["action"] == "UNDO":
            continue
        if mid not in creation_dec_id:
            creation_dec_id[mid] = dec["id"]
            creation_dec_row[mid] = dec

    # Fallback: if any memory lacks a creation decision row, infer from id ordering
    for m in all_memories:
        if m["id"] not in creation_dec_id:
            creation_dec_id[m["id"]] = 0

    included_memories = [m for m in all_memories if creation_dec_id.get(m["id"], 0) < target_dec_id]
    included_mem_ids = {m["id"] for m in included_memories}

    # Replay status evolution strictly up to (target_dec_id - 1)
    sim_status: dict[int, str] = {}
    sim_valid_to: dict[int, Optional[str]] = {}
    for m in included_memories:
        cdec = creation_dec_row.get(m["id"])
        if cdec is None:
            sim_status[m["id"]] = m["status"]
            sim_valid_to[m["id"]] = m["valid_to"]
            continue
        c_act = cdec["action"]
        c_meta = cdec.get("metadata") or {}
        if c_act == "FLAG_CONFLICT":
            sim_status[m["id"]] = "conflict"
            sim_valid_to[m["id"]] = None
        elif c_act == "PLAN":
            sim_status[m["id"]] = "plan"
            sim_valid_to[m["id"]] = None
        elif c_act == "REJECT":
            sim_status[m["id"]] = "rejected"
            sim_valid_to[m["id"]] = m["valid_from"]
        elif c_act == "ADD" and c_meta.get("timeline_rule") == "R4":
            sim_status[m["id"]] = "historical"
            sim_valid_to[m["id"]] = m["valid_to"]
        else:
            sim_status[m["id"]] = "current"
            sim_valid_to[m["id"]] = None

    # Apply transitions from decisions strictly before target_dec_id
    mem_by_id = {m["id"]: m for m in included_memories}
    for dec in all_decisions:
        if dec["id"] >= target_dec_id:
            break
        meta = dec.get("metadata") or {}
        mid = dec.get("memory_id")
        if dec["action"] in ("REPLACE", "MODIFY") and mid in mem_by_id:
            sup_id = mem_by_id[mid].get("supersedes_id")
            if sup_id in mem_by_id:
                sim_status[sup_id] = "historical"
                sim_valid_to[sup_id] = mem_by_id[mid]["valid_from"]
        elif dec["action"] == "FLAG_CONFLICT":
            for aid in dec.get("affected_memory_ids") or []:
                if aid in mem_by_id:
                    sim_status[aid] = "conflict"
        elif dec["action"] == "UNDO" or dec["rule_id"] == "MANUAL_UNDO":
            undone_id = meta.get("original_override_memory_id")
            restored_id = meta.get("restored_memory_id")
            if undone_id in mem_by_id:
                sim_status[undone_id] = "historical"
                sim_valid_to[undone_id] = meta.get("effective_time") or dec["timestamp"]
            if restored_id in mem_by_id:
                sim_status[restored_id] = "current"
                sim_valid_to[restored_id] = None
        elif dec["rule_id"] in ("HUMAN_RESOLVE", "CONFLICT_RESOLVE"):
            for aid in dec.get("affected_memory_ids") or []:
                if aid in mem_by_id:
                    sim_status[aid] = mem_by_id[aid]["status"]
                    sim_valid_to[aid] = mem_by_id[aid]["valid_to"]

    # Determine which entities existed prior to target_dec_id
    referenced_entity_ids = {m["entity_id"] for m in included_memories}
    target_dec = next((d for d in all_decisions if d["id"] == target_dec_id), None)
    target_ts = target_dec["timestamp"] if target_dec else ""
    included_deps = [
        d for d in all_deps
        if d["from_entity_id"] in referenced_entity_ids
        and d["to_entity_id"] in referenced_entity_ids
        and (not target_ts or d["valid_from"] <= target_ts)
    ]

    entity_id_map: dict[int, int] = {}
    for ent in all_entities:
        if ent["id"] in referenced_entity_ids:
            cur = sim.execute(
                "INSERT INTO entities (canonical_name, type, created_at) VALUES (?, ?, ?)",
                (ent["canonical_name"], ent["type"], ent["created_at"]),
            )
            entity_id_map[ent["id"]] = int(cur.lastrowid)

    for al in all_aliases:
        if al["entity_id"] in entity_id_map:
            sim.execute(
                "INSERT OR IGNORE INTO entity_aliases (entity_id, alias_normalized) VALUES (?, ?)",
                (entity_id_map[al["entity_id"]], al["alias_normalized"]),
            )

    mem_id_map: dict[int, int] = {}
    for m in included_memories:
        sim_sup = mem_id_map.get(m["supersedes_id"]) if m["supersedes_id"] else None
        cur = sim.execute(
            """
            INSERT INTO memories (
                entity_id, attribute, value, value_normalized, scope,
                valid_from, valid_to, recorded_at, status, confidence,
                system_confidence, asserted_by, source, source_trust,
                extractor, supersedes_id, raw_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entity_id_map[m["entity_id"]],
                m["attribute"],
                m["value"],
                m["value_normalized"],
                m["scope"],
                m["valid_from"],
                sim_valid_to[m["id"]],
                m["recorded_at"],
                sim_status[m["id"]],
                m["confidence"],
                m["system_confidence"],
                m["asserted_by"],
                m["source"],
                m["source_trust"],
                m["extractor"],
                sim_sup,
                m["raw_text"],
            ),
        )
        mem_id_map[m["id"]] = int(cur.lastrowid)

    for src in all_sources:
        if src["memory_id"] in mem_id_map:
            sim.execute(
                "INSERT INTO memory_sources (memory_id, source, source_trust, timestamp, raw_text) VALUES (?, ?, ?, ?, ?)",
                (mem_id_map[src["memory_id"]], src["source"], src["source_trust"], src["timestamp"], src["raw_text"]),
            )

    for dep in included_deps:
        sim.execute(
            """
            INSERT INTO dependencies (from_entity_id, to_entity_id, relation, valid_from, valid_to, source, compatibility_note)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entity_id_map[dep["from_entity_id"]],
                entity_id_map[dep["to_entity_id"]],
                dep["relation"],
                dep["valid_from"],
                dep["valid_to"],
                dep["source"],
                dep["compatibility_note"],
            ),
        )

    for conf in all_conflicts:
        if conf["memory_id_a"] in mem_id_map and conf["memory_id_b"] in mem_id_map:
            if sim_status.get(conf["memory_id_a"]) == "conflict" or sim_status.get(conf["memory_id_b"]) == "conflict":
                sim.execute(
                    """
                    INSERT INTO conflicts (entity_id, attribute, scope, memory_id_a, memory_id_b, status)
                    VALUES (?, ?, ?, ?, ?, 'open')
                    """,
                    (
                        entity_id_map[conf["entity_id"]],
                        conf["attribute"],
                        conf["scope"],
                        mem_id_map[conf["memory_id_a"]],
                        mem_id_map[conf["memory_id_b"]],
                    ),
                )

    sim.commit()
    return sim, mem_id_map


def _build_csv_row(entity: str, attribute: str, value: str, scope: str, timestamp: str) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["entity", "attribute", "value", "scope", "timestamp"])
    writer.writerow([entity, attribute, value, scope, timestamp])
    return buf.getvalue().strip()


def _prepare_replay_input(
    dec: dict[str, Any],
    mem: Optional[dict[str, Any]],
) -> tuple[str | dict[str, Any], str]:
    """Determine (raw_input, input_type) for replaying an automated ingestion decision."""
    input_text = str(dec.get("input_text") or "")
    extractor = str(dec.get("extractor") or "rules")
    meta = dec.get("metadata") or {}
    recorded_fmt = str(meta.get("input_type") or "").strip().lower()

    if dec.get("rule_id") == "INPUT_ERROR" and recorded_fmt in ("text", "log", "json", "csv"):
        return (input_text, recorded_fmt)

    if extractor == "structured":
        stripped = input_text.lstrip()
        if recorded_fmt == "json" or stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, (dict, list)) and mem is not None:
                    # Isolate single-fact JSON if multi-attribute or multi-entity
                    return (
                        {
                            "entity": mem["entity_name"],
                            "scope": mem["scope"],
                            "timestamp": mem["valid_from"],
                            mem["attribute"]: mem["value"],
                        },
                        "json",
                    )
            except ValueError:
                pass
            return (input_text, "json")

        non_empty_lines = [ln.strip() for ln in input_text.splitlines() if ln.strip()]
        if recorded_fmt == "log" or (non_empty_lines and _LOG_LINE_PREFIX.match(non_empty_lines[0])):
            return (input_text.strip(), "log")

        if mem is not None:
            return (
                _build_csv_row(
                    str(mem["entity_name"]),
                    str(mem["attribute"]),
                    str(mem["value"]),
                    str(mem["scope"]),
                    str(mem["valid_from"]),
                ),
                "csv",
            )
        if recorded_fmt == "csv":
            return (input_text, "csv")

    if recorded_fmt in ("log", "json", "csv"):
        return (input_text, recorded_fmt)
    return (input_text, "text")


def _evaluate_single_record(
    prod_conn: sqlite3.Connection,
    dec: dict[str, Any],
    mem_by_id: dict[int, dict[str, Any]],
    all_decisions: list[dict[str, Any]],
    all_memories: list[dict[str, Any]],
    all_entities: list[dict[str, Any]],
    all_aliases: list[dict[str, Any]],
    all_sources: list[dict[str, Any]],
    all_deps: list[dict[str, Any]],
    all_conflicts: list[dict[str, Any]],
    source_counts_by_mem: dict[int, int],
    restored_mem_ids: set[int],
    superseded_after_map: dict[int, int],
    use_llm: bool = False,
) -> dict[str, Any]:
    meta = dec.get("metadata") or {}
    mem_id = dec.get("memory_id")
    mem = mem_by_id.get(mem_id) if mem_id is not None else None

    entity_name = (
        (mem["entity_name"] if mem else None)
        or meta.get("entity")
        or (mem_by_id[meta["original_override_memory_id"]]["entity_name"] if meta.get("original_override_memory_id") in mem_by_id else None)
    )
    attribute = (
        (mem["attribute"] if mem else None)
        or meta.get("attribute")
        or (mem_by_id[meta["original_override_memory_id"]]["attribute"] if meta.get("original_override_memory_id") in mem_by_id else None)
    )
    new_value = (
        meta.get("new_value")
        if meta.get("decision_type") == "undo_override"
        else (mem["value"] if mem else meta.get("new_value"))
    )
    prev_value = meta.get("previous_value")
    if prev_value is None and mem is not None:
        sup_id = mem.get("supersedes_id")
        if sup_id in mem_by_id:
            prev_value = mem_by_id[sup_id]["value"]
        else:
            for aid in dec.get("affected_memory_ids") or []:
                if aid != mem["id"] and aid in mem_by_id:
                    prev_value = mem_by_id[aid]["value"]
                    break

    source = (
        (mem["source"] if mem else None)
        or meta.get("source")
        or meta.get("security_blocked_source")
        or (MANUAL_OVERRIDE_SOURCE if dec["rule_id"] in ("MANUAL", "MANUAL_UNDO", "UNDO_BLOCKED", "MANUAL_INVALID") else None)
    )

    scenario_title = _describe_record_scenario(dec, mem, meta)
    base_record: dict[str, Any] = {
        "id": f"live-{dec['id']}",
        "decision_id": dec["id"],
        "memory_id": mem_id,
        "scenario_title": scenario_title,
        "input_text": dec["input_text"],
        "source": source,
        "timestamp": dec["timestamp"],
        "entity": entity_name,
        "attribute": attribute,
        "previous_value": prev_value,
        "new_value": new_value,
        "expected_outcome": None,
        "actual_outcome": dec["action"],
        "rule_id": dec["rule_id"],
        "verdict": "NOT_VERIFIABLE",
        "explanation": "",
        "checks": {},
    }

    # Check non-independently-verifiable cases first
    if dec["rule_id"] in ("HUMAN_RESOLVE", "CONFLICT_RESOLVE"):
        base_record["expected_outcome"] = "Not independently verified"
        base_record["explanation"] = (
            "Recorded human conflict resolution choice. Automated rule replay cannot independently re-derive subjective conflict resolution choices."
        )
        return base_record

    if dec["rule_id"] not in ("R0", "INPUT_ERROR", "SECURITY_REJECT", "MANUAL_INVALID", "MANUAL_UNDO", "UNDO_BLOCKED") and mem is None:
        base_record["expected_outcome"] = "Not independently verified"
        base_record["explanation"] = (
            "Insufficient linked memory metadata to independently reconstruct and verify this decision."
        )
        return base_record

    if dec["rule_id"] not in ("MANUAL", "MANUAL_UNDO", "UNDO_BLOCKED", "MANUAL_INVALID") and not str(dec["input_text"] or "").strip():
        base_record["expected_outcome"] = "Not independently verified"
        base_record["explanation"] = "Original input text is missing, so extraction and decision rules cannot be independently replayed."
        return base_record

    if dec["extractor"] == "gemini" and not use_llm:
        # Check if deterministic rules happen to reproduce the exact same extraction
        if mem is None:
            base_record["expected_outcome"] = "Not independently verified"
            base_record["explanation"] = (
                "Originally processed using Gemini extraction, which cannot be independently re-verified offline."
            )
            return base_record
        rule_facts = from_text(
            str(dec["input_text"]),
            source=str(source or "engineer_note"),
            timestamp=str(dec["timestamp"]),
            use_llm=False,
        )
        matched_rule_fact = any(
            rf.entity
            and rf.attribute
            and rf.value
            and rf.entity.strip().lower() == str(mem["entity_name"]).strip().lower()
            and normalize_attribute(rf.attribute) == mem["attribute"]
            and rf.value.strip().lower() == str(mem["value"]).strip().lower()
            for rf in rule_facts
        )
        if not matched_rule_fact:
            base_record["expected_outcome"] = "Not independently verified"
            base_record["explanation"] = (
                "This fact was extracted by Gemini AI rather than deterministic rules, so its extraction cannot be independently verified offline."
            )
            return base_record

    if dec["rule_id"] == "MANUAL":
        asserted_by = meta.get("asserted_by") or (mem["asserted_by"] if mem else None)
        ov_reason = meta.get("override_reason")
        if not asserted_by or not ov_reason:
            base_record["expected_outcome"] = "Not independently verified"
            base_record["explanation"] = "Missing human override provenance metadata (asserted_by or override_reason)."
            return base_record

    # Build isolated pre-decision snapshot and replay using the real deterministic engine
    sim_conn, mem_id_map = _build_pre_decision_snapshot(
        prod_conn,
        target_dec_id=dec["id"],
        all_decisions=all_decisions,
        all_memories=all_memories,
        all_entities=all_entities,
        all_aliases=all_aliases,
        all_sources=all_sources,
        all_deps=all_deps,
        all_conflicts=all_conflicts,
    )

    try:
        if dec["rule_id"] == "MANUAL":
            asserted_by = str(meta.get("asserted_by") or (mem["asserted_by"] if mem else ""))
            ov_reason = str(meta.get("override_reason") or "")
            eff_ts = str(meta.get("effective_date") or dec["timestamp"])
            scope = str((mem["scope"] if mem else None) or meta.get("scope") or "global")
            force_rep = bool(meta.get("force_replace", False))
            sys_conf = meta.get("system_confidence")
            if sys_conf is None and mem is not None:
                sys_conf = mem.get("system_confidence")

            sim_dec = manual_override(
                sim_conn,
                entity=str(entity_name),
                attribute=str(attribute),
                value=str(new_value),
                scope=scope,
                timestamp=eff_ts,
                asserted_by=asserted_by,
                reason=ov_reason,
                force_replace=force_rep,
                system_confidence=float(sys_conf) if sys_conf is not None else None,
            )
            expected_action = sim_dec.action
            base_record["expected_outcome"] = expected_action

            if expected_action != dec["action"]:
                base_record["verdict"] = "FAIL"
                base_record["explanation"] = (
                    f"Expected {expected_action} when replaying manual override against prior memory state, but recorded {dec['action']}."
                )
                return base_record

            # Verify manual override invariants in live DB
            inv_errors: list[str] = []
            if mem is None:
                inv_errors.append("Missing stored manual_override memory record.")
            else:
                if mem["source"] != MANUAL_OVERRIDE_SOURCE:
                    inv_errors.append(f"Expected source '{MANUAL_OVERRIDE_SOURCE}', found '{mem['source']}'.")
                if abs(float(mem["source_trust"]) - 1.0) > 1e-6 or abs(float(mem["confidence"]) - 1.0) > 1e-6:
                    inv_errors.append("Manual override trust/confidence is not 1.00.")
                if not mem.get("asserted_by"):
                    inv_errors.append("Missing asserted_by attribution.")
                if sim_dec.close_old and mem.get("supersedes_id") is not None:
                    sup_mem = mem_by_id.get(int(mem["supersedes_id"]))
                    if sup_mem is not None and sup_mem["id"] not in restored_mem_ids:
                        if sup_mem["status"] != "historical" or not sup_mem.get("valid_to"):
                            inv_errors.append("Superseded memory was not closed as historical with valid_to.")

            if inv_errors:
                base_record["verdict"] = "FAIL"
                base_record["explanation"] = " ".join(inv_errors)
            else:
                base_record["verdict"] = "PASS"
                base_record["explanation"] = (
                    f"Verified manual override replay ({expected_action}): source_trust=1.00, confidence=1.00, attribution preserved"
                    + (", and prior record closed as historical." if prev_value else ".")
                )
            base_record["checks"] = {
                "provenance_ok": bool(mem and source_counts_by_mem.get(mem["id"], 0) > 0),
                "confidence_ok": bool(mem and abs(float(mem["confidence"]) - 1.0) <= 1e-6),
                "historical_checked": bool(mem and mem.get("supersedes_id") is not None),
                "historical_ok": not any("Superseded memory" in e for e in inv_errors),
            }
            return base_record

        if dec["rule_id"] == "MANUAL_UNDO" or dec["action"] == "UNDO":
            orig_mem_id = meta.get("original_override_memory_id")
            if orig_mem_id is None or int(orig_mem_id) not in mem_id_map:
                base_record["expected_outcome"] = "Not independently verified"
                base_record["explanation"] = "Original manual override memory could not be mapped in pre-undo snapshot."
                return base_record

            sim_target_id = mem_id_map[int(orig_mem_id)]
            try:
                sim_undo = undo_manual_override(
                    sim_conn,
                    memory_id=sim_target_id,
                    undone_by=str(meta.get("undone_by") or "Operator"),
                    reason=str(meta.get("undo_reason") or "Undo verification"),
                    effective_time=str(meta.get("effective_time") or dec["timestamp"]),
                )
                expected_action = "UNDO" if sim_undo.get("ok") else "REJECT"
            except ValueError as exc:
                expected_action = "REJECT"
                base_record["expected_outcome"] = expected_action
                base_record["verdict"] = "FAIL"
                base_record["explanation"] = (
                    f"Independent undo replay blocked ({exc}), contradicting recorded UNDO outcome."
                )
                return base_record

            base_record["expected_outcome"] = expected_action
            orig_live = mem_by_id.get(int(orig_mem_id))
            restored_live_id = meta.get("restored_memory_id")
            restored_live = mem_by_id.get(int(restored_live_id)) if restored_live_id is not None else None

            inv_errors = []
            if orig_live is None or orig_live["status"] != "historical" or not orig_live.get("valid_to"):
                inv_errors.append("Undone manual override was not closed as historical with valid_to.")
            if restored_live is not None and restored_live["id"] not in superseded_after_map:
                # Only expect restored_live to remain current if no later decision superseded/undid it
                later_replaced = any(
                    d["id"] > dec["id"]
                    and d["action"] in ("REPLACE", "MODIFY", "FLAG_CONFLICT")
                    and restored_live["id"] in (d.get("affected_memory_ids") or [])
                    for d in all_decisions
                )
                if not later_replaced and (restored_live["status"] != "current" or restored_live.get("valid_to") is not None):
                    inv_errors.append("Restored prior memory is not active with open validity window.")

            if inv_errors:
                base_record["verdict"] = "FAIL"
                base_record["explanation"] = " ".join(inv_errors)
            else:
                base_record["verdict"] = "PASS"
                base_record["explanation"] = (
                    "Verified undo replay: manual override closed as historical and prior memory safely restored."
                )
            base_record["checks"] = {
                "historical_checked": True,
                "historical_ok": not any("Undone manual override" in e for e in inv_errors),
            }
            return base_record

        if dec["rule_id"] == "UNDO_BLOCKED":
            orig_mem_id = meta.get("original_override_memory_id") or dec.get("memory_id")
            if orig_mem_id is None or int(orig_mem_id) not in mem_id_map:
                base_record["expected_outcome"] = "Not independently verified"
                base_record["explanation"] = "Target manual override memory was not found in pre-attempt snapshot."
                return base_record
            sim_target_id = mem_id_map[int(orig_mem_id)]
            blocked = False
            try:
                undo_manual_override(
                    sim_conn,
                    memory_id=sim_target_id,
                    undone_by=str(meta.get("undone_by") or "Operator"),
                    reason=str(meta.get("undo_reason") or "Undo verification"),
                    effective_time=str(meta.get("effective_time") or dec["timestamp"]),
                )
            except ValueError:
                blocked = True
            expected_action = "REJECT" if blocked else "UNDO"
            base_record["expected_outcome"] = expected_action
            if expected_action == dec["action"]:
                base_record["verdict"] = "PASS"
                base_record["explanation"] = "Verified undo safeguard: reversal was deterministically blocked to protect timeline integrity."
            else:
                base_record["verdict"] = "FAIL"
                base_record["explanation"] = f"Expected {expected_action}, but recorded {dec['action']}."
            return base_record

        # Automated ingestion replay
        raw_input, input_type = _prepare_replay_input(dec, mem)
        replay_source = str(source or "engineer_note")
        sim_decisions = ingest(
            sim_conn,
            raw_input=raw_input,
            source=replay_source,
            timestamp=str(dec["timestamp"]),
            input_type=input_type,
            use_llm=False,
        )

        # Pick matching fact decision if multiple facts were extracted from text
        sim_dec = sim_decisions[0]
        if len(sim_decisions) > 1 and mem is not None:
            for candidate_dec in sim_decisions:
                ef = candidate_dec.extracted_fact or {}
                if (
                    str(ef.get("entity") or "").strip().lower() == str(mem["entity_name"]).strip().lower()
                    and normalize_attribute(str(ef.get("attribute") or "")) == mem["attribute"]
                ):
                    sim_dec = candidate_dec
                    break

        expected_action = sim_dec.action
        base_record["expected_outcome"] = expected_action

        if expected_action != dec["action"]:
            base_record["verdict"] = "FAIL"
            base_record["explanation"] = (
                f"Expected {expected_action} ({sim_dec.rule_id}) from deterministic replay, "
                f"but recorded {dec['action']} ({dec['rule_id']})."
            )
            return base_record

        # Verify live post-conditions on prod_conn
        critical_failures: list[str] = []
        partial_warnings: list[str] = []

        # 1. Never create an "Unknown" entity
        if entity_name and str(entity_name).strip().lower() == "unknown":
            critical_failures.append("Stored an invalid 'Unknown' entity instead of rejecting via R0.")

        # 2. Historical closure for REPLACE / MODIFY
        historical_checked = False
        historical_ok = True
        if dec["action"] in ("REPLACE", "MODIFY") and mem is not None:
            historical_checked = True
            sup_id = mem.get("supersedes_id")
            if sup_id is None:
                historical_ok = False
                critical_failures.append("Replacement record does not link to the superseded memory via supersedes_id.")
            else:
                sup_mem = mem_by_id.get(int(sup_id))
                if sup_mem is None:
                    historical_ok = False
                    critical_failures.append("Superseded memory record is missing from history.")
                elif sup_mem["id"] not in restored_mem_ids:
                    if sup_mem["status"] != "historical" or not sup_mem.get("valid_to"):
                        historical_ok = False
                        critical_failures.append(
                            f"Superseded record '{sup_mem['value']}' has status '{sup_mem['status']}' (expected historical with valid_to)."
                        )

        # 3. Provenance linkage for non-rejected memories (and R3 corroboration)
        provenance_checked = False
        provenance_ok = True
        if mem is not None and (mem["status"] != "rejected" or dec["rule_id"] == "R3"):
            provenance_checked = True
            if source_counts_by_mem.get(mem["id"], 0) < 1 or not mem.get("source"):
                provenance_ok = False
                partial_warnings.append("Linked memory lacks provenance entries in memory_sources.")

        # 4. Confidence calibration check
        conf_checked = False
        conf_ok = True
        if mem is not None and mem["status"] in ("current", "plan"):
            conf_checked = True
            conf_val = float(mem["confidence"])
            if mem["status"] == "plan" and conf_val > 0.40:
                conf_ok = False
                partial_warnings.append(f"Planned memory confidence {conf_val:.2f} exceeds 0.40 cap.")
            elif mem["status"] == "current" and conf_val < 0.70:
                conf_ok = False
                partial_warnings.append(f"Current memory confidence {conf_val:.2f} is below 0.70 threshold.")

        base_record["checks"] = {
            "historical_checked": historical_checked,
            "historical_ok": historical_ok,
            "provenance_checked": provenance_checked,
            "provenance_ok": provenance_ok,
            "confidence_checked": conf_checked,
            "confidence_ok": conf_ok,
        }

        if critical_failures:
            base_record["verdict"] = "FAIL"
            base_record["explanation"] = " ".join(critical_failures)
        elif partial_warnings:
            base_record["verdict"] = "PARTIALLY_VERIFIED"
            base_record["explanation"] = (
                f"Decision outcome ({expected_action}) matched deterministic replay, with secondary warnings: "
                + " ".join(partial_warnings)
            )
        else:
            base_record["verdict"] = "PASS"
            base_record["explanation"] = (
                f"Deterministic replay independently confirmed {expected_action} ({sim_dec.rule_id})"
                + (f" and verified historical closure of '{prev_value}'." if historical_checked else ".")
            )
        return base_record
    finally:
        sim_conn.close()


def run_my_data_evaluation(
    conn: sqlite3.Connection,
    *,
    filter_kind: str = "recent",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    evaluate_all: bool = False,
    force_refresh: bool = False,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Evaluate live MemoryMesh records in strictly read-only mode using isolated replay DBs."""
    norm_filter = filter_kind if filter_kind in VALID_FILTERS else "recent"
    db_id, is_file_backed = _get_db_identity(conn)
    fingerprint = compute_data_fingerprint(conn)
    cache_key = json.dumps(
        [db_id, norm_filter, _normalize_date_str(date_from), _normalize_date_str(date_to), bool(evaluate_all), bool(use_llm)],
        separators=(",", ":"),
    )

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _EVAL_CACHE.get(cache_key)
            if cached and cached.get("fingerprint") == fingerprint:
                hit_report = copy.deepcopy(cached["report"])
                hit_report["cache_hit"] = True
                return hit_report
        if is_file_backed:
            disk_hit = _read_disk_cache(cache_key, fingerprint)
            if disk_hit is not None:
                with _CACHE_LOCK:
                    _EVAL_CACHE[cache_key] = {"fingerprint": fingerprint, "report": copy.deepcopy(disk_hit)}
                disk_hit["cache_hit"] = True
                return disk_hit

    # Read-only queries against live conn
    all_entities = [
        dict(r)
        for r in conn.execute("SELECT * FROM entities ORDER BY id ASC").fetchall()
    ]
    all_aliases = [
        dict(r)
        for r in conn.execute("SELECT * FROM entity_aliases ORDER BY id ASC").fetchall()
    ]
    all_memories = [
        dict(r)
        for r in conn.execute(
            """
            SELECT m.*, e.canonical_name AS entity_name
            FROM memories m
            JOIN entities e ON m.entity_id = e.id
            ORDER BY m.id ASC
            """
        ).fetchall()
    ]
    all_sources = [
        dict(r)
        for r in conn.execute("SELECT * FROM memory_sources ORDER BY id ASC").fetchall()
    ]
    all_deps = [
        dict(r)
        for r in conn.execute("SELECT * FROM dependencies ORDER BY id ASC").fetchall()
    ]
    all_conflicts = [
        dict(r)
        for r in conn.execute("SELECT * FROM conflicts ORDER BY id ASC").fetchall()
    ]

    raw_decisions = conn.execute("SELECT * FROM decision_log ORDER BY id ASC").fetchall()
    all_decisions: list[dict[str, Any]] = []
    for r in raw_decisions:
        try:
            meta = json.loads(r["metadata_json"] or "{}") if "metadata_json" in r.keys() and r["metadata_json"] else {}
        except ValueError:
            meta = {}
        try:
            affected = json.loads(r["affected_memory_ids"] or "[]")
        except ValueError:
            affected = []
        all_decisions.append(
            {
                "id": int(r["id"]),
                "timestamp": r["timestamp"],
                "input_text": r["input_text"],
                "action": r["action"],
                "rule_id": r["rule_id"],
                "reason": r["reason"],
                "memory_id": r["memory_id"],
                "affected_memory_ids": affected,
                "extractor": r["extractor"],
                "metadata": meta if isinstance(meta, dict) else {},
            }
        )

    mem_by_id: dict[int, dict[str, Any]] = {int(m["id"]): m for m in all_memories}
    source_counts_by_mem: dict[int, int] = {}
    for s in all_sources:
        mid = int(s["memory_id"])
        source_counts_by_mem[mid] = source_counts_by_mem.get(mid, 0) + 1

    restored_mem_ids: set[int] = set()
    superseded_after_map: dict[int, int] = {}
    for dec in all_decisions:
        meta = dec.get("metadata") or {}
        if (dec["action"] == "UNDO" or dec["rule_id"] == "MANUAL_UNDO") and meta.get("restored_memory_id") is not None:
            restored_mem_ids.add(int(meta["restored_memory_id"]))
    for m in all_memories:
        if m.get("supersedes_id") is not None:
            superseded_after_map[int(m["supersedes_id"])] = int(m["id"])

    selected_decisions = _filter_decisions(
        all_decisions,
        mem_by_id=mem_by_id,
        filter_kind=norm_filter,
        date_from=date_from,
        date_to=date_to,
        evaluate_all=evaluate_all,
    )

    evaluated_at = now_iso()

    if not selected_decisions:
        empty_reason = (
            "No records have been ingested into MemoryMesh yet. Ingest information or run a demo first, then refresh."
            if not all_decisions
            else "No stored decisions match the selected filter or date range."
        )
        empty_details = {
            key: {"value": None, "numerator": 0, "denominator": 0, "status": "insufficient_data"}
            for key in (
                "conflict_detection_accuracy",
                "resolution_decision_accuracy",
                "historical_preservation",
                "retrieval_accuracy",
                "provenance_availability",
                "confidence_calibration",
            )
        }
        empty_report = {
            "mode": "my_data",
            "mode_label": "My Data Evaluation",
            "data_source": "Live MemoryMesh Database (Read-Only)",
            "evaluated_at": evaluated_at,
            "data_fingerprint": fingerprint,
            "filter_kind": norm_filter,
            "filter_label": FILTER_LABELS.get(norm_filter, norm_filter),
            "evaluate_all": bool(evaluate_all),
            "date_from": _normalize_date_str(date_from) or None,
            "date_to": _normalize_date_str(date_to) or None,
            "empty_state": True,
            "empty_reason": empty_reason,
            "total_stored_decisions": len(all_decisions),
            "cache_hit": False,
            "passed": 0,
            "total": 0,
            "pass_rate": None,
            "passed_steps": 0,
            "total_steps": 0,
            "evaluated_count": 0,
            "verifiable_count": 0,
            "status_counts": {
                "PASS": 0,
                "FAIL": 0,
                "PARTIALLY_VERIFIED": 0,
                "NOT_VERIFIABLE": 0,
                "NOT_APPLICABLE": 0,
            },
            "metrics": {k: None for k in empty_details},
            "metric_details": empty_details,
            "operation_counts": {},
            "scenarios": [],
            "records": [],
            "demo_checks": {},
        }
        with _CACHE_LOCK:
            _EVAL_CACHE[cache_key] = {"fingerprint": fingerprint, "report": copy.deepcopy(empty_report)}
        if is_file_backed:
            _write_disk_cache(cache_key, fingerprint, empty_report)
        return empty_report

    records: list[dict[str, Any]] = []
    operation_counts: dict[str, int] = {}
    for dec in selected_decisions:
        operation_counts[dec["action"]] = operation_counts.get(dec["action"], 0) + 1
        rec = _evaluate_single_record(
            prod_conn=conn,
            dec=dec,
            mem_by_id=mem_by_id,
            all_decisions=all_decisions,
            all_memories=all_memories,
            all_entities=all_entities,
            all_aliases=all_aliases,
            all_sources=all_sources,
            all_deps=all_deps,
            all_conflicts=all_conflicts,
            source_counts_by_mem=source_counts_by_mem,
            restored_mem_ids=restored_mem_ids,
            superseded_after_map=superseded_after_map,
            use_llm=use_llm,
        )
        records.append(rec)

    status_counts = {
        "PASS": sum(1 for r in records if r["verdict"] == "PASS"),
        "FAIL": sum(1 for r in records if r["verdict"] == "FAIL"),
        "PARTIALLY_VERIFIED": sum(1 for r in records if r["verdict"] == "PARTIALLY_VERIFIED"),
        "NOT_VERIFIABLE": sum(1 for r in records if r["verdict"] == "NOT_VERIFIABLE"),
        "NOT_APPLICABLE": sum(1 for r in records if r["verdict"] == "NOT_APPLICABLE"),
    }

    verifiable_records = [
        r for r in records if r["verdict"] in ("PASS", "FAIL", "PARTIALLY_VERIFIED")
    ]
    verifiable_count = len(verifiable_records)
    passed_count = status_counts["PASS"]
    pass_rate = round((passed_count / verifiable_count) * 100.0, 1) if verifiable_count > 0 else None

    # 1. Resolution decision accuracy
    res_num = passed_count
    res_den = verifiable_count
    resolution_acc = round((res_num / res_den) * 100.0, 1) if res_den > 0 else None

    # 2. Conflict detection accuracy
    conflict_recs = [
        r for r in verifiable_records
        if r["expected_outcome"] in ("REPLACE", "MODIFY", "REJECT", "FLAG_CONFLICT")
        or r["actual_outcome"] in ("REPLACE", "MODIFY", "REJECT", "FLAG_CONFLICT")
    ]
    conf_det_den = len(conflict_recs)
    conf_det_num = sum(1 for r in conflict_recs if r["verdict"] == "PASS")
    conflict_det_acc = round((conf_det_num / conf_det_den) * 100.0, 1) if conf_det_den > 0 else None

    # 3. Historical preservation
    hist_recs = [r for r in verifiable_records if r.get("checks", {}).get("historical_checked")]
    hist_den = len(hist_recs)
    hist_num = sum(1 for r in hist_recs if r.get("checks", {}).get("historical_ok"))
    hist_acc = round((hist_num / hist_den) * 100.0, 1) if hist_den > 0 else None

    # 4. Retrieval accuracy (strictly read-only queries over evaluated entities/attributes)
    retrieval_pairs: set[tuple[str, str, str]] = set()
    for r in verifiable_records:
        mid = r.get("memory_id")
        if mid is not None and mid in mem_by_id:
            m = mem_by_id[mid]
            if m["status"] == "current":
                retrieval_pairs.add((str(m["entity_name"]), str(m["attribute"]), str(m["scope"])))
    ret_num = 0
    ret_den = len(retrieval_pairs)
    for ent, attr, scope in sorted(retrieval_pairs):
        live_current = [
            m for m in all_memories
            if m["entity_name"] == ent and m["attribute"] == attr and m["scope"] == scope and m["status"] == "current"
        ]
        found = get_current(conn, ent, attr, scope)
        found_vals = {f["value"] for f in found}
        expected_vals = {m["value"] for m in live_current}
        if expected_vals and expected_vals.issubset(found_vals):
            ret_num += 1
    retrieval_acc = round((ret_num / ret_den) * 100.0, 1) if ret_den > 0 else None

    # 5. Provenance availability
    prov_recs = [r for r in verifiable_records if r.get("checks", {}).get("provenance_checked")]
    prov_den = len(prov_recs)
    prov_num = sum(1 for r in prov_recs if r.get("checks", {}).get("provenance_ok"))
    provenance_acc = round((prov_num / prov_den) * 100.0, 1) if prov_den > 0 else None

    # 6. Confidence calibration
    cal_recs = [r for r in verifiable_records if r.get("checks", {}).get("confidence_checked")]
    cal_den = len(cal_recs)
    cal_num = sum(1 for r in cal_recs if r.get("checks", {}).get("confidence_ok"))
    calibration_acc = round((cal_num / cal_den) * 100.0, 1) if cal_den > 0 else None

    metric_details = {
        "conflict_detection_accuracy": {
            "value": conflict_det_acc,
            "numerator": conf_det_num,
            "denominator": conf_det_den,
            "status": "measured" if conf_det_den > 0 else "insufficient_data",
        },
        "resolution_decision_accuracy": {
            "value": resolution_acc,
            "numerator": res_num,
            "denominator": res_den,
            "status": "measured" if res_den > 0 else "insufficient_data",
        },
        "historical_preservation": {
            "value": hist_acc,
            "numerator": hist_num,
            "denominator": hist_den,
            "status": "measured" if hist_den > 0 else "insufficient_data",
        },
        "retrieval_accuracy": {
            "value": retrieval_acc,
            "numerator": ret_num,
            "denominator": ret_den,
            "status": "measured" if ret_den > 0 else "insufficient_data",
        },
        "provenance_availability": {
            "value": provenance_acc,
            "numerator": prov_num,
            "denominator": prov_den,
            "status": "measured" if prov_den > 0 else "insufficient_data",
        },
        "confidence_calibration": {
            "value": calibration_acc,
            "numerator": cal_num,
            "denominator": cal_den,
            "status": "measured" if cal_den > 0 else "insufficient_data",
        },
    }

    # Display newest records first in UI tables while keeping chronological evaluation order
    ordered_records = list(reversed(records))

    report = {
        "mode": "my_data",
        "mode_label": "My Data Evaluation",
        "data_source": "Live MemoryMesh Database (Read-Only)",
        "evaluated_at": evaluated_at,
        "data_fingerprint": fingerprint,
        "filter_kind": norm_filter,
        "filter_label": FILTER_LABELS.get(norm_filter, norm_filter),
        "evaluate_all": bool(evaluate_all),
        "date_from": _normalize_date_str(date_from) or None,
        "date_to": _normalize_date_str(date_to) or None,
        "empty_state": False,
        "empty_reason": None,
        "total_stored_decisions": len(all_decisions),
        "cache_hit": False,
        "passed": passed_count,
        "total": verifiable_count,
        "pass_rate": pass_rate,
        "passed_steps": passed_count,
        "total_steps": len(ordered_records),
        "evaluated_count": len(ordered_records),
        "verifiable_count": verifiable_count,
        "status_counts": status_counts,
        "metrics": {k: v["value"] for k, v in metric_details.items()},
        "metric_details": metric_details,
        "operation_counts": operation_counts,
        "scenarios": [],
        "records": ordered_records,
        "demo_checks": {
            "total_stored_decisions": len(all_decisions),
            "evaluated_records": len(ordered_records),
            "verifiable_records": verifiable_count,
            "not_verifiable_records": status_counts["NOT_VERIFIABLE"],
        },
    }

    with _CACHE_LOCK:
        _EVAL_CACHE[cache_key] = {"fingerprint": fingerprint, "report": copy.deepcopy(report)}
    if is_file_backed:
        _write_disk_cache(cache_key, fingerprint, report)
    return report


def evaluate_suite(
    mode: str = "regression",
    conn: Optional[sqlite3.Connection] = None,
    *,
    filter_kind: str = "recent",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    evaluate_all: bool = False,
    force_refresh: bool = False,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Unified Evaluation Suite entrypoint supporting 'regression' and 'my_data' modes."""
    norm_mode = (mode or "regression").strip().lower()
    if norm_mode == "my_data":
        if conn is None:
            raise ValueError("A database connection is required for 'my_data' evaluation mode.")
        return run_my_data_evaluation(
            conn,
            filter_kind=filter_kind,
            date_from=date_from,
            date_to=date_to,
            evaluate_all=evaluate_all,
            force_refresh=force_refresh,
            use_llm=use_llm,
        )
    return run_evaluation(conn=None, use_llm=use_llm)
