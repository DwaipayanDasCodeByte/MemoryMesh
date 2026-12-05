"""Input adapters converting natural text, deployment logs, JSON configs, and CSV rows into list[Fact]."""

import csv
import io
import json
import re
from datetime import datetime, timezone
from typing import Any, Optional

from memorymesh._compat import parse_date
from memorymesh.config import ATTRIBUTE_REGISTRY, normalize_attribute
from memorymesh.extractor import extract_facts, extract_rules, infer_entity_type
from memorymesh.models import EntityType, Fact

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

_LOG_LEVEL_RE = r"(?:\[(?P<level_br>INFO|WARN|WARNING|ERROR|ERR|CRITICAL|FATAL|DEBUG|NOTICE|ALERT|SUCCESS|OK|FAIL|FAILED)\]|(?P<level>INFO|WARN|WARNING|ERROR|ERR|CRITICAL|FATAL|DEBUG|NOTICE|ALERT|SUCCESS|OK|FAIL|FAILED))"

_LOG_HEADER_PATTERN = re.compile(
    r"^(?:\[(?P<ts_br>[^\]]+)\]|(?P<ts>\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?))"
    r"\s+"
    r"(?:" + _LOG_LEVEL_RE + r"\s+)?"
    r"(?P<body>.+)$",
    re.IGNORECASE,
)

_LOG_FAIL_WORDS = re.compile(
    r"\b(fail(?:ed|ure|ing)?|abort(?:ed|ing)?|roll(?:ed)?\s*back|rollback|error(?:ed)?|"
    r"crash(?:ed)?|exception|timed\s*out|timeout|unsuccessful|unable\s+to|cannot|denied|rejected)\b",
    re.IGNORECASE,
)

_LOG_TECH_FROM_TO_PATTERN = re.compile(
    r"^(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:was\s+|were\s+)?(?:upgraded|migrated|moved|updated|switched|downgraded)\s+"
    r"(?P<tech>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis|C\+\+|TLS)\s+"
    r"from\s+v?[\d.]+\s+to\s+(?:(?P<tech2>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis|C\+\+|TLS)\s+)?(?P<version>v?\d+(?:\.\d+)*)"
    r"(?:\s+(?:in|on|for)\s+(?P<scope>prod|production|staging|dev))?[.!;]*$",
    re.IGNORECASE,
)

_LOG_DEPLOY_TECH_PATTERN = re.compile(
    r"^(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:deployed|installed|configured|set|running|uses|using|migrated\s+to|upgraded\s+to|updated\s+to|switched\s+to)\s+"
    r"(?P<tech>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis|C\+\+|TLS)\s+"
    r"(?:version\s+)?(?P<version>v?\d+(?:\.\d+)*)"
    r"(?:\s+(?:in|on|for)\s+(?P<scope>prod|production|staging|dev))?[.!;]*$",
    re.IGNORECASE,
)

_LOG_ACTION_WORDS = {"deploy", "deployed", "update", "updated", "migrate", "migrated", "config", "configured", "set", "rollback", "sync"}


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


def _parse_single_log_line(
    stripped: str,
    *,
    source: str,
    fallback_timestamp: Optional[str],
) -> list[Fact]:
    match = _LOG_HEADER_PATTERN.match(stripped)
    if not match:
        raise ValueError(
            f"Unrecognized log line format: '{stripped}'. Expected '<YYYY-MM-DD[ HH:MM:SS]> [LEVEL] <entity/event details>'."
        )

    raw_ts = (match.group("ts_br") or match.group("ts") or "").strip()
    norm_ts_input = raw_ts.replace(",", ".")
    try:
        parse_date(norm_ts_input)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid timestamp '{raw_ts}' in log line: {exc}") from exc

    if re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}", raw_ts):
        raw_ts = re.sub(r"^(\d{4}-\d{2}-\d{2})\s+", r"\1T", raw_ts)
    ts = raw_ts if raw_ts else (fallback_timestamp or _now_iso())
    level = (match.group("level_br") or match.group("level") or "").strip().upper()
    body = match.group("body").strip()

    # Check failed / aborted deployment indicators BEFORE extracting config changes
    is_error_level = level in ("ERROR", "ERR", "CRITICAL", "FATAL", "FAIL", "FAILED")
    has_failure_phrase = bool(_LOG_FAIL_WORDS.search(body))
    if is_error_level or has_failure_phrase:
        return [
            Fact(
                entity=None,
                attribute=None,
                value=None,
                scope="global",
                timestamp=ts,
                hedged=False,
                confidence=0.0,
                source=source,
                raw_text=stripped,
                compatibility_note=(
                    f"Failed or aborted deployment log event ({level or 'FAILED'}) ignored; "
                    "configuration change was not applied."
                ),
                extractor="structured",
            )
        ]

    tokens = body.split()
    has_kv = any("=" in tok for tok in tokens)

    # Pattern 1: Structured key=value log lines, e.g.:
    #   '2026-06-10 deploy server-a python=3.12 scope=prod'
    #   '2026-12-04 10:30:00 INFO Server-A python=3.12 env=production'
    if has_kv:
        non_kv: list[str] = []
        pairs: dict[str, str] = {}
        for tok in tokens:
            if "=" in tok:
                k, v = tok.split("=", 1)
                clean_k = k.strip().lower()
                clean_v = v.strip().strip('",;')
                if clean_k and clean_v:
                    pairs[clean_k] = clean_v
            else:
                non_kv.append(tok.strip(",;"))

        entity_from_kv = None
        for ek in _ENTITY_KEYS:
            if ek in pairs:
                entity_from_kv = pairs.pop(ek)
                break

        entity_candidate = entity_from_kv
        if not entity_candidate:
            cleaned_tokens = [t for t in non_kv if t.lower() not in _LOG_ACTION_WORDS]
            if cleaned_tokens:
                entity_candidate = cleaned_tokens[0]

        if not entity_candidate or not pairs:
            return [
                Fact(
                    entity=None,
                    attribute=None,
                    value=None,
                    timestamp=ts,
                    source=source,
                    raw_text=stripped,
                    extractor="structured",
                )
            ]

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
                    timestamp=ts,
                    hedged=False,
                    confidence=0.95,
                    source=source,
                    raw_text=stripped,
                    extractor="structured",
                )
            )
        if kv_facts:
            return kv_facts

    # Strip optional leading verb like "deploy" if present
    cleaned_body = body
    if tokens and tokens[0].lower() in _LOG_ACTION_WORDS and len(tokens) > 1:
        cleaned_body = " ".join(tokens[1:])

    # Pattern 2: "<Entity> migrated Python from 3.10 to 3.12 [in production]"
    m_from_to = _LOG_TECH_FROM_TO_PATTERN.match(cleaned_body)
    if m_from_to:
        entity = m_from_to.group("entity").strip()
        tech = (m_from_to.group("tech2") or m_from_to.group("tech")).strip()
        attr = normalize_attribute(tech) or "version"
        ver = m_from_to.group("version").lstrip("v")
        scope_val = _normalize_scope(m_from_to.group("scope"))
        return [
            Fact(
                entity=entity,
                entity_type=infer_entity_type(entity),
                attribute=attr,
                value=ver,
                scope=scope_val,
                timestamp=ts,
                hedged=False,
                confidence=0.95,
                source=source,
                raw_text=stripped,
                extractor="structured",
            )
        ]

    # Pattern 3: "<Entity> deployed/upgraded to Python 3.12 [in prod]"
    m_dep = _LOG_DEPLOY_TECH_PATTERN.match(cleaned_body)
    if m_dep:
        entity = m_dep.group("entity").strip()
        attr = normalize_attribute(m_dep.group("tech")) or "version"
        ver = m_dep.group("version").lstrip("v")
        scope_val = _normalize_scope(m_dep.group("scope"))
        return [
            Fact(
                entity=entity,
                entity_type=infer_entity_type(entity),
                attribute=attr,
                value=ver,
                scope=scope_val,
                timestamp=ts,
                hedged=False,
                confidence=0.95,
                source=source,
                raw_text=stripped,
                extractor="structured",
            )
        ]

    # Pattern 4: Fallback to deterministic rule-based message parser for event descriptions
    rule_facts = extract_rules(cleaned_body, ingest_timestamp=ts, source=source)
    valid_rule_facts = [rf for rf in rule_facts if rf.entity and rf.attribute and rf.value]
    if valid_rule_facts:
        for rf in valid_rule_facts:
            rf.extractor = "structured"
            rf.timestamp = ts
            rf.raw_text = stripped
            rf.source = source
            rf.scope = _normalize_scope(rf.scope)
            if not rf.hedged:
                rf.confidence = 0.95
        return valid_rule_facts

    return [
        Fact(
            entity=None,
            attribute=None,
            value=None,
            timestamp=ts,
            source=source,
            raw_text=stripped,
            extractor="structured",
        )
    ]


def from_log_line(
    line: str,
    source: str = "deploy_log",
    fallback_timestamp: Optional[str] = None,
) -> list[Fact]:
    """Parse deployment log lines (timestamp + optional level + KV or migration/deploy events) into Facts."""
    _assert_not_manual_source(source)
    if not isinstance(line, str) or not line.strip():
        raise ValueError("Deployment log input is empty.")
    _check_payload_size(line, "Deployment log input")

    non_empty_lines = [ln.strip() for ln in line.splitlines() if ln.strip()]
    all_facts: list[Fact] = []
    for ln in non_empty_lines:
        all_facts.extend(
            _parse_single_log_line(
                ln,
                source=source,
                fallback_timestamp=fallback_timestamp,
            )
        )
    return all_facts
