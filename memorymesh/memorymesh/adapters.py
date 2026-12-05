"""Input adapters converting natural text, deployment logs, JSON configs, and CSV rows into list[Fact]."""

import csv
import io
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import memorymesh.extractor as _extractor_mod
from memorymesh._compat import parse_date
from memorymesh.config import ATTRIBUTE_REGISTRY, normalize_attribute
from memorymesh.extractor import (
    extract_facts,
    extract_migration_old_value,
    extract_rules,
    extract_with_gemini,
    infer_entity_type,
    is_gemini_active,
)
from memorymesh.models import EntityType, ExtractorKind, Fact

logger = logging.getLogger(__name__)
_ORIG_EXTRACT_WITH_GEMINI = extract_with_gemini
_ORIG_IS_GEMINI_ACTIVE = is_gemini_active

MAX_INPUT_BYTES: int = 256 * 1024  # 256 KB safety limit for single ingestion payload

_ENTITY_KEYS = (
    "entity",
    "server",
    "service",
    "app",
    "application",
    "host",
    "hostname",
    "node",
    "device",
    "component",
    "name",
)
_SCOPE_KEYS = ("scope", "environment", "env")
_TIMESTAMP_KEYS = ("timestamp", "effective_date", "date", "updated_at", "time")
_ENTITY_TYPE_KEYS = ("entity_type", "type", "kind")
_TECH_KEYS = ("language", "runtime", "tech", "technology", "engine", "framework", "tool")
_IGNORED_META_KEYS = set(_ENTITY_KEYS) | set(_SCOPE_KEYS) | set(_TIMESTAMP_KEYS) | set(_ENTITY_TYPE_KEYS) | {"source"}

_LOG_LEVEL_MAP: dict[str, str] = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARN": "WARN",
    "WARNING": "WARN",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "CRITICAL": "CRITICAL",
    "FATAL": "CRITICAL",
}

_LOG_FAIL_WORDS = re.compile(
    r"\b(fail(?:ed|ure|ing)?|abort(?:ed|ing)?|roll(?:ed)?\s*back|rollback|error(?:ed)?|"
    r"crash(?:ed)?|exception|timed\s*out|timeout|unsuccessful|unable\s+to|cannot|denied|rejected)\b",
    re.IGNORECASE,
)

_LOG_KV_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*$")
_LOG_ACTION_WORDS = {"deploy", "deployed", "update", "updated", "migrate", "migrated", "config", "configured", "set", "rollback", "sync"}
_SQL_NOISE_RE = re.compile(r"\b(?:select\s+\*?\s*from|drop\s+table|delete\s+from|insert\s+into|union\s+select)\b", re.IGNORECASE)


def _log_include_debug() -> bool:
    return os.getenv("LOG_INCLUDE_DEBUG", "false").strip().lower() in ("1", "true", "yes", "on")


def _log_warn_confidence_delta() -> float:
    raw = os.getenv("LOG_WARN_CONFIDENCE_DELTA", "0.10").strip()
    try:
        val = float(raw)
    except ValueError:
        return 0.10
    return max(0.0, min(0.5, val))


def _log_max_line_length() -> int:
    raw = os.getenv("LOG_MAX_LINE_LENGTH", "4096").strip()
    try:
        val = int(raw)
    except ValueError:
        return 4096
    return val if val > 0 else 4096


@dataclass
class LogLineOutcome:
    """Structured parse outcome for a single deployment/application log line."""

    line_number: int
    raw_line: str
    status: Literal["fact", "no_fact", "skipped", "error"]
    timestamp: Optional[str] = None
    level: str = "INFO"
    message: str = ""
    facts: list[Fact] = field(default_factory=list)
    old_value: Optional[str] = None
    extractor: ExtractorKind = "rules"
    note: Optional[str] = None
    error_message: Optional[str] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _check_payload_size(raw: str, label: str = "input") -> None:
    if len(raw.encode("utf-8", errors="ignore")) > MAX_INPUT_BYTES:
        raise ValueError(
            f"{label} exceeds maximum supported payload size ({MAX_INPUT_BYTES // 1024} KB). Split into smaller batches."
        )


def _assert_not_manual_source(source: Optional[str]) -> None:
    if (source or "").strip().lower() == "manual_override":
        raise ValueError(
            "Automated input adapters cannot assign source 'manual_override'."
        )


def _normalize_scope(raw_scope: Optional[str]) -> str:
    cleaned = (raw_scope or "global").strip().lower()
    if not cleaned:
        return "global"
    if cleaned == "production":
        return "prod"
    if cleaned == "development":
        return "dev"
    return cleaned


def _validate_timestamp_or_default(raw_ts: Optional[str], default_ts: str) -> str:
    candidate = (raw_ts or "").strip()
    if not candidate:
        return default_ts
    try:
        parse_date(candidate)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid timestamp '{candidate}': {exc}") from exc
    return candidate


def _infer_type_from_key_or_name(entity: str, hint_key: Optional[str] = None) -> EntityType:
    if hint_key:
        lk = hint_key.strip().lower()
        if lk in ("server", "host", "hostname", "node"):
            return "server"
        if lk in ("service", "component"):
            return "service"
        if lk in ("app", "application"):
            return "app"
        if lk in ("db", "database"):
            return "database"
        if lk == "cache":
            return "cache"
        if lk == "device":
            return "device"
    return infer_entity_type(entity)


def _is_scalar_present(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str) and not val.strip():
        return False
    return True


def _format_scalar(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val).strip()


def _resolve_tech_version_attr(tech_val: str) -> Optional[str]:
    direct = normalize_attribute(tech_val)
    if direct and direct in ATTRIBUTE_REGISTRY and direct.endswith("_version"):
        return direct
    return normalize_attribute(f"{tech_val}_version") or direct


def from_text(
    text: str,
    source: str = "engineer_note",
    timestamp: Optional[str] = None,
    use_llm: bool = True,
) -> list[Fact]:
    """Convert natural language text into a list of Facts."""
    _assert_not_manual_source(source)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Text input is empty.")
    _check_payload_size(text, "Text input")
    ts = timestamp or _now_iso()
    facts, _ = extract_facts(text=text, ingest_timestamp=ts, source=source, use_llm=use_llm)
    for fact in facts:
        _assert_not_manual_source(fact.source)
        fact.source = source
        fact.is_manual_override = False
        if not fact.timestamp:
            fact.timestamp = ts
        if not fact.raw_text:
            fact.raw_text = text
    return facts


def _extract_json_object_facts(
    obj: dict[str, Any],
    *,
    default_source: str,
    default_ts: str,
    obj_label: str = "root",
) -> list[Fact]:
    """Extract normalized Facts from a single JSON configuration object."""
    if not obj:
        raise ValueError(f"JSON configuration ({obj_label}) is empty.")

    # Check if this dict explicitly identifies a single entity via standard entity keys (with scalar string value)
    explicit_entity: Optional[str] = None
    explicit_entity_key: Optional[str] = None
    for k in _ENTITY_KEYS:
        if k in obj and not isinstance(obj[k], (dict, list)):
            explicit_entity_key = k
            raw_ent = obj[k]
            explicit_entity = str(raw_ent).strip() if _is_scalar_present(raw_ent) else ""
            break

    # Mode A: Entity-keyed mapping {"Server A": {"python": "3.10", ...}, ...}
    if explicit_entity_key is None:
        dict_entries = [(k, v) for k, v in obj.items() if isinstance(v, dict)]
        if not dict_entries:
            raise ValueError(
                "JSON configuration must specify an entity name (e.g., 'server', 'service', 'app', or 'entity') "
                "or map entity names to configuration objects."
            )
        facts: list[Fact] = []
        for entity_name, attrs in obj.items():
            if not isinstance(attrs, dict):
                continue
            ent = str(entity_name).strip()
            if not ent or ent.lower() == "unknown":
                raise ValueError(f"Invalid entity name '{entity_name}' in JSON configuration.")
            sub_obj = {"entity": ent, **attrs}
            facts.extend(
                _extract_json_object_facts(
                    sub_obj,
                    default_source=default_source,
                    default_ts=default_ts,
                    obj_label=ent,
                )
            )
        return facts

    # Mode B: Single entity configuration object
    if not explicit_entity or explicit_entity.lower() == "unknown":
        raise ValueError(
            f"JSON configuration ({obj_label}) has a null or empty '{explicit_entity_key}' identifier."
        )

    raw_src = obj.get("source")
    obj_source = str(raw_src).strip() if _is_scalar_present(raw_src) else default_source
    _assert_not_manual_source(obj_source)

    raw_scope: Optional[str] = None
    for sk in _SCOPE_KEYS:
        if _is_scalar_present(obj.get(sk)):
            raw_scope = str(obj[sk])
            break
    scope = _normalize_scope(raw_scope)

    raw_ts: Optional[str] = None
    for tk in _TIMESTAMP_KEYS:
        if _is_scalar_present(obj.get(tk)):
            raw_ts = str(obj[tk])
            break
    entry_ts = _validate_timestamp_or_default(raw_ts, default_ts)

    raw_et: Optional[str] = None
    for etk in _ENTITY_TYPE_KEYS:
        if _is_scalar_present(obj.get(etk)):
            raw_et = str(obj[etk]).strip().lower()
            break
    entity_type: EntityType = (
        raw_et  # type: ignore[assignment]
        if raw_et in ("server", "app", "service", "database", "cache", "person", "org", "device", "other")
        else _infer_type_from_key_or_name(explicit_entity, explicit_entity_key)
    )

    raw_snapshot = json.dumps(obj, ensure_ascii=False)
    facts: list[Fact] = []

    def _emit(attr_raw: str, val_scalar: Any, item_scope: str) -> None:
        if not _is_scalar_present(val_scalar):
            return
        attr = normalize_attribute(attr_raw)
        if not attr:
            return
        facts.append(
            Fact(
                entity=explicit_entity,
                entity_type=entity_type,
                attribute=attr,
                value=_format_scalar(val_scalar),
                scope=item_scope,
                timestamp=entry_ts,
                hedged=False,
                confidence=1.0,
                source=obj_source,
                raw_text=raw_snapshot,
                extractor="structured",
            )
        )

    def _walk(node: dict[str, Any], prefix: str, cur_scope: str) -> None:
        # Check for nested scope override
        local_scope = cur_scope
        if prefix:
            for sk in _SCOPE_KEYS:
                if _is_scalar_present(node.get(sk)):
                    local_scope = _normalize_scope(str(node[sk]))
                    break

        # Detect tech+version pair object like {"language": "Python", "version": "3.12"}
        tech_val: Optional[str] = None
        for tk in _TECH_KEYS:
            if _is_scalar_present(node.get(tk)):
                tech_val = str(node[tk]).strip()
                break
        if tech_val is not None and "version" in node:
            if _is_scalar_present(node["version"]):
                combined_attr = _resolve_tech_version_attr(tech_val)
                if combined_attr:
                    _emit(combined_attr, str(node["version"]).lstrip("v"), local_scope)
            # Emit remaining non-tech/non-version keys if any
            for k, v in node.items():
                lk = k.strip().lower()
                if lk in _TECH_KEYS or lk == "version" or lk in _SCOPE_KEYS:
                    continue
                _handle_kv(k, v, prefix, local_scope)
            return

        for k, v in node.items():
            lk = k.strip().lower()
            if not prefix and lk in _IGNORED_META_KEYS:
                continue
            if prefix and lk in _SCOPE_KEYS:
                continue
            _handle_kv(k, v, prefix, local_scope)

    def _handle_kv(k: str, v: Any, prefix: str, cur_scope: str) -> None:
        if v is None:
            return
        norm_direct = normalize_attribute(k)
        full_key = k if (not prefix or (norm_direct in ATTRIBUTE_REGISTRY)) else f"{prefix}_{k}"

        if isinstance(v, dict):
            _walk(v, full_key if prefix else k, cur_scope)
            return

        if isinstance(v, list):
            for elem in v:
                if elem is None:
                    continue
                if isinstance(elem, dict):
                    _walk(elem, full_key if prefix else k, cur_scope)
                elif not isinstance(elem, list):
                    _emit(full_key, elem, cur_scope)
            return

        _emit(full_key, v, cur_scope)

    _walk(obj, "", scope)
    if not facts:
        raise ValueError(
            f"JSON configuration for '{explicit_entity}' contains no non-null attributes or values."
        )
    return facts


def from_json_config(
    config: dict[str, Any] | list[Any] | str,
    source: str = "config_file",
    timestamp: Optional[str] = None,
) -> list[Fact]:
    """Convert flat, nested, or array JSON configurations into structured Facts."""
    _assert_not_manual_source(source)
    if isinstance(config, str):
        stripped = config.strip()
        if not stripped:
            raise ValueError("JSON configuration input is empty.")
        _check_payload_size(stripped, "JSON configuration")
        try:
            parsed = json.loads(stripped)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid JSON syntax: {exc}") from exc
    else:
        parsed = config

    ts = timestamp or _now_iso()

    if isinstance(parsed, list):
        if not parsed:
            raise ValueError("JSON configuration array is empty.")
        all_facts: list[Fact] = []
        for idx, item in enumerate(parsed):
            if not isinstance(item, dict):
                raise ValueError(f"JSON array element at index {idx} must be a configuration object.")
            all_facts.extend(
                _extract_json_object_facts(
                    item,
                    default_source=source,
                    default_ts=ts,
                    obj_label=f"item[{idx}]",
                )
            )
        return all_facts

    if isinstance(parsed, dict):
        return _extract_json_object_facts(
            parsed,
            default_source=source,
            default_ts=ts,
            obj_label="root",
        )

    raise ValueError("JSON configuration must be a JSON object or an array of objects.")


def from_csv(
    csv_text: str,
    source: str = "config_file",
    timestamp: Optional[str] = None,
) -> list[Fact]:
    """Convert header-based CSV rows (EAV or tabular entity/attribute columns) into Facts."""
    _assert_not_manual_source(source)
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValueError("CSV input is empty.")
    _check_payload_size(csv_text, "CSV input")

    cleaned_text = csv_text.strip().lstrip("\ufeff")
    ts = timestamp or _now_iso()

    try:
        rows_raw = list(csv.reader(io.StringIO(cleaned_text, newline="")))
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV syntax: {exc}") from exc

    if not rows_raw:
        raise ValueError("CSV input has no header row.")

    headers_raw = rows_raw[0]
    if not headers_raw or all(not h.strip() for h in headers_raw):
        raise ValueError("CSV input has an empty or missing header row.")

    headers_norm = [h.strip().lower().replace("-", "_").replace(" ", "_") for h in headers_raw]
    if any(not h for h in headers_norm):
        raise ValueError("CSV header contains an empty column name.")
    if len(set(headers_norm)) != len(headers_norm):
        raise ValueError("CSV header contains duplicate column names.")

    data_rows = [r for r in rows_raw[1:] if any(cell.strip() for cell in r)]
    if not data_rows:
        raise ValueError("CSV input contains a header row but no data rows.")

    expected_cols = len(headers_norm)
    facts: list[Fact] = []

    is_eav_mode = (
        any(h in _ENTITY_KEYS for h in headers_norm)
        and "attribute" in headers_norm
        and "value" in headers_norm
    )

    entity_col = next((h for h in headers_norm if h in _ENTITY_KEYS), None)
    if not entity_col:
        raise ValueError(
            "CSV header must contain an entity column (e.g., 'entity', 'server', 'service', 'app', or 'name')."
        )

    scope_col = next((h for h in headers_norm if h in _SCOPE_KEYS), None)
    ts_col = next((h for h in headers_norm if h in _TIMESTAMP_KEYS), None)
    et_col = next((h for h in headers_norm if h in _ENTITY_TYPE_KEYS), None)
    source_col = "source" if "source" in headers_norm else None
    tech_col = next((h for h in headers_norm if h in _TECH_KEYS), None)
    version_col = "version" if "version" in headers_norm else None

    meta_cols = {c for c in (entity_col, scope_col, ts_col, et_col, source_col) if c is not None}

    for row_idx, raw_cells in enumerate(data_rows, start=2):
        if len(raw_cells) > expected_cols:
            raise ValueError(
                f"Malformed CSV row {row_idx}: found {len(raw_cells)} columns, expected at most {expected_cols}."
            )
        # Pad missing trailing columns cleanly (handles missing columns gracefully)
        padded = list(raw_cells) + [""] * (expected_cols - len(raw_cells))
        row = {headers_norm[i]: padded[i].strip() for i in range(expected_cols)}
        row_snapshot = ", ".join(f"{k}={v}" for k, v in row.items() if v)

        row_source = (row.get(source_col) if source_col else None) or source
        _assert_not_manual_source(row_source)

        entity = row.get(entity_col, "").strip()
        scope = _normalize_scope(row.get(scope_col) if scope_col else None)
        row_ts = _validate_timestamp_or_default(row.get(ts_col) if ts_col else None, ts)

        raw_et = (row.get(et_col) if et_col else None) or ""
        raw_et_low = raw_et.strip().lower()
        entity_type: EntityType = (
            raw_et_low  # type: ignore[assignment]
            if raw_et_low in ("server", "app", "service", "database", "cache", "person", "org", "device", "other")
            else (_infer_type_from_key_or_name(entity, entity_col) if entity else "other")
        )

        if is_eav_mode:
            attr = normalize_attribute(row.get("attribute") or None)
            val = row.get("value", "").strip() or None
            facts.append(
                Fact(
                    entity=entity or None,
                    entity_type=entity_type,
                    attribute=attr,
                    value=val,
                    scope=scope,
                    timestamp=row_ts,
                    hedged=False,
                    confidence=0.95 if (entity and attr and val) else 0.0,
                    source=row_source,
                    raw_text=row_snapshot,
                    compatibility_note=(
                        None
                        if (entity and attr and val)
                        else f"CSV row {row_idx} skipped due to missing entity, attribute, or value."
                    ),
                    extractor="structured",
                )
            )
            continue

        # Tabular header mode (e.g., server,environment,language,version or server,os,python_version)
        if not entity or entity.lower() == "unknown":
            facts.append(
                Fact(
                    entity=None,
                    attribute=None,
                    value=None,
                    scope=scope,
                    timestamp=row_ts,
                    confidence=0.0,
                    source=row_source,
                    raw_text=row_snapshot,
                    compatibility_note=f"CSV row {row_idx} missing valid entity identifier.",
                    extractor="structured",
                )
            )
            continue

        row_facts: list[Fact] = []
        handled_cols = set(meta_cols)

        if tech_col and version_col:
            tech_val = row.get(tech_col, "").strip()
            ver_val = row.get(version_col, "").strip().lstrip("v")
            handled_cols.add(tech_col)
            handled_cols.add(version_col)
            if tech_val and ver_val:
                attr = _resolve_tech_version_attr(tech_val)
                if attr:
                    row_facts.append(
                        Fact(
                            entity=entity,
                            entity_type=entity_type,
                            attribute=attr,
                            value=ver_val,
                            scope=scope,
                            timestamp=row_ts,
                            hedged=False,
                            confidence=0.95,
                            source=row_source,
                            raw_text=row_snapshot,
                            extractor="structured",
                        )
                    )

        for col_name in headers_norm:
            if col_name in handled_cols:
                continue
            cell_val = row.get(col_name, "").strip()
            if not cell_val:
                continue
            attr = normalize_attribute(col_name)
            if not attr:
                continue
            row_facts.append(
                Fact(
                    entity=entity,
                    entity_type=entity_type,
                    attribute=attr,
                    value=cell_val,
                    scope=scope,
                    timestamp=row_ts,
                    hedged=False,
                    confidence=0.95,
                    source=row_source,
                    raw_text=row_snapshot,
                    extractor="structured",
                )
            )

        if row_facts:
            facts.extend(row_facts)
        else:
            facts.append(
                Fact(
                    entity=None,
                    attribute=None,
                    value=None,
                    scope=scope,
                    timestamp=row_ts,
                    confidence=0.0,
                    source=row_source,
                    raw_text=row_snapshot,
                    compatibility_note=f"CSV row {row_idx} for '{entity}' contained no populated attribute values.",
                    extractor="structured",
                )
            )

    if not facts or all(not (f.entity and f.attribute and f.value) for f in facts):
        raise ValueError("CSV rows contained no valid entity, attribute, and value pairs.")

    return facts


def _validate_and_normalize_time(time_raw: str) -> Optional[str]:
    """Validate HH:MM[:SS][.frac][tz] and return normalized HH:MM:SS[frac][tz], or None if invalid."""
    m = re.match(
        r"^(?P<core>\d{2}:\d{2}(?::\d{2})?)(?P<frac>[.,]\d+)?(?P<tz>Z|[+-]\d{2}:?\d{2})?$",
        time_raw.strip(),
        re.IGNORECASE,
    )
    if not m:
        return None
    core = m.group("core")
    fmt = "%H:%M:%S" if len(core) == 8 else "%H:%M"
    try:
        datetime.strptime(core, fmt)
    except ValueError:
        return None
    if len(core) == 5:
        core = f"{core}:00"
    frac = (m.group("frac") or "").replace(",", ".")
    tz = m.group("tz") or ""
    if tz and tz.upper() != "Z":
        digits = tz[1:].replace(":", "")
        if len(digits) != 4 or int(digits[:2]) > 23 or int(digits[2:]) > 59:
            return None
    elif tz:
        tz = "Z"
    return f"{core}{frac}{tz}"


def _parse_log_header(
    raw_line: str,
    line_num: int,
) -> tuple[Optional[str], str, str, Optional[str]]:
    """Parse timestamp, level, and message body; return (norm_ts, level, message, error_msg)."""
    stripped = raw_line.strip()
    date_part: Optional[str] = None
    time_raw: Optional[str] = None
    rest = ""

    bracket_m = re.match(r"^\[(?P<inside>[^\]]+)\](?:\s+(?P<rest>.*))?$", stripped)
    if bracket_m:
        inside = bracket_m.group("inside").strip()
        rest = (bracket_m.group("rest") or "").strip()
        ts_m = re.match(
            r"^(?P<d>\d{4}-\d{2}-\d{2})(?:[T ](?P<t>\S+))?$",
            inside,
        )
        if not ts_m:
            return None, "INFO", "", f"Line {line_num}: Missing timestamp"
        date_part = ts_m.group("d")
        time_raw = ts_m.group("t")
    else:
        date_m = re.match(
            r"^(?P<d>\d{4}-\d{2}-\d{2})(?:(?P<sep>[T ])(?P<after>.*))?$",
            stripped,
        )
        if not date_m:
            return None, "INFO", "", f"Line {line_num}: Missing timestamp"
        date_part = date_m.group("d")
        sep = date_m.group("sep")
        after = (date_m.group("after") or "").strip()
        if sep == "T":
            parts = after.split(None, 1)
            time_raw = parts[0] if parts else ""
            rest = parts[1].strip() if len(parts) > 1 else ""
        elif sep == " " and after:
            first_tok, *tail = after.split(None, 1)
            if re.match(r"^\d{1,2}:\d{2}", first_tok):
                time_raw = first_tok
                rest = tail[0].strip() if tail else ""
            else:
                rest = after
        else:
            rest = after

    try:
        datetime.strptime(date_part, "%Y-%m-%d")
    except ValueError:
        return None, "INFO", "", f"Line {line_num}: Invalid date — {date_part}"

    if time_raw is not None:
        norm_time = _validate_and_normalize_time(time_raw)
        if norm_time is None:
            return None, "INFO", "", f"Line {line_num}: Invalid time — {time_raw}"
        norm_ts = f"{date_part}T{norm_time}"
    else:
        norm_ts = date_part

    level = "INFO"
    message = rest.strip()
    if message:
        lvl_m = re.match(
            r"^(?:\[(?P<lvl_br>[A-Za-z]+)\]|(?P<lvl>[A-Za-z]+))(?=\s|$)(?:\s+(?P<body>.*))?$",
            message,
        )
        if lvl_m:
            raw_lvl = (lvl_m.group("lvl_br") or lvl_m.group("lvl") or "").upper()
            if raw_lvl in _LOG_LEVEL_MAP:
                level = _LOG_LEVEL_MAP[raw_lvl]
                message = (lvl_m.group("body") or "").strip()

    if not message:
        return norm_ts, level, "", f"Line {line_num}: Empty message"

    return norm_ts, level, message, None


def _apply_warn_confidence(facts: list[Fact], level: str) -> None:
    if level != "WARN":
        return
    delta = _log_warn_confidence_delta()
    if delta <= 0.0:
        return
    for fact in facts:
        fact.confidence = max(0.0, round(float(fact.confidence) - delta, 4))


def _try_parse_kv_log_message(
    message: str,
    *,
    raw_line: str,
    norm_ts: str,
    source: str,
) -> list[Fact]:
    """Parse structured KV tokens (e.g. 'deploy billing-server python=3.12 scope=prod')."""
    if _SQL_NOISE_RE.search(message):
        return []
    tokens = message.split()
    if not any("=" in tok for tok in tokens):
        return []

    non_kv: list[str] = []
    pairs: dict[str, str] = {}
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            clean_k = k.strip().lower()
            clean_v = v.strip().strip('",;')
            if not clean_k or not clean_v or not _LOG_KV_KEY_RE.match(clean_k):
                return []
            pairs[clean_k] = clean_v
        else:
            non_kv.append(tok.strip(",;"))

    entity_from_kv = None
    for ek in _ENTITY_KEYS:
        if ek in pairs:
            entity_from_kv = pairs.pop(ek)
            break

    cleaned_non_kv = [t for t in non_kv if t.lower() not in _LOG_ACTION_WORDS]
    # Guard against prose/SQL sentences containing '=' (KV log lines identify <=1 subject token)
    if entity_from_kv is None and len(cleaned_non_kv) != 1:
        return []
    if entity_from_kv is not None and len(cleaned_non_kv) > 1:
        return []

    entity_candidate = entity_from_kv or (cleaned_non_kv[0] if cleaned_non_kv else None)
    if not entity_candidate or entity_candidate.lower() == "unknown" or not pairs:
        return []

    scope_val = "global"
    for sk in _SCOPE_KEYS:
        if sk in pairs:
            scope_val = _normalize_scope(pairs.pop(sk))
            break

    kv_facts: list[Fact] = []
    for k, v in pairs.items():
        attr = normalize_attribute(k)
        if not attr:
            continue
        kv_facts.append(
            Fact(
                entity=entity_candidate,
                entity_type=infer_entity_type(entity_candidate),
                attribute=attr,
                value=v,
                scope=scope_val,
                timestamp=norm_ts,
                hedged=False,
                confidence=0.95,
                source=source,
                raw_text=raw_line,
                extractor="rules",
            )
        )
    return kv_facts


def _is_gemini_enabled() -> bool:
    if is_gemini_active is not _ORIG_IS_GEMINI_ACTIVE:
        return bool(is_gemini_active())
    return bool(_extractor_mod.is_gemini_active())


def _call_gemini_message_only(
    message: str,
    *,
    norm_ts: str,
    source: str,
) -> list[Fact]:
    if extract_with_gemini is not _ORIG_EXTRACT_WITH_GEMINI:
        return extract_with_gemini(text=message, ingest_timestamp=norm_ts, source=source)
    return _extractor_mod.extract_with_gemini(text=message, ingest_timestamp=norm_ts, source=source)


def _parse_single_log_outcome(
    raw_line: str,
    *,
    line_num: int,
    source: str,
    use_llm: bool,
) -> LogLineOutcome:
    max_len = _log_max_line_length()
    if len(raw_line) > max_len:
        return LogLineOutcome(
            line_number=line_num,
            raw_line=raw_line,
            status="error",
            extractor="rules",
            error_message=f"Line {line_num}: Line exceeds maximum length of {max_len} characters",
        )

    norm_ts, level, message, err_msg = _parse_log_header(raw_line, line_num)
    if err_msg is not None or norm_ts is None:
        return LogLineOutcome(
            line_number=line_num,
            raw_line=raw_line,
            status="error",
            timestamp=norm_ts,
            level=level,
            message=message,
            extractor="rules",
            error_message=err_msg or f"Line {line_num}: Invalid log header",
        )

    if level == "DEBUG" and not _log_include_debug():
        return LogLineOutcome(
            line_number=line_num,
            raw_line=raw_line,
            status="skipped",
            timestamp=norm_ts,
            level=level,
            message=message,
            extractor="rules",
            note=f"Line {line_num}: Skipped DEBUG log line (LOG_INCLUDE_DEBUG=false)",
        )

    if level in ("ERROR", "CRITICAL") or _LOG_FAIL_WORDS.search(message):
        return LogLineOutcome(
            line_number=line_num,
            raw_line=raw_line,
            status="no_fact",
            timestamp=norm_ts,
            level=level,
            message=message,
            extractor="rules",
            note="No fact: failure event",
        )

    # Step 1: Legacy key=value format (e.g., "2026-06-10 deploy billing-server python=3.12")
    kv_facts = _try_parse_kv_log_message(
        message,
        raw_line=raw_line,
        norm_ts=norm_ts,
        source=source,
    )
    if kv_facts:
        _apply_warn_confidence(kv_facts, level)
        return LogLineOutcome(
            line_number=line_num,
            raw_line=raw_line,
            status="fact",
            timestamp=norm_ts,
            level=level,
            message=message,
            facts=kv_facts,
            extractor="rules",
        )

    # Step 2: Deterministic rule-based extractor on message ONLY (never timestamp/level)
    tokens = message.split()
    rule_msg = message
    if (
        len(tokens) >= 2
        and tokens[0] == "deploy"
        and tokens[1].lower() not in ("service", "server", "app", "api", "worker", "pipeline", "job")
    ):
        rule_msg = " ".join(tokens[1:])

    rule_facts = extract_rules(rule_msg, ingest_timestamp=norm_ts, source=source)
    valid_rule_facts = [
        rf for rf in rule_facts if rf.entity and rf.attribute and rf.value and rf.entity.strip().lower() != "unknown"
    ]
    if valid_rule_facts:
        for rf in valid_rule_facts:
            rf.extractor = "rules"
            rf.is_manual_override = False
            rf.timestamp = norm_ts
            rf.raw_text = raw_line
            rf.source = source
            rf.scope = _normalize_scope(rf.scope)
            if not rf.hedged:
                rf.confidence = 0.95
        _apply_warn_confidence(valid_rule_facts, level)
        old_val = extract_migration_old_value(rule_msg)
        return LogLineOutcome(
            line_number=line_num,
            raw_line=raw_line,
            status="fact",
            timestamp=norm_ts,
            level=level,
            message=message,
            facts=valid_rule_facts,
            old_value=old_val,
            extractor="rules",
        )

    # Step 3: Optional Gemini fallback ONLY when rules/KV found nothing (message ONLY)
    if use_llm and _is_gemini_enabled():
        try:
            llm_facts = _call_gemini_message_only(message, norm_ts=norm_ts, source=source)
            valid_llm_facts: list[Fact] = []
            for lf in llm_facts:
                if (lf.source or "").strip().lower() == "manual_override":
                    raise ValueError("LLM response attempted to impersonate manual_override.")
                if lf.entity and lf.attribute and lf.value and lf.entity.strip().lower() != "unknown":
                    lf.extractor = "llm"
                    lf.is_manual_override = False
                    lf.source = source
                    lf.timestamp = norm_ts
                    lf.raw_text = raw_line
                    lf.scope = _normalize_scope(lf.scope)
                    valid_llm_facts.append(lf)
            if valid_llm_facts:
                _apply_warn_confidence(valid_llm_facts, level)
                return LogLineOutcome(
                    line_number=line_num,
                    raw_line=raw_line,
                    status="fact",
                    timestamp=norm_ts,
                    level=level,
                    message=message,
                    facts=valid_llm_facts,
                    old_value=extract_migration_old_value(message),
                    extractor="llm",
                )
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.info("Log Gemini fallback failed, returning no_fact: %s", exc)

    return LogLineOutcome(
        line_number=line_num,
        raw_line=raw_line,
        status="no_fact",
        timestamp=norm_ts,
        level=level,
        message=message,
        extractor="rules",
        note="No fact in log message",
    )


def parse_log_lines(
    line: str,
    source: str = "deploy_log",
    fallback_timestamp: Optional[str] = None,
    use_llm: bool = False,
) -> list[LogLineOutcome]:
    """Parse one or more deployment/application log lines into per-line LogLineOutcomes."""
    del fallback_timestamp  # Log line timestamp is strictly authoritative per line
    _assert_not_manual_source(source)
    if not isinstance(line, str) or not line.strip():
        raise ValueError("Deployment log input is empty.")
    _check_payload_size(line, "Deployment log input")

    outcomes: list[LogLineOutcome] = []
    line_num = 0
    for raw in line.splitlines():
        cleaned = raw.strip()
        if not cleaned:
            continue
        line_num += 1
        outcomes.append(
            _parse_single_log_outcome(
                cleaned,
                line_num=line_num,
                source=source,
                use_llm=use_llm,
            )
        )
    return outcomes


def from_log_line(
    line: str,
    source: str = "deploy_log",
    fallback_timestamp: Optional[str] = None,
    use_llm: bool = False,
) -> list[Fact]:
    """Parse deployment log lines into Facts; raises ValueError if any line fails validation."""
    outcomes = parse_log_lines(
        line,
        source=source,
        fallback_timestamp=fallback_timestamp,
        use_llm=use_llm,
    )
    errors = [o.error_message for o in outcomes if o.status == "error" and o.error_message]
    if errors:
        raise ValueError("; ".join(errors))

    all_facts: list[Fact] = []
    for o in outcomes:
        if o.status == "fact" and o.facts:
            all_facts.extend(o.facts)
        else:
            all_facts.append(
                Fact(
                    entity=None,
                    attribute=None,
                    value=None,
                    scope="global",
                    timestamp=o.timestamp,
                    hedged=False,
                    confidence=0.0,
                    source=source,
                    raw_text=o.raw_line,
                    compatibility_note=o.note,
                    extractor=o.extractor,
                )
            )
    return all_facts
