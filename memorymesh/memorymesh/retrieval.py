"""Context-aware retrieval and natural-language question answering."""

import difflib
import re
import sqlite3
from datetime import datetime
from typing import Any, Optional

from memorymesh._compat import parse_date
from memorymesh.config import ATTRIBUTE_REGISTRY, normalize_attribute
from memorymesh.db import get_all_entities, get_memory_by_id, get_memory_sources
from memorymesh.entities import find_entity_id, normalize_entity_name
from memorymesh.graph import impact_of_change
from memorymesh.temporal import get_as_of, get_current, get_history

_SOURCE_LABELS: dict[str, str] = {
    "config_file": "Configuration File",
    "deploy_log": "Deploy Log",
    "architecture_doc": "Architecture Document",
    "engineer_note": "Engineer Note",
    "meeting_notes": "Meeting Notes",
    "chat_message": "Chat Message",
    "manual_override": "Manual Override",
}

_ATTRIBUTE_LABELS: dict[str, str] = {
    "python_version": "Python",
    "node_version": "Node.js",
    "postgres_version": "PostgreSQL",
    "os": "Operating System",
    "location": "Location",
    "job": "Role",
    "status": "Status",
    "owner": "Owner",
    "preference": "Preference",
    "installed_package": "Installed Package",
    "open_port": "Open Port",
    "depends_on": "Dependency",
}


def _human_source(source: Optional[str]) -> str:
    if not source:
        return "Verified Record"
    return _SOURCE_LABELS.get(source, source.replace("_", " ").title())


def _human_attribute(attr: Optional[str]) -> str:
    if not attr:
        return "Attribute"
    return _ATTRIBUTE_LABELS.get(attr, attr.replace("_", " ").title())


def _human_value(attr: Optional[str], value: str) -> str:
    if attr in ("python_version", "node_version", "postgres_version"):
        label = _human_attribute(attr)
        if label.lower() not in value.lower():
            return f"{label} {value}"
    return value


def _human_date(ts: Optional[str]) -> str:
    if not ts:
        return "Unknown date"
    try:
        dt: datetime = parse_date(ts)
        return dt.strftime("%B %d, %Y")
    except Exception:  # noqa: BLE001
        return ts


def query_memory(
    conn: sqlite3.Connection,
    entity: str,
    attribute: Optional[str] = None,
    scope: str = "global",
    as_of: Optional[str] = None,
    include_plans: bool = False,
) -> list[dict[str, Any]]:
    """Retrieve scoped current or point-in-time memories with fallback to global."""
    if as_of:
        return get_as_of(
            conn,
            entity=entity,
            attribute=attribute,
            date=as_of,
            scope=scope,
            include_plans=include_plans,
        )
    return get_current(
        conn,
        entity=entity,
        attribute=attribute,
        scope=scope,
        include_plans=include_plans,
    )


_EXTRA_ATTRIBUTE_SYNONYMS: list[tuple[str, str]] = [
    ("open_ports", "open_port"),
    ("open_port", "open_port"),
    ("ports", "open_port"),
    ("installed_packages", "installed_package"),
    ("packages", "installed_package"),
    ("libraries", "installed_package"),
    ("preferences", "preference"),
    ("dependencies", "depends_on"),
    ("dependency", "depends_on"),
    ("depend on", "depends_on"),
    ("depends on", "depends_on"),
    ("rely on", "depends_on"),
    ("relies on", "depends_on"),
    ("owns", "owner"),
    ("owned by", "owner"),
    ("lives in", "location"),
    ("live in", "location"),
    ("live", "location"),
    ("lives", "location"),
    ("located", "location"),
    ("based in", "location"),
    ("work as", "job"),
    ("works as", "job"),
]

_QUESTION_DATE_RE = re.compile(
    r"\b(?:in|on|as of|during|at)\s+("
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)"
    r"(?:\s+\d{1,2},?(?:\s+\d{4})?|\s+\d{4})?"
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{4}-\d{2}"
    r")\b",
    re.IGNORECASE,
)


def _normalize_scope_label(raw_scope: Optional[str], fallback: str = "global") -> str:
    cleaned = (raw_scope or fallback or "global").strip().lower()
    if cleaned == "production":
        return "prod"
    if cleaned == "development":
        return "dev"
    return cleaned or "global"


def _clean_question_for_entity_match(question: str) -> str:
    cleaned = re.sub(r"['’]s\b", "", question)
    cleaned = re.sub(r"[?!.,:;()\"'“”]+", " ", cleaned)
    return normalize_entity_name(cleaned)


def _detect_entity_in_question(conn: sqlite3.Connection, question: str) -> Optional[str]:
    q_norm = _clean_question_for_entity_match(question)
    if not q_norm:
        return None

    candidates: list[tuple[str, str]] = []
    for ent in get_all_entities(conn):
        canonical = ent["canonical_name"]
        cand = normalize_entity_name(canonical)
        if cand:
            candidates.append((cand, canonical))
        for alias in (ent.get("aliases") or "").split(","):
            alias_norm = normalize_entity_name(alias)
            if alias_norm:
                candidates.append((alias_norm, canonical))

    # Longest normalized phrase first so 'Report Service' beats 'Service', etc.
    candidates.sort(key=lambda pair: (len(pair[0]), len(pair[1])), reverse=True)
    for cand_norm, canonical in candidates:
        if re.search(rf"(?<!\w){re.escape(cand_norm)}(?!\w)", q_norm):
            return canonical

    # Conservative fuzzy fallback for multi-character names (e.g., slight typo/pluralization)
    q_tokens = q_norm.split()
    best_match: Optional[str] = None
    best_score = 0.0
    for cand_norm, canonical in candidates:
        if len(cand_norm) < 5:
            continue
        win_len = len(cand_norm.split())
        if win_len > len(q_tokens):
            continue
        for i in range(len(q_tokens) - win_len + 1):
            window = " ".join(q_tokens[i : i + win_len])
            score = difflib.SequenceMatcher(None, cand_norm, window).ratio()
            if score >= 0.88 and score > best_score:
                best_score = score
                best_match = canonical
    return best_match


def _detect_attribute_in_question(
    question: str,
    conn: Optional[sqlite3.Connection] = None,
    entity: Optional[str] = None,
) -> Optional[str]:
    q_low = question.lower()

    # Build ordered (phrase, canonical_attribute) pairs longest-first with word boundaries
    phrase_pairs: list[tuple[str, str]] = []
    for canonical, spec in ATTRIBUTE_REGISTRY.items():
        phrase_pairs.append((canonical, canonical))
        phrase_pairs.append((canonical.replace("_", " "), canonical))
        for syn in spec["synonyms"]:
            phrase_pairs.append((syn.lower(), canonical))
    phrase_pairs.extend(_EXTRA_ATTRIBUTE_SYNONYMS)

    # Include dynamic stored attributes (e.g., react_version, region, redis_version)
    if conn is not None:
        if entity:
            eid = find_entity_id(conn, entity)
            rows = (
                conn.execute("SELECT DISTINCT attribute FROM memories WHERE entity_id = ?", (eid,)).fetchall()
                if eid is not None
                else []
            )
        else:
            rows = conn.execute("SELECT DISTINCT attribute FROM memories").fetchall()
        for r in rows:
            attr = str(r["attribute"])
            if attr in ATTRIBUTE_REGISTRY:
                continue
            phrase_pairs.append((attr.lower(), attr))
            phrase_pairs.append((attr.replace("_", " ").lower(), attr))
            if attr.endswith("_version"):
                stem = attr[:-8].replace("_", " ").lower()
                if len(stem) >= 2:
                    phrase_pairs.append((stem, attr))

    phrase_pairs.sort(key=lambda pair: len(pair[0]), reverse=True)
    for phrase, canonical in phrase_pairs:
        if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", q_low):
            return canonical

    if re.search(r"\bwhere\b", q_low):
        return "location"

    if re.search(r"\b(run|runs|running|version)\b", q_low):
        return None
    return None


def _detect_scope_in_question(question: str, default_scope: str) -> str:
    m = re.search(r"\b(prod|production|staging|dev|development|global)\b", question, re.IGNORECASE)
    if not m:
        return _normalize_scope_label(default_scope)
    return _normalize_scope_label(m.group(1), fallback=default_scope)


def _is_downstream_impact_question(q_low: str) -> bool:
    if re.search(r"\b(break|breaks|impact|impacts|impacted|affect|affects|affected|downstream|dependents)\b", q_low):
        return True
    if re.search(r"\bwhat\s+happens\s+if\b", q_low):
        return True
    # "What depends on Server A?" / "Which services rely on Server A?" -> downstream dependents
    if re.search(
        r"\b(?:what|who|which(?:\s+[a-z0-9_-]+){0,3})\s+(?:else\s+)?(?:depends?|relies?)\s+on\b",
        q_low,
    ):
        return True
    return False


def _is_upstream_dependency_question(q_low: str) -> bool:
    return bool(
        re.search(r"\b(?:dependencies|dependency)\b", q_low)
        or re.search(r"\b(?:depend|depends|rely|relies)\s+on\b", q_low)
    )


def _parse_question_rules(conn: sqlite3.Connection, question: str, default_scope: str) -> dict[str, Any]:
    q_low = question.lower()
    entity = _detect_entity_in_question(conn, question)
    attribute = _detect_attribute_in_question(question, conn=conn, entity=entity)
    scope = _detect_scope_in_question(question, default_scope)
    include_plans = bool(re.search(r"\b(plan|planned|might|considering|future)\b", q_low))

    if _is_downstream_impact_question(q_low):
        return {
            "intent": "impact",
            "entity": entity,
            "attribute": attribute,
            "scope": scope,
            "date": None,
            "include_plans": include_plans,
        }

    if _is_upstream_dependency_question(q_low):
        return {
            "intent": "current",
            "entity": entity,
            "attribute": "depends_on",
            "scope": scope,
            "date": None,
            "include_plans": include_plans,
        }

    if re.search(r"\b(history|timeline|evolution|changed|over time|previous|previously)\b", q_low):
        return {
            "intent": "history",
            "entity": entity,
            "attribute": attribute,
            "scope": scope,
            "date": None,
            "include_plans": include_plans,
        }

    date_match = _QUESTION_DATE_RE.search(question)
    if date_match:
        return {
            "intent": "as_of",
            "entity": entity,
            "attribute": attribute,
            "scope": scope,
            "date": date_match.group(1),
            "include_plans": include_plans,
        }

    return {
        "intent": "current",
        "entity": entity,
        "attribute": attribute,
        "scope": scope,
        "date": None,
        "include_plans": include_plans,
    }


def _find_previous_value(conn: sqlite3.Connection, row: dict[str, Any]) -> Optional[str]:
    supersedes_id = row.get("supersedes_id")
    if supersedes_id:
        prev = get_memory_by_id(conn, int(supersedes_id))
        if prev is not None:
            return prev.value
    entity_name = row.get("entity_name")
    attr = row.get("attribute")
    if entity_name and attr:
        hist = get_history(conn, entity_name, attr, include_rejected=False, include_plans=False)
        for idx, item in enumerate(hist):
            if item.get("id") == row.get("id") and idx > 0:
                return str(hist[idx - 1]["value"])
    return None


def _format_answer_items(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    formatted: list[dict[str, Any]] = []
    for r in rows:
        mem_id = r.get("id")
        sources = get_memory_sources(conn, int(mem_id)) if mem_id is not None else []
        formatted.append(
            {
                "entity": r.get("entity_name"),
                "attribute": r.get("attribute"),
                "attribute_label": _human_attribute(r.get("attribute")),
                "value": r["value"],
                "display_value": _human_value(r.get("attribute"), r["value"]),
                "scope": r["scope"],
                "status": r["status"],
                "source": r["source"],
                "source_label": _human_source(r["source"]),
                "source_count": len(sources) if sources else 1,
                "source_trust": r["source_trust"],
                "confidence": r["confidence"],
                "system_confidence": r.get("system_confidence"),
                "asserted_by": r.get("asserted_by"),
                "valid_from": r["valid_from"],
                "valid_to": r["valid_to"],
                "recorded_at": r.get("recorded_at"),
                "previous_value": _find_previous_value(conn, r),
                "extractor": r["extractor"],
                "reason": r.get("reason", ""),
            }
        )
    return formatted


def _parse_question_with_gemini(
    conn: sqlite3.Connection,
    question: str,
    default_scope: str,
) -> Optional[dict[str, Any]]:
    """Optionally parse natural-language question into query parameters using Gemini."""
    import json
    import os

    from google import genai
    from google.genai import types

    from memorymesh.config import GEMINI_MODEL
    from memorymesh.extractor import is_gemini_active

    if not is_gemini_active():
        return None

    entities = [e["canonical_name"] for e in get_all_entities(conn)]
    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY", ""))
    prompt = (
        "Parse this memory question into JSON with keys: "
        "intent (one of: current, as_of, history, impact), "
        "entity (best match from known entities or null), "
        "attribute (canonical snake_case or null), "
        "scope (global, prod, staging), "
        "date (string or null), include_plans (boolean).\n"
        f"Known entities: {entities}\n"
        f"Default scope: {default_scope}\n"
        f"Question: {question}"
    )
    resp = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    parsed = json.loads((resp.text or "{}").strip())
    return parsed if isinstance(parsed, dict) else None


def _reverse_lookup_by_attribute_or_value(
    conn: sqlite3.Connection,
    question: str,
    attribute: Optional[str],
    q_scope: str,
    want_plans: bool,
    explicit_scope: bool = False,
) -> list[dict[str, Any]]:
    """Find matching active memories across entities when no subject entity is named."""
    statuses = ("current", "conflict", "plan") if want_plans else ("current", "conflict")
    placeholders = ", ".join("?" for _ in statuses)
    q_clean = re.sub(r"[?!,;:\"'()]+|\.(?=\s|$)", " ", question.lower())

    def _fetch_scope(scope_filter: Optional[str]) -> list[dict[str, Any]]:
        params: list[Any] = []
        where_parts = [f"m.status IN ({placeholders})", "e.merged_into IS NULL"]
        params.extend(statuses)
        if attribute:
            where_parts.append("m.attribute = ?")
            params.append(attribute)
        if scope_filter is not None:
            where_parts.append("m.scope = ?")
            params.append(scope_filter)
        rows = conn.execute(
            f"""
            SELECT m.*, e.canonical_name AS entity_name
            FROM memories m
            JOIN entities e ON m.entity_id = e.id
            WHERE {' AND '.join(where_parts)}
            ORDER BY CASE WHEN m.scope = 'global' THEN 0 ELSE 1 END,
                     e.canonical_name ASC, m.valid_from DESC, m.id DESC
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    if q_scope == "global":
        candidate_batches = [_fetch_scope("global")] if explicit_scope else [_fetch_scope(None)]
    else:
        candidate_batches = [_fetch_scope(q_scope), _fetch_scope("global")]

    has_numeric_target = bool(re.search(r"\b\d+(?:\.\d+)*\b", q_clean))
    for row_dicts in candidate_batches:
        if not row_dicts:
            continue
        value_matched = []
        for r in row_dicts:
            candidates_val = {
                str(r.get("value_normalized") or "").strip().lower(),
                str(r.get("value") or "").strip().lower(),
            }
            if any(
                len(val) >= 2 and re.search(rf"(?<!\w){re.escape(val)}(?!\w)", q_clean)
                for val in candidates_val
            ):
                value_matched.append(r)
        if value_matched:
            return value_matched
        if attribute and not has_numeric_target:
            return row_dicts
    return []


def answer(
    conn: sqlite3.Connection,
    question: str,
    scope: str = "global",
    include_plans: bool = False,
    parsed_override: Optional[dict[str, Any]] = None,
    use_llm: bool = False,
) -> dict[str, Any]:
    """Answer a natural-language memory question with full provenance and conflict handling."""
    parsed = parsed_override
    if parsed is None and use_llm:
        try:
            parsed = _parse_question_with_gemini(conn, question, scope)
        except Exception:  # noqa: BLE001
            parsed = None
    if parsed is None:
        parsed = _parse_question_rules(conn, question, scope)

    raw_intent = str(parsed.get("intent") or "current").strip().lower()
    if raw_intent in ("dependencies", "dependency") and not _is_downstream_impact_question(question.lower()):
        intent = "current"
        if not parsed.get("attribute"):
            parsed["attribute"] = "depends_on"
    else:
        intent = raw_intent

    entity = parsed.get("entity")
    if entity:
        eid = find_entity_id(conn, str(entity))
        if eid is not None:
            ent_row = conn.execute("SELECT canonical_name FROM entities WHERE id = ?", (eid,)).fetchone()
            if ent_row is not None:
                entity = str(ent_row["canonical_name"])

    attribute = normalize_attribute(parsed.get("attribute")) if parsed.get("attribute") else None
    q_scope = _normalize_scope_label(parsed.get("scope"), fallback=scope)
    date_val = parsed.get("date")
    want_plans = bool(include_plans or parsed.get("include_plans"))

    if not entity:
        explicit_scope = bool(
            re.search(r"\b(prod|production|staging|dev|development|global)\b", question, re.IGNORECASE)
        )
        reverse_rows = _reverse_lookup_by_attribute_or_value(
            conn,
            question=question,
            attribute=attribute,
            q_scope=q_scope,
            want_plans=want_plans,
            explicit_scope=explicit_scope,
        )
        if reverse_rows:
            formatted_rev = _format_answer_items(conn, reverse_rows)
            preview = ", ".join(
                f"{item['entity']} ({item['display_value']})" for item in formatted_rev[:6]
            )
            if len(formatted_rev) > 6:
                preview += f", +{len(formatted_rev) - 6} more"
            return {
                "intent": "lookup",
                "entity": None,
                "attribute": attribute,
                "status": "ok",
                "summary": f"Found {len(formatted_rev)} matching record(s): {preview}",
                "narrative": f"Found {len(formatted_rev)} matching memory record(s): {preview}.",
                "answers": formatted_rev,
                "dependents": [],
            }
        msg = "Not enough verified information is available in memory to identify the subject of your question."
        return {
            "intent": intent,
            "status": "not_found",
            "summary": msg,
            "narrative": msg,
            "answers": [],
            "dependents": [],
        }

    if intent == "impact":
        dependents = impact_of_change(conn, entity)
        summary = (
            f"Changing {entity} may impact: {', '.join(dependents)}"
            if dependents
            else f"No downstream components currently depend on {entity}."
        )
        narrative = (
            f"Updating {entity} may affect {len(dependents)} downstream system"
            f"{'s' if len(dependents) != 1 else ''}: {', '.join(dependents)}."
            if dependents
            else f"No downstream applications or services currently depend on {entity}."
        )
        return {
            "intent": "impact",
            "entity": entity,
            "status": "ok",
            "summary": summary,
            "narrative": narrative,
            "answers": [],
            "dependents": dependents,
        }

    if intent == "history":
        if attribute:
            rows = get_history(conn, entity, attribute, include_rejected=False, include_plans=want_plans)
        else:
            from memorymesh.temporal import _parse_dt, timeline

            rows = [
                r for r in timeline(conn, entity, include_rejected=False)
                if want_plans or r["status"] != "plan"
            ]
            rows.sort(key=lambda r: (_parse_dt(r["valid_from"]), int(r.get("id") or 0)))
        formatted = _format_answer_items(conn, rows)
        if not formatted:
            empty_msg = f"No historical records are stored for {entity} yet."
            return {
                "intent": "history",
                "entity": entity,
                "attribute": attribute,
                "status": "not_found",
                "summary": empty_msg,
                "narrative": empty_msg,
                "answers": [],
                "dependents": [],
            }
        first = formatted[0]
        latest = formatted[-1]
        narrative = (
            f"{entity} has {len(formatted)} recorded change"
            f"{'s' if len(formatted) != 1 else ''}. "
            f"Earliest recorded value was {first['display_value']} ({_human_date(first['valid_from'])}), "
            f"and the latest state is {latest['display_value']} ({_human_date(latest['valid_from'])})."
        )
        return {
            "intent": "history",
            "entity": entity,
            "attribute": attribute,
            "status": "ok",
            "summary": f"Found {len(formatted)} historical/current record(s) for {entity}.",
            "narrative": narrative,
            "answers": formatted,
            "dependents": [],
        }

    if intent == "as_of" and date_val:
        try:
            rows = get_as_of(conn, entity, attribute, date=date_val, scope=q_scope, include_plans=want_plans)
        except (ValueError, TypeError):
            rows = []
    else:
        rows = get_current(conn, entity, attribute, scope=q_scope, include_plans=want_plans)

    formatted = _format_answer_items(conn, rows)
    if not formatted:
        empty_msg = (
            f"Not enough verified information is available for {entity}"
            + (f" as of {date_val}." if date_val else " in the selected environment.")
        )
        return {
            "intent": intent,
            "entity": entity,
            "attribute": attribute,
            "status": "not_found",
            "summary": empty_msg,
            "narrative": empty_msg,
            "answers": [],
            "dependents": [],
        }

    if any(item["status"] == "conflict" for item in formatted):
        conflict_items = [item for item in formatted if item["status"] == "conflict"]
        vals = " vs. ".join(item["display_value"] for item in conflict_items[:2])
        narrative = (
            f"Conflicting records exist for {entity} ({_human_attribute(conflict_items[0]['attribute'])}): "
            f"{vals}. Both claims came from similarly trusted sources and need human review in the Conflicts view."
        )
        return {
            "intent": intent,
            "entity": entity,
            "attribute": attribute,
            "status": "conflict",
            "summary": "conflict: needs review",
            "narrative": narrative,
            "answers": conflict_items,
            "dependents": [],
        }

    top = formatted[0]
    display_val = top["display_value"]
    src_label = top["source_label"]
    recorded_str = _human_date(top.get("recorded_at") or top["valid_from"])
    valid_from_str = _human_date(top["valid_from"])
    prev_val = top.get("previous_value")
    distinct_attrs = {item["attribute"] for item in formatted}

    if intent == "as_of" and date_val:
        valid_until_str = _human_date(top["valid_to"]) if top.get("valid_to") else "present"
        narrative = (
            f"As of {date_val}, {entity} used {display_val}.\n\n"
            f"This record was valid from {valid_from_str} until {valid_until_str}, "
            f"sourced from {src_label} with {int(round(top['confidence'] * 100))}% confidence."
        )
        summary_line = f"{entity} {top['attribute']} = {top['value']} (source: {top['source']}, trust={top['source_trust']:.2f})"
    elif top["status"] == "plan":
        conf_pct = int(round(top["confidence"] * 100))
        parts = [
            f"{entity} has a planned update for {top['attribute_label']}: {display_val} (tentative, {conf_pct}% confidence).",
            f"This plan was recorded on {recorded_str} from {src_label} (effective {valid_from_str}).",
        ]
        active_alts = [item for item in formatted if item["status"] == "current"]
        if active_alts:
            parts.append(f"Active current value: {active_alts[0]['display_value']}.")
        narrative = "\n\n".join(parts)
        summary_line = f"{entity} {top['attribute']} = {top['value']} [plan] (source: {top['source']}, trust={top['source_trust']:.2f})"
    elif len(formatted) > 1 and len(distinct_attrs) == 1:
        all_displays = ", ".join(item["display_value"] for item in formatted)
        all_raw = ", ".join(item["value"] for item in formatted)
        headline = f"{entity} currently has {top['attribute_label']}: {all_displays}."
        parts = [
            headline,
            f"Latest entry was recorded on {recorded_str} from {src_label} (valid from {valid_from_str}).",
        ]
        narrative = "\n\n".join(parts)
        summary_line = f"{entity} {top['attribute']} = {all_raw} (source: {top['source']}, trust={top['source_trust']:.2f})"
    elif len(formatted) > 1 and len(distinct_attrs) > 1:
        prop_parts = [
            item["display_value"]
            if item["attribute"] in ("python_version", "node_version", "postgres_version")
            else f"{item['attribute_label']}: {item['display_value']}"
            for item in formatted
        ]
        headline = f"{entity} currently has {len(formatted)} active records: {', '.join(prop_parts)}."
        parts = [
            headline,
            f"Most recent record ({display_val}) was recorded on {recorded_str} from {src_label} (valid from {valid_from_str}).",
        ]
        narrative = "\n\n".join(parts)
        summary_line = f"{entity}: {', '.join(prop_parts)}"
    else:
        if top["attribute"] in ("python_version", "node_version", "postgres_version"):
            headline = f"{entity} currently uses {display_val}."
        elif top["attribute"] == "location":
            headline = f"{entity} is currently located in {display_val}."
        elif top["attribute"] == "depends_on":
            headline = f"{entity} depends on {display_val}."
        else:
            headline = f"{entity}'s current {top['attribute_label'].lower()} is {display_val}."

        parts = [
            headline,
            f"This information was recorded on {recorded_str} from {src_label} following a memory state valid from {valid_from_str}.",
        ]
        if prev_val:
            prev_display = _human_value(top["attribute"], prev_val)
            parts.append(f"Previous version: {prev_display}.")
        narrative = "\n\n".join(parts)
        summary_line = f"{entity} {top['attribute']} = {top['value']} (source: {top['source']}, trust={top['source_trust']:.2f})"

    return {
        "intent": intent,
        "entity": entity,
        "attribute": top["attribute"],
        "status": "ok",
        "summary": summary_line,
        "narrative": narrative,
        "previous_value": _human_value(top["attribute"], prev_val) if prev_val else None,
        "answers": formatted,
        "dependents": [],
    }
