"""Comprehensive tests for Deployment Log standard application log support and edge cases."""

import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.adapters import from_log_line, parse_log_lines
from memorymesh.db import get_connection, init_db, verify_database_integrity
from memorymesh.extractor import extract_rules
from memorymesh.models import Fact
from memorymesh.pipeline import ingest
from memorymesh.temporal import get_current, get_history


@pytest.fixture
def conn(tmp_path: Path):
    c = get_connection(str(tmp_path / "deploy_logs_test.db"))
    init_db(c)
    yield c
    c.close()


def test_01_sequential_migrations_and_timestamp_preservation(conn) -> None:
    d1 = ingest(
        conn,
        "2026-01-10 09:00:00 INFO Server-A uses Python 3.10",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert len(d1) == 1
    assert d1[0].action == "ADD"
    assert d1[0].extractor == "rules"
    assert "Timestamp taken from log line" in d1[0].reason

    d2 = ingest(
        conn,
        "2026-06-10 14:20:00 INFO Server-A migrated Python from 3.10 to 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert len(d2) == 1
    assert d2[0].action == "REPLACE"
    assert d2[0].previous_value == "3.10"
    assert d2[0].warnings == []

    # HH:MM timestamp without seconds + 'upgraded Python from ...'
    d3 = ingest(
        conn,
        "2026-12-04 10:30 INFO Server-A upgraded Python from 3.12 to 3.13",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert len(d3) == 1
    assert d3[0].action == "REPLACE"

    hist = get_history(conn, "Server-A", "python_version")
    assert [h["value"] for h in hist] == ["3.10", "3.12", "3.13"]
    assert hist[0]["valid_from"] == "2026-01-10T09:00:00"
    assert hist[0]["valid_to"] == "2026-06-10T14:20:00"
    assert hist[1]["valid_to"] == "2026-12-04T10:30:00"
    assert hist[2]["status"] == "current" and hist[2]["valid_to"] is None

    # 'now uses' must not leak 'now' into entity name; unhardcoded versioned framework -> *_version
    d_now = ingest(
        conn,
        "2026-12-04 11:00:00 INFO Server-A now uses Python 3.14",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert d_now[0].extracted_fact["entity"] == "Server-A"
    assert get_current(conn, "Server-A", "python_version")[0]["value"] == "3.14"

    d_react = ingest(
        conn,
        "2026-12-04 11:05:00 INFO Web-Portal uses React 19",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert d_react[0].action == "ADD"
    assert get_current(conn, "Web-Portal", "react_version")[0]["value"] == "19"


def test_02_old_value_mismatch_and_missing_prior_memory(conn) -> None:
    ingest(
        conn,
        "2026-01-10 09:00:00 INFO Server-A uses Python 3.10",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )

    # Mismatched old value (3.9 vs stored 3.10) -> still REPLACE to 3.12, plus warning
    mismatch = ingest(
        conn,
        "2026-06-10 14:20:00 INFO Server-A migrated Python from 3.9 to 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert mismatch[0].action == "REPLACE"
    assert any("Log states old value 3.9, but memory had 3.10" in w for w in mismatch[0].warnings)
    assert get_current(conn, "Server-A", "python_version")[0]["value"] == "3.12"

    # Matching old value (3.12 == stored 3.12) -> no mismatch warning
    matched = ingest(
        conn,
        "2026-09-01 08:00:00 INFO Server-A migrated Python from 3.12 to 3.13",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert matched[0].action == "REPLACE"
    assert matched[0].warnings == []

    # No prior memory -> ADD 3.12, no warning, no backfill of 3.10
    fresh = ingest(
        conn,
        "2026-06-10 14:20:00 INFO Fresh-API migrated Python from 3.10 to 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert fresh[0].action == "ADD"
    assert fresh[0].warnings == []
    assert [h["value"] for h in get_history(conn, "Fresh-API", "python_version")] == ["3.12"]


def test_03_failure_events_never_modify_state(conn) -> None:
    ingest(
        conn,
        "2026-01-10 09:00:00 INFO Orders-DB uses PostgreSQL 14",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )

    for line in (
        "2026-07-01 12:00:00 ERROR Orders-DB failed to upgrade PostgreSQL from 14 to 16",
        "2026-07-01 12:05:00 CRITICAL Orders-DB upgrade to PostgreSQL 16 aborted; rolled back",
        "2026-07-01 12:10:00 WARN Orders-DB migration to PostgreSQL 16 failed",
    ):
        res = ingest(conn, line, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)
        assert res[0].action == "REJECT"
        assert res[0].rule_id == "R0"
        assert "No fact: failure event" in res[0].reason

    cur = get_current(conn, "Orders-DB", "postgres_version")
    assert len(cur) == 1 and cur[0]["value"] == "14"


def test_04_noise_messages_rejected_cleanly(conn) -> None:
    noise_lines = "\n".join(
        [
            "2026-12-04 10:00:00 INFO Health check passed",
            "2026-12-04 10:01:00 INFO Connection pool size 10",
            "2026-12-04 10:02:00 INFO User login successful",
            "2026-12-04 10:03:00 INFO SELECT * FROM users WHERE id=1",
        ]
    )
    decisions = ingest(conn, noise_lines, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)
    assert len(decisions) == 4
    for dec in decisions:
        assert dec.action == "REJECT"
        assert dec.rule_id == "R0"
        assert "No fact in log message" in dec.reason

    assert conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0


def test_05_log_levels_confidence_and_debug_toggle(conn, monkeypatch) -> None:
    info_dec = ingest(
        conn,
        "2026-12-04 10:00:00 INFO Node-Info uses Python 3.11",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    warn_dec = ingest(
        conn,
        "2026-12-04 10:00:00 WARN Node-Warn uses Python 3.11",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    warning_dec = ingest(
        conn,
        "2026-12-04 10:00:00 warning Node-Warning uses Python 3.11",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]

    assert info_dec.extracted_fact["confidence"] == pytest.approx(0.95)
    assert warn_dec.extracted_fact["confidence"] == pytest.approx(0.85)
    assert warning_dec.extracted_fact["confidence"] == pytest.approx(0.85)

    # Source trust remains unchanged for deploy_log (0.9)
    trust_row = conn.execute("SELECT source_trust FROM memories WHERE id = ?", (warn_dec.memory_id,)).fetchone()
    assert trust_row["source_trust"] == pytest.approx(0.9)

    # DEBUG skipped when LOG_INCLUDE_DEBUG=false (default)
    monkeypatch.setenv("LOG_INCLUDE_DEBUG", "false")
    dbg_skip = ingest(
        conn,
        "2026-12-04 10:05:00 DEBUG Node-Debug uses Python 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    assert dbg_skip.action == "REJECT"
    assert dbg_skip.rule_id == "R0"
    assert "Skipped DEBUG" in dbg_skip.reason
    assert get_current(conn, "Node-Debug", "python_version") == []

    # DEBUG processed when LOG_INCLUDE_DEBUG=true
    monkeypatch.setenv("LOG_INCLUDE_DEBUG", "true")
    dbg_incl = ingest(
        conn,
        "2026-12-04 10:06:00 DEBUG Node-Debug uses Python 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    assert dbg_incl.action == "ADD"
    assert get_current(conn, "Node-Debug", "python_version")[0]["value"] == "3.12"


def test_06_entity_alias_resolution_across_formats(conn) -> None:
    d1 = ingest(
        conn,
        "2026-01-10 09:00:00 INFO Server-A uses Python 3.10",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    d2 = ingest(
        conn,
        "2026-06-10 10:00:00 INFO server_a migrated Python from 3.10 to 3.11",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    d3 = ingest(
        conn,
        "2026-12-04 10:30:00 INFO Server A upgraded to Python 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]

    assert d1.action == "ADD"
    assert d2.action == "REPLACE"
    assert d3.action == "REPLACE"
    assert conn.execute("SELECT COUNT(*) FROM entities WHERE merged_into IS NULL").fetchone()[0] == 1
    assert get_current(conn, "Server-A", "python_version")[0]["value"] == "3.12"


def test_07_out_of_order_logs_respect_bitemporal_rules(conn) -> None:
    ingest(
        conn,
        "2026-01-10 09:00:00 INFO Server-A uses Python 3.10",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    ingest(
        conn,
        "2026-06-10 14:20:00 INFO Server-A migrated Python from 3.10 to 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )

    # Older log before earliest -> R4 REJECT, current remains 3.12
    stale = ingest(
        conn,
        "2025-12-01 09:00:00 INFO Server-A uses Python 3.9",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    assert stale.action == "REJECT"
    assert stale.rule_id in ("R4", "R10")
    assert get_current(conn, "Server-A", "python_version")[0]["value"] == "3.12"

    # Historical backfill strictly between 2026-01-10 and 2026-06-10 -> R4 backfill, current still 3.12
    backfill = ingest(
        conn,
        "2026-03-15 10:00:00 INFO Server-A uses Python 3.11",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    assert backfill.action == "ADD"
    assert backfill.rule_id == "R4"
    assert get_current(conn, "Server-A", "python_version")[0]["value"] == "3.12"


def test_08_same_timestamp_conflict_flagged(conn) -> None:
    ingest(
        conn,
        "2026-12-04 10:30:00 INFO Auth-Service uses Node.js 18",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    conflict = ingest(
        conn,
        "2026-12-04 10:30:00 INFO Auth-Service uses Node.js 20",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    assert conflict.action == "FLAG_CONFLICT"
    assert conn.execute("SELECT COUNT(*) FROM conflicts WHERE status = 'open'").fetchone()[0] == 1


def test_09_idempotency_single_and_multiline(conn) -> None:
    batch = "\n".join(
        [
            "2026-12-04 10:30:00 INFO Server-A uses Python 3.12",
            "2026-12-04 10:31:00 INFO Health check passed",
        ]
    )
    r1 = ingest(conn, batch, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)
    ent_count_1 = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    mem_count_1 = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    r2 = ingest(conn, batch, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)
    ent_count_2 = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    mem_count_2 = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    assert len(r1) == len(r2) == 2
    assert r2[0].reason.startswith("[Idempotent replay]")
    assert r2[1].reason.startswith("[Idempotent replay]")
    assert ent_count_1 == ent_count_2 == 1
    assert mem_count_1 == mem_count_2 == 1


def test_10_validation_errors_and_length_limits(conn, monkeypatch) -> None:
    cases = [
        ("2026-02-30 10:00:00 INFO Server-A uses Python 3.12", "Invalid date"),
        ("2026-12-04 25:61:00 INFO Server-A uses Python 3.12", "Invalid time"),
        ("INFO Server-A uses Python 3.12", "Missing timestamp"),
        ("2026-12-04 10:30:00 INFO   ", "Empty message"),
    ]
    for raw, expected_substr in cases:
        dec = ingest(conn, raw, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)[0]
        assert dec.action == "REJECT"
        assert dec.rule_id == "INPUT_ERROR"
        assert "Line 1:" in dec.reason
        assert expected_substr in dec.reason

    monkeypatch.setenv("LOG_MAX_LINE_LENGTH", "64")
    long_line = "2026-12-04 10:30:00 INFO " + ("X" * 80)
    too_long = ingest(conn, long_line, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)[0]
    assert too_long.action == "REJECT"
    assert too_long.rule_id == "INPUT_ERROR"
    assert "exceeds maximum length" in too_long.reason

    # SQL-injection-like string never crashes or creates junk entities
    sqli = ingest(
        conn,
        "2026-12-04 10:30:00 INFO DROP TABLE memories; --",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )[0]
    assert sqli.action == "REJECT"
    assert sqli.rule_id == "R0"
    assert verify_database_integrity(conn)["ok"] is True


def test_11_mixed_multiline_batch_partial_success_and_summary(conn) -> None:
    mixed = "\n".join(
        [
            "2026-12-04 10:00:00 INFO Service-One uses Python 3.12",
            "2026-12-04 10:05:00 INFO Health check passed",
            "2026-02-30 10:10:00 INFO Bad-Date uses Python 3.12",
            "2026-12-04 10:15:00 INFO Service-Two uses Node.js 22",
        ]
    )
    decisions = ingest(conn, mixed, "deploy_log", "2026-12-05T00:00:00", input_type="log", use_llm=False)
    assert len(decisions) == 4
    assert decisions[0].action == "ADD"
    assert decisions[1].action == "REJECT" and decisions[1].rule_id == "R0"
    assert decisions[2].action == "REJECT" and decisions[2].rule_id == "INPUT_ERROR" and "Line 3:" in decisions[2].reason
    assert decisions[3].action == "ADD"

    counts = decisions[0].metadata["log_summary_counts"]
    assert counts["total_lines"] == 4
    assert counts["stored"] == 2
    assert counts["no_fact"] == 1
    assert counts["errors"] == 1
    assert get_current(conn, "Service-One", "python_version")[0]["value"] == "3.12"
    assert get_current(conn, "Service-Two", "node_version")[0]["value"] == "22"


def test_12_legacy_format_and_llm_message_only_guard(conn, monkeypatch) -> None:
    # Legacy format preserved
    legacy = ingest(
        conn,
        "2026-06-10 deploy billing-server python=3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=False,
    )
    assert legacy[0].action == "ADD"
    assert legacy[0].extractor == "rules"
    cur = get_current(conn, "billing-server", "python_version")
    assert len(cur) == 1 and cur[0]["value"] == "3.12" and cur[0]["valid_from"] == "2026-06-10"

    # Gemini fallback guard: rules match must NOT call Gemini; unmatched message calls Gemini with message ONLY
    llm_calls: list[dict[str, str]] = []

    def fake_gemini(text: str, ingest_timestamp=None, source=None, client=None):
        llm_calls.append({"text": text, "ts": str(ingest_timestamp), "source": str(source)})
        return [
            Fact(
                entity="Billing-Worker",
                entity_type="service",
                attribute="owner",
                value="Platform Team",
                scope="global",
                timestamp=ingest_timestamp,
                confidence=0.88,
                source=source,
                raw_text=text,
                extractor="llm",
            )
        ]

    monkeypatch.setattr("memorymesh.extractor.is_gemini_active", lambda: True)
    monkeypatch.setattr("memorymesh.extractor.extract_with_gemini", fake_gemini)

    # Rules handle standard migration -> Gemini NOT called, extractor is 'rules'
    r_rules = ingest(
        conn,
        "2026-12-04 10:30:00 INFO API-Service migrated Python from 3.10 to 3.12",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=True,
    )
    assert r_rules[0].extractor == "rules"
    assert llm_calls == []

    # Unmatched prose message with use_llm=True -> Gemini receives ONLY message (no timestamp/level)
    r_llm = ingest(
        conn,
        "2026-12-04 10:45:00 WARN Billing-Worker ownership handed over to Platform Team",
        "deploy_log",
        "2026-12-05T00:00:00",
        input_type="log",
        use_llm=True,
    )
    assert len(llm_calls) == 1
    assert llm_calls[0]["text"] == "Billing-Worker ownership handed over to Platform Team"
    assert "2026-12-04" not in llm_calls[0]["text"]
    assert "WARN" not in llm_calls[0]["text"]
    assert r_llm[0].action == "ADD"
    assert r_llm[0].extractor == "llm"
    assert r_llm[0].extracted_fact["confidence"] == pytest.approx(0.78)
    assert get_current(conn, "Billing-Worker", "owner")[0]["value"] == "Platform Team"
