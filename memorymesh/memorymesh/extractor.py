"""Fact extraction via Gemini API (google-genai) with deterministic rule-based fallback."""

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from memorymesh._compat import BaseModel, Field, parse_date as _parse_date
from memorymesh.config import ATTRIBUTE_REGISTRY, GEMINI_MODEL, normalize_attribute
from memorymesh.models import EntityType, ExtractorKind, Fact

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None  # type: ignore[assignment]
    types = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_PLACEHOLDER_KEYS = {
    "",
    "MY_GEMINI_API_KEY",
    "YOUR_GEMINI_API_KEY",
    "your_gemini_api_key_here",
}

_HEDGE_PATTERN = re.compile(
    r"\b(might|may|plan\s+to|planning\s+to|considering|probably|thinking\s+about|"
    r"thinking\s+of|will\s+consider|could|intend\s+to)\b",
    re.IGNORECASE,
)

_DEPENDENCY_PATTERN = re.compile(
    r"^(?P<from_entity>.+?)\s+depends\s+on\s+(?P<to_entity>[A-Za-z0-9 _.-]+?)"
    r"(?:\s*\((?P<note>[^)]+)\))?[.!?]*$",
    re.IGNORECASE,
)

_UPGRADE_FROM_TO_PATTERN = re.compile(
    r"^(?:the\s+)?(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:was\s+|were\s+)?(?:upgraded|migrated|moved|updated|switched)\s+from\s+"
    r"(?:(?P<old_tech>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis)\s+)?(?P<old_val>v?[\d.]+)\s+to\s+"
    r"(?:(?P<new_tech>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis)\s+)?"
    r"(?P<version>v?\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)

_LOG_ATTR_MIGRATION_FROM_TO_PATTERN = re.compile(
    r"^(?:the\s+)?(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:(?:was|were)\s+)?(?:upgraded|migrated|moved|updated|switched|downgraded|changed)\s+"
    r"(?!(?:from|to)\b)(?P<attr>[A-Za-z][A-Za-z0-9_.+-]*)\s+from\s+"
    r"(?P<old_val>.+?)\s+to\s+(?P<new_val>.+?)"
    r"(?:\s+(?:in|on|for)\s+(?P<scope>prod|production|staging|dev))?[.!;]*$",
    re.IGNORECASE,
)

_LOG_STATE_OR_UPGRADE_PATTERN = re.compile(
    r"^(?:the\s+)?(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:(?:now\s+)?(?:uses|use|runs|deployed|installed|configured)|"
    r"(?:is|are)\s+(?:now\s+)?(?:running|using|on)|"
    r"(?:(?:was|were)\s+)?(?:migrated|upgraded|updated|moved|switched|downgraded)\s+to)\s+"
    r"(?!(?:a|an|the|to|from|in|on|for|size|version)\b)"
    r"(?P<tech>[A-Za-z][A-Za-z0-9_.+-]*)\s+"
    r"(?:version\s+)?(?P<version>v?\d+(?:\.\d+)*)"
    r"(?:\s+(?:in|on|for)\s+(?P<scope>prod|production|staging|dev))?[.!;]*$",
    re.IGNORECASE,
)

_TECH_VERSION_PATTERN = re.compile(
    r"(?:^|\b)(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:is\s+running|are\s+running|is\s+using|is\s+on|uses|use|runs|running|"
    r"migrated\s+to|upgraded\s+to|moved\s+to|switched\s+to)\s+"
    r"(?P<tech>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis)\s+"
    r"(?P<version>v?\d+(?:\.\d+)*)\b(?P<tail>.*)$",
    re.IGNORECASE,
)

_HEDGED_UPGRADE_PATTERN = re.compile(
    r"(?:upgrade|migrate|move|switch)\s+(?:the\s+)?(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+to\s+"
    r"(?P<tech>Python|Postgres|PostgreSQL|Node|Node\.js|Java|Go|Ruby|Redis)\s+"
    r"(?P<version>v?\d+(?:\.\d+)*)\b(?P<tail>.*)$",
    re.IGNORECASE,
)

_INLINE_KV_PATTERN = re.compile(
    r"^(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+(?P<attr>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<val>\S+)"
    r"(?:\s+(?:in|on)\s+(?P<scope>prod|production|staging|dev))?[.!?]*$",
    re.IGNORECASE,
)

_PERSON_LOCATION_PATTERN = re.compile(
    r"^(?:I|(?P<person>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?))\s+"
    r"(?:live\s+in|am\s+living\s+in|am\s+based\s+in|moved\s+to|relocated\s+to)\s+"
    r"(?P<location>[A-Za-z][A-Za-z .-]+?)[.!?]*$",
    re.IGNORECASE,
)

_PERSON_JOB_PATTERN = re.compile(
    r"^(?:I|(?P<person>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?))\s+"
    r"(?:work\s+as\s+(?:a|an)?|am\s+(?:a|an))\s+"
    r"(?P<job>[A-Za-z][A-Za-z0-9 /&-]+?)[.!?]*$",
    re.IGNORECASE,
)

_PERSON_PREF_PATTERN = re.compile(
    r"^(?:I|(?P<person>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?))\s+"
    r"(?:prefer|prefers|like|likes)\s+(?P<pref>[A-Za-z0-9][A-Za-z0-9 _&-]+?)[.!?]*$",
    re.IGNORECASE,
)

_GENERIC_IS_PATTERN = re.compile(
    r"^(?:the\s+)?(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?P<attr>os|status|owner|location|job|role|port|open_port|package|installed_package)\s+"
    r"(?:is|=|:)\s+(?P<val>.+?)[.!?]*$",
    re.IGNORECASE,
)

_ENTITY_STATUS_IS_PATTERN = re.compile(
    r"^(?:the\s+)?(?P<entity>[A-Za-z0-9][A-Za-z0-9 _.-]*?)\s+"
    r"(?:is|was|has\s+been|are)\s+"
    r"(?P<val>deprecated|retired|decommissioned|archived|active|inactive|"
    r"online|offline|healthy|unhealthy|degraded|down|up|running|stopped|"
    r"disabled|enabled|maintenance|unsupported|end[- ]of[- ]life|eol)"
    r"(?:\s+(?:in|on|for)\s+(?:prod|production|staging|dev))?"
    r"(?:\s+(?:yesterday|last\s+week|last\s+month|\d+\s+days?\s+ago))?[.!?]*$",
    re.IGNORECASE,
)


class _LLMExtractedFact(BaseModel):
    entity: Optional[str] = None
    entity_type: EntityType = "other"
    attribute: Optional[str] = None
    value: Optional[str] = None
    scope: str = "global"
    timestamp: Optional[str] = None
    hedged: bool = False
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    relation: Optional[str] = None
    compatibility_note: Optional[str] = None


class _LLMExtractedFactList(BaseModel):
    facts: list[_LLMExtractedFact] = Field(default_factory=list)


def _validate_automated_source(source: Optional[str]) -> None:
    if (source or "").strip().lower() == "manual_override":
        raise ValueError(
            "Automated extractors cannot assign source 'manual_override'. Use the Manual Override workflow."
        )


def is_gemini_active() -> bool:
    """Return True if google-genai is available and a usable GEMINI_API_KEY is configured."""
    if genai is None:
        return False
    key = (os.getenv("GEMINI_API_KEY") or "").strip()
    return key not in _PLACEHOLDER_KEYS


def infer_entity_type(entity: str) -> EntityType:
    """Heuristically classify an entity name into one of the supported types."""
    low = entity.strip().lower()
    if low in ("user", "i", "me"):
        return "person"
    if "cache" in low:
        return "cache"
    if "database" in low or re.search(r"(?:^|[^a-z0-9])db\d*(?:$|[^a-z0-9])", low):
        return "database"
    if any(tok in low for tok in ("dashboard", "portal", "webapp", "frontend")) or re.search(
        r"(?:^|[^a-z0-9])(?:app|web|client)(?:$|[^a-z0-9])", low
    ):
        return "app"
    if any(tok in low for tok in ("service", "gateway", "worker")) or re.search(
        r"(?:^|[^a-z0-9])api(?:$|[^a-z0-9])", low
    ):
        return "service"
    if any(tok in low for tok in ("server", "host")) or re.search(
        r"(?:^|[^a-z0-9])srv(?:$|[^a-z0-9])", low
    ):
        return "server"
    if re.search(r"(?:^|[^a-z0-9])(?:auth|reports)(?:$|[^a-z0-9])", low):
        return "service"
    if re.search(r"(?:^|[^a-z0-9])(?:staging|prod)(?:$|[^a-z0-9])", low):
        return "server"
    if re.search(r"(?:^|[^a-z0-9])(?:org|team|company|corp)(?:$|[^a-z0-9])", low):
        return "org"
    if any(tok in low for tok in ("device", "laptop", "router", "sensor")):
        return "device"
    return "other"


def resolve_relative_timestamp(text: str, ingest_timestamp: Optional[str]) -> Optional[str]:
    """Resolve simple relative time expressions against the ingest timestamp."""
    if not ingest_timestamp:
        return None
    try:
        base = _parse_date(ingest_timestamp)
    except (ValueError, TypeError):
        return ingest_timestamp

    low = text.lower()
    if "yesterday" in low:
        return (base - timedelta(days=1)).replace(microsecond=0).isoformat()
    if "last week" in low:
        return (base - timedelta(weeks=1)).replace(microsecond=0).isoformat()
    if "last month" in low:
        return (base - timedelta(days=30)).replace(microsecond=0).isoformat()
    days_ago = re.search(r"\b(\d+)\s+days?\s+ago\b", low)
    if days_ago:
        return (base - timedelta(days=int(days_ago.group(1)))).replace(microsecond=0).isoformat()

    return ingest_timestamp


def _extract_scope(text: str, entity: str) -> tuple[str, str]:
    scope = "global"
    cleaned = re.sub(r"^(?:the|a|an)\s+", "", entity.strip(), flags=re.IGNORECASE).strip()

    paren = re.search(r"\((prod|production|staging|dev)\)\s*$", cleaned, re.IGNORECASE)
    if paren:
        raw_scope = paren.group(1).lower()
        scope = "prod" if raw_scope == "production" else raw_scope
        cleaned = cleaned[: paren.start()].strip()
        return cleaned, scope

    scoped_phrase = re.search(
        r"\b(?:in|on|for)\s+(prod|production|staging|dev)\b",
        text,
        re.IGNORECASE,
    )
    if scoped_phrase:
        raw_scope = scoped_phrase.group(1).lower()
        scope = "prod" if raw_scope == "production" else raw_scope
        cleaned = re.sub(
            r"\s*\b(?:in|on|for)\s+(?:prod|production|staging|dev)\b",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip()
        return cleaned, scope

    if cleaned.lower() in ("staging", "prod", "production", "dev"):
        scope = "prod" if cleaned.lower() == "production" else cleaned.lower()

    return cleaned, scope


def _strip_leading_fillers(entity: str) -> str:
    return re.sub(
        r"^(?:we|team|they|currently|now|maybe|probably|the)\s+",
        "",
        entity.strip(),
        flags=re.IGNORECASE,
    ).strip()


def _strip_temporal_tail(value: str) -> str:
    return re.sub(
        r"\s+\b(?:yesterday|last week|last month|\d+\s+days?\s+ago)\b.*$",
        "",
        value,
        flags=re.IGNORECASE,
    ).strip()


def _normalize_log_attribute(raw_attr: str, value: str = "") -> Optional[str]:
    """Normalize a technology/attribute token, appending _version for versioned frameworks."""
    cleaned = raw_attr.strip()
    if not cleaned:
        return None
    direct = normalize_attribute(cleaned)
    if not direct:
        return None
    if direct in ATTRIBUTE_REGISTRY:
        return direct
    val_clean = value.strip().lstrip("vV")
    if not direct.endswith("_version") and re.match(r"^\d+(?:\.\d+)*$", val_clean):
        return normalize_attribute(f"{cleaned}_version") or direct
    return direct


def _clean_migration_token(attr_raw: str, val_raw: str) -> str:
    val = val_raw.strip().rstrip(".!;")
    attr_prefix = attr_raw.strip()
    if attr_prefix and val.lower().startswith(attr_prefix.lower() + " "):
        val = val[len(attr_prefix) + 1 :].strip()
    if re.match(r"^v\d+(?:\.\d+)*$", val, re.IGNORECASE):
        val = val[1:]
    return val


def extract_migration_old_value(text: str) -> Optional[str]:
    """Extract the stated previous value from a migration 'from X to Y' statement, if any."""
    stripped = text.strip()
    if not stripped:
        return None
    m1 = _UPGRADE_FROM_TO_PATTERN.match(stripped)
    if m1:
        old_val = (m1.group("old_val") or "").strip()
        return old_val[1:] if re.match(r"^v\d+(?:\.\d+)*$", old_val, re.IGNORECASE) else (old_val or None)
    m2 = _LOG_ATTR_MIGRATION_FROM_TO_PATTERN.match(stripped)
    if m2:
        cleaned = _clean_migration_token(m2.group("attr"), m2.group("old_val"))
        return cleaned or None
    return None


def extract_rules(
    text: str,
    ingest_timestamp: Optional[str] = None,
    source: Optional[str] = None,
) -> list[Fact]:
    """Extract structured Fact(s) deterministically using regex and keyword rules."""
    _validate_automated_source(source)
    stripped = text.strip()
    if not stripped:
        return []

    hedged = bool(_HEDGE_PATTERN.search(stripped))
    confidence = 0.35 if hedged else 0.85
    resolved_ts = resolve_relative_timestamp(stripped, ingest_timestamp)
    if resolved_ts is None:
        resolved_ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    dep_match = _DEPENDENCY_PATTERN.match(stripped)
    if dep_match:
        from_entity, scope = _extract_scope(stripped, dep_match.group("from_entity"))
        to_entity = dep_match.group("to_entity").strip()
        note = dep_match.group("note")
        return [
            Fact(
                entity=from_entity,
                entity_type=infer_entity_type(from_entity),
                attribute="depends_on",
                value=to_entity,
                scope=scope,
                timestamp=resolved_ts,
                hedged=hedged,
                confidence=confidence,
                relation="depends_on",
                compatibility_note=note.strip() if note else None,
                source=source,
                raw_text=stripped,
                extractor="rules",
            )
        ]

    loc_match = _PERSON_LOCATION_PATTERN.match(stripped)
    if loc_match:
        person = (loc_match.group("person") or "User").strip()
        location = _strip_temporal_tail(loc_match.group("location"))
        return [
            Fact(
                entity=person,
                entity_type="person",
                attribute="location",
                value=location,
                scope="global",
                timestamp=resolved_ts,
                hedged=hedged,
                confidence=confidence,
                source=source,
                raw_text=stripped,
                extractor="rules",
            )
        ]

    job_match = _PERSON_JOB_PATTERN.match(stripped)
    if job_match:
        person = (job_match.group("person") or "User").strip()
        job = _strip_temporal_tail(job_match.group("job"))
        return [
            Fact(
                entity=person,
                entity_type="person",
                attribute="job",
                value=job,
                scope="global",
                timestamp=resolved_ts,
                hedged=hedged,
                confidence=confidence,
                source=source,
                raw_text=stripped,
                extractor="rules",
            )
        ]

    pref_match = _PERSON_PREF_PATTERN.match(stripped)
    if pref_match:
        person = (pref_match.group("person") or "User").strip()
        pref = _strip_temporal_tail(pref_match.group("pref"))
        return [
            Fact(
                entity=person,
                entity_type="person",
                attribute="preference",
                value=pref,
                scope="global",
                timestamp=resolved_ts,
                hedged=hedged,
                confidence=confidence,
                source=source,
                raw_text=stripped,
                extractor="rules",
            )
        ]

    from_to_match = _UPGRADE_FROM_TO_PATTERN.match(stripped)
    if from_to_match:
        raw_entity = _strip_leading_fillers(from_to_match.group("entity"))
        entity, scope = _extract_scope(stripped, raw_entity)
        tech = from_to_match.group("new_tech") or from_to_match.group("old_tech") or "python"
        attr = _normalize_log_attribute(tech, from_to_match.group("version")) or "version"
        val = from_to_match.group("version").lstrip("vV")
        return [
            Fact(
                entity=entity,
                entity_type=infer_entity_type(entity),
                attribute=attr,
                value=val,
                scope=scope,
                timestamp=resolved_ts,
                hedged=hedged,
                confidence=confidence,
                source=source,
                raw_text=stripped,
                extractor="rules",
            )
        ]

    attr_from_to_match = _LOG_ATTR_MIGRATION_FROM_TO_PATTERN.match(stripped)
    if attr_from_to_match:
        raw_entity = _strip_leading_fillers(attr_from_to_match.group("entity"))
        entity, scope = _extract_scope(stripped, raw_entity)
        explicit_scope = attr_from_to_match.group("scope")
        if explicit_scope:
            scope = "prod" if explicit_scope.lower() == "production" else explicit_scope.lower()
        raw_attr = attr_from_to_match.group("attr").strip()
        val = _clean_migration_token(raw_attr, attr_from_to_match.group("new_val"))
        attr = _normalize_log_attribute(raw_attr, val) or "version"
        if entity and attr and val:
            return [
                Fact(
                    entity=entity,
                    entity_type=infer_entity_type(entity),
                    attribute=attr,
                    value=val,
                    scope=scope,
                    timestamp=resolved_ts,
                    hedged=hedged,
                    confidence=confidence,
                    source=source,
                    raw_text=stripped,
                    extractor="rules",
                )
            ]

    log_state_match = _LOG_STATE_OR_UPGRADE_PATTERN.match(stripped)
    if log_state_match:
        raw_entity = _strip_leading_fillers(log_state_match.group("entity"))
        entity, scope = _extract_scope(stripped, raw_entity)
        explicit_scope = log_state_match.group("scope")
        if explicit_scope:
            scope = "prod" if explicit_scope.lower() == "production" else explicit_scope.lower()
        val = log_state_match.group("version").lstrip("vV")
        attr = _normalize_log_attribute(log_state_match.group("tech"), val) or "version"
        if entity and attr and val:
            return [
                Fact(
                    entity=entity,
                    entity_type=infer_entity_type(entity),
                    attribute=attr,
                    value=val,
                    scope=scope,
                    timestamp=resolved_ts,
                    hedged=hedged,
                    confidence=confidence,
                    source=source,
                    raw_text=stripped,
                    extractor="rules",
                )
            ]

    tech_match = _TECH_VERSION_PATTERN.search(stripped) or _HEDGED_UPGRADE_PATTERN.search(stripped)
    if tech_match:
        raw_entity = _strip_leading_fillers(tech_match.group("entity"))
        entity, scope = _extract_scope(stripped, raw_entity)
        attr = normalize_attribute(tech_match.group("tech")) or "version"
        val = tech_match.group("version").lstrip("v")
        return [
            Fact(
                entity=entity,
                entity_type=infer_entity_type(entity),
                attribute=attr,
                value=val,
                scope=scope,
                timestamp=resolved_ts,
                hedged=hedged,
                confidence=confidence,
                source=source,
                raw_text=stripped,
                extractor="rules",
            )
        ]

    kv_match = _INLINE_KV_PATTERN.match(stripped)
    if kv_match:
        entity, detected_scope = _extract_scope(stripped, kv_match.group("entity"))
        explicit_scope = kv_match.group("scope")
        scope = (
            "prod"
            if explicit_scope and explicit_scope.lower() == "production"
            else (explicit_scope.lower() if explicit_scope else detected_scope)
        )
        attr = normalize_attribute(kv_match.group("attr"))
        if attr:
            return [
                Fact(
                    entity=entity,
                    entity_type=infer_entity_type(entity),
                    attribute=attr,
                    value=kv_match.group("val").strip(),
                    scope=scope,
                    timestamp=resolved_ts,
                    hedged=hedged,
                    confidence=confidence,
                    source=source,
                    raw_text=stripped,
                    extractor="rules",
                )
            ]

    gen_match = _GENERIC_IS_PATTERN.match(stripped)
    if gen_match:
        entity, scope = _extract_scope(stripped, gen_match.group("entity"))
        attr = normalize_attribute(gen_match.group("attr"))
        val = _strip_temporal_tail(gen_match.group("val").strip())
        if entity and attr and val:
            return [
                Fact(
                    entity=entity,
                    entity_type=infer_entity_type(entity),
                    attribute=attr,
                    value=val,
                    scope=scope,
                    timestamp=resolved_ts,
                    hedged=hedged,
                    confidence=confidence,
                    source=source,
                    raw_text=stripped,
                    extractor="rules",
                )
            ]

    status_match = _ENTITY_STATUS_IS_PATTERN.match(stripped)
    if status_match:
        raw_entity = _strip_leading_fillers(status_match.group("entity"))
        entity, scope = _extract_scope(stripped, raw_entity)
        val = status_match.group("val").strip().lower()
        if entity and val and entity.lower() not in ("it", "this", "that", "there"):
            return [
                Fact(
                    entity=entity,
                    entity_type=infer_entity_type(entity),
                    attribute="status",
                    value=val,
                    scope=scope,
                    timestamp=resolved_ts,
                    hedged=hedged,
                    confidence=confidence,
                    source=source,
                    raw_text=stripped,
                    extractor="rules",
                )
            ]

    return [
        Fact(
            entity=None,
            attribute=None,
            value=None,
            scope="global",
            timestamp=resolved_ts,
            hedged=hedged,
            confidence=0.0,
            source=source,
            raw_text=stripped,
            extractor="rules",
        )
    ]


def extract_with_gemini(
    text: str,
    ingest_timestamp: Optional[str] = None,
    source: Optional[str] = None,
    client: Optional[Any] = None,
) -> list[Fact]:
    """Call Gemini (google-genai) for structured JSON fact extraction with Pydantic retry."""
    _validate_automated_source(source)
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if client is None:
        if genai is None:
            raise RuntimeError("google-genai package is not installed.")
        if api_key in _PLACEHOLDER_KEYS:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        client = genai.Client(api_key=api_key)

    ts_ref = ingest_timestamp or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    prompt = (
        "Extract structured factual assertions from the input text into JSON.\n"
        "Rules:\n"
        "- NEVER decide replace/modify/coexist/reject. Only extract facts.\n"
        "- Normalize attribute names to snake_case (python_version, node_version, postgres_version, os, "
        "location, job, preference, status, owner, installed_package, open_port, depends_on).\n"
        "- If the statement expresses uncertainty/future intent (might, may, plan to, considering), set hedged=true and confidence<=0.4.\n"
        "- Resolve relative dates (e.g. 'last week', 'yesterday') against the ingest timestamp.\n"
        "- If there is no meaningful extractable fact (e.g. 'I use a ps5'), return facts: [].\n"
        f"Ingest timestamp: {ts_ref}\n"
        f"Text: {text}\n"
    )

    last_error: Optional[Exception] = None
    for attempt in range(2):
        try:
            gen_config = (
                types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_LLMExtractedFactList,
                )
                if types is not None
                else None
            )
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=gen_config,
            )
            raw_json = (response.text or "").strip()
            parsed_obj = json.loads(raw_json)
            if isinstance(parsed_obj, list):
                parsed_obj = {"facts": parsed_obj}
            validated = _LLMExtractedFactList.model_validate(parsed_obj)

            hedged_in_text = bool(_HEDGE_PATTERN.search(text))
            resolved_default_ts = resolve_relative_timestamp(text, ts_ref) or ts_ref
            if not validated.facts:
                return [
                    Fact(
                        entity=None,
                        attribute=None,
                        value=None,
                        timestamp=resolved_default_ts,
                        hedged=hedged_in_text,
                        confidence=0.0,
                        source=source,
                        raw_text=text,
                        extractor="llm",
                    )
                ]

            facts: list[Fact] = []
            for item in validated.facts:
                attr = normalize_attribute(item.attribute) if item.attribute else None
                hedged = bool(item.hedged or hedged_in_text)
                conf = min(item.confidence, 0.4) if hedged else item.confidence
                facts.append(
                    Fact(
                        entity=item.entity,
                        entity_type=item.entity_type,
                        attribute=attr,
                        value=item.value,
                        scope=(item.scope or "global").lower(),
                        timestamp=item.timestamp or resolved_default_ts,
                        hedged=hedged,
                        confidence=conf,
                        relation=item.relation,
                        compatibility_note=item.compatibility_note,
                        source=source,
                        raw_text=text,
                        extractor="llm",
                    )
                )
            return facts
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            logger.warning("Gemini extraction attempt %d failed: %s", attempt + 1, exc)
            prompt += f"\nPrevious JSON output was invalid ({exc}). Return valid JSON matching schema."

    raise RuntimeError(f"Gemini extraction failed after retry: {last_error}")


def extract_facts(
    text: str,
    ingest_timestamp: Optional[str] = None,
    source: Optional[str] = None,
    use_llm: bool = True,
) -> tuple[list[Fact], ExtractorKind]:
    """Try Gemini extraction when enabled and keyed, falling back silently to rules."""
    _validate_automated_source(source)
    if use_llm and is_gemini_active():
        try:
            facts = extract_with_gemini(
                text=text,
                ingest_timestamp=ingest_timestamp,
                source=source,
            )
            for f in facts:
                f.is_manual_override = False
                if (f.source or "").strip().lower() == "manual_override":
                    raise ValueError("LLM response attempted to impersonate manual_override.")
                if f.extractor == "manual":
                    f.extractor = "llm"
            return facts, "llm"
        except ValueError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.info("Falling back to rule-based extractor: %s", exc)

    return extract_rules(text=text, ingest_timestamp=ingest_timestamp, source=source), "rules"
