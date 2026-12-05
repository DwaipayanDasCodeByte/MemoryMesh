"""Temporal reasoning queries: get_current, get_as_of, get_history, and entity timeline."""

import calendar
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from memorymesh._compat import parse_date
from memorymesh.config import normalize_attribute
from memorymesh.entities import find_entity_id

_MONTH_NAMES = (
    "january|february|march|april|may|june|july|august|september|october|november|december|"
    "jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"
)


def _parse_dt(ts: str) -> datetime:
    dt = parse_date(ts)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def parse_as_of_date(conn: sqlite3.Connection, date_str: str) -> datetime:
    """Parse a full date, YYYY-MM, Month YYYY, or month name (like 'March') into a query timestamp."""
    cleaned = date_str.strip()
    if re.fullmatch(rf"(?:{_MONTH_NAMES})", cleaned, re.IGNORECASE):
        row = conn.execute(
            "SELECT valid_from FROM memories ORDER BY valid_from DESC LIMIT 1"
        ).fetchone()
        ref_year = _parse_dt(row["valid_from"]).year if row else datetime.now(timezone.utc).year
        parsed = parse_date(f"{cleaned} 15 {ref_year}")
        return parsed.replace(hour=23, minute=59, second=59)

    ym_match = re.fullmatch(r"(\d{4})-(\d{2})", cleaned)
    if ym_match:
        year, month = int(ym_match.group(1)), int(ym_match.group(2))
        last_day = calendar.monthrange(year, month)[1]
        return datetime(year, month, last_day, 23, 59, 59)

    my_match = re.fullmatch(rf"({_MONTH_NAMES})\s+(\d{{4}})", cleaned, re.IGNORECASE)
    if my_match:
        month_name, year_str = my_match.group(1), my_match.group(2)
        year = int(year_str)
        month = parse_date(f"{month_name} 1 {year}").month
        last_day = calendar.monthrange(year, month)[1]
        return datetime(year, month, last_day, 23, 59, 59)

    dt = _parse_dt(cleaned)
    # If date-only string like "2026-03-15" or "June 10, 2026", treat as end-of-day so facts from that date match
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned) or re.fullmatch(
        rf"(?:{_MONTH_NAMES})\s+\d{{1,2}},?\s+\d{{4}}", cleaned, re.IGNORECASE
    ):
        dt = dt.replace(hour=23, minute=59, second=59)
    return dt


def _attach_decision_reasons(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        dl = conn.execute(
            """
            SELECT action, rule_id, reason
            FROM decision_log
            WHERE memory_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (item["id"],),
        ).fetchone()
        item["decision_action"] = dl["action"] if dl else None
        item["rule_id"] = dl["rule_id"] if dl else None
        item["reason"] = dl["reason"] if dl else ""
        results.append(item)
    return results


def get_current(
    conn: sqlite3.Connection,
    entity: str,
    attribute: Optional[str] = None,
    scope: str = "global",
    include_plans: bool = False,
) -> list[dict[str, Any]]:
    """Return current memories for an entity/attribute with scope fallback to global."""
    entity_id = find_entity_id(conn, entity)
    if entity_id is None:
        return []

    statuses = ("current", "conflict", "plan") if include_plans else ("current", "conflict")
    placeholders = ", ".join("?" for _ in statuses)
    norm_attr = normalize_attribute(attribute) if attribute else None

    scopes_to_try = [scope] if scope == "global" else [scope, "global"]
    for candidate_scope in scopes_to_try:
        if norm_attr:
            rows = conn.execute(
                f"""
                SELECT m.*, e.canonical_name AS entity_name
                FROM memories m
                JOIN entities e ON m.entity_id = e.id
                WHERE m.entity_id = ? AND m.attribute = ? AND m.scope = ?
                  AND m.status IN ({placeholders})
                ORDER BY m.valid_from DESC, m.id DESC
                """,
                (entity_id, norm_attr, candidate_scope, *statuses),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT m.*, e.canonical_name AS entity_name
                FROM memories m
                JOIN entities e ON m.entity_id = e.id
                WHERE m.entity_id = ? AND m.scope = ?
                  AND m.status IN ({placeholders})
                ORDER BY m.attribute ASC, m.valid_from DESC, m.id DESC
                """,
                (entity_id, candidate_scope, *statuses),
            ).fetchall()
        if rows:
            return _attach_decision_reasons(conn, rows)

    return []


def get_as_of(
    conn: sqlite3.Connection,
    entity: str,
    attribute: Optional[str],
    date: str,
    scope: str = "global",
    include_plans: bool = False,
) -> list[dict[str, Any]]:
    """Return memories valid at a specific point in time with scope fallback to global."""
    entity_id = find_entity_id(conn, entity)
    if entity_id is None:
        return []

    target_dt = parse_as_of_date(conn, date)
    statuses = ("current", "historical", "conflict", "plan") if include_plans else ("current", "historical", "conflict")
    placeholders = ", ".join("?" for _ in statuses)
    norm_attr = normalize_attribute(attribute) if attribute else None
    scopes_to_try = [scope] if scope == "global" else [scope, "global"]

    for candidate_scope in scopes_to_try:
        if norm_attr:
            rows = conn.execute(
                f"""
                SELECT m.*, e.canonical_name AS entity_name
                FROM memories m
                JOIN entities e ON m.entity_id = e.id
                WHERE m.entity_id = ? AND m.attribute = ? AND m.scope = ?
                  AND m.status IN ({placeholders})
                ORDER BY m.valid_from DESC, m.id DESC
                """,
                (entity_id, norm_attr, candidate_scope, *statuses),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""
                SELECT m.*, e.canonical_name AS entity_name
                FROM memories m
                JOIN entities e ON m.entity_id = e.id
                WHERE m.entity_id = ? AND m.scope = ?
                  AND m.status IN ({placeholders})
                ORDER BY m.valid_from DESC, m.id DESC
                """,
                (entity_id, candidate_scope, *statuses),
            ).fetchall()

        matched: list[sqlite3.Row] = []
        for row in rows:
            vf = _parse_dt(row["valid_from"])
            vt = _parse_dt(row["valid_to"]) if row["valid_to"] else None
            if vf <= target_dt and (vt is None or target_dt < vt):
                matched.append(row)
        if matched:
            return _attach_decision_reasons(conn, matched)

    return []


def get_history(
    conn: sqlite3.Connection,
    entity: str,
    attribute: str,
    scope: Optional[str] = None,
    include_rejected: bool = False,
    include_plans: bool = True,
) -> list[dict[str, Any]]:
    """Return ordered chronological history including supersedes chain and decision reasons."""
    entity_id = find_entity_id(conn, entity)
    if entity_id is None:
        return []

    norm_attr = normalize_attribute(attribute) or attribute
    excluded = []
    if not include_rejected:
        excluded.append("'rejected'")
    if not include_plans:
        excluded.append("'plan'")
    status_clause = f"AND m.status NOT IN ({', '.join(excluded)})" if excluded else ""

    if scope is not None:
        rows = conn.execute(
            f"""
            SELECT m.*, e.canonical_name AS entity_name
            FROM memories m
            JOIN entities e ON m.entity_id = e.id
            WHERE m.entity_id = ? AND m.attribute = ? AND m.scope = ? {status_clause}
            ORDER BY m.valid_from ASC, m.id ASC
            """,
            (entity_id, norm_attr, scope),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""
            SELECT m.*, e.canonical_name AS entity_name
            FROM memories m
            JOIN entities e ON m.entity_id = e.id
            WHERE m.entity_id = ? AND m.attribute = ? {status_clause}
            ORDER BY m.valid_from ASC, m.id ASC
            """,
            (entity_id, norm_attr),
        ).fetchall()

    return _attach_decision_reasons(conn, rows)


def timeline(
    conn: sqlite3.Connection,
    entity: str,
    include_rejected: bool = False,
) -> list[dict[str, Any]]:
    """Return all attributes and historical/current records for an entity."""
    entity_id = find_entity_id(conn, entity)
    if entity_id is None:
        return []

    status_clause = "" if include_rejected else "AND m.status != 'rejected'"
    rows = conn.execute(
        f"""
        SELECT m.*, e.canonical_name AS entity_name
        FROM memories m
        JOIN entities e ON m.entity_id = e.id
        WHERE m.entity_id = ? {status_clause}
        ORDER BY m.attribute ASC, m.valid_from ASC, m.id ASC
        """,
        (entity_id,),
    ).fetchall()
    return _attach_decision_reasons(conn, rows)
