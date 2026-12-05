"""Central configuration constants, source trust rankings, attribute registry, and thresholds."""

import os
from typing import Literal, TypedDict

from memorymesh._compat import load_dotenv

load_dotenv()

GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
DEFAULT_DB_PATH: str = (
    os.getenv("MEMORYMESH_DB_PATH") or os.getenv("DATABASE_PATH") or "memorymesh.db"
)

MANUAL_OVERRIDE_SOURCE: str = "manual_override"

SOURCE_TRUST: dict[str, float] = {
    "manual_override": 1.0,
    "config_file": 1.0,
    "deploy_log": 0.9,
    "architecture_doc": 0.8,
    "engineer_note": 0.6,
    "meeting_notes": 0.5,
    "chat_message": 0.3,
}
DEFAULT_SOURCE_TRUST: float = 0.4


class AttributeSpec(TypedDict):
    cardinality: Literal["single", "multi"]
    synonyms: list[str]


ATTRIBUTE_REGISTRY: dict[str, AttributeSpec] = {
    "python_version": {
        "cardinality": "single",
        "synonyms": ["python", "py", "python version", "python_version", "py_version"],
    },
    "node_version": {
        "cardinality": "single",
        "synonyms": ["node", "nodejs", "node.js", "node version", "node_version"],
    },
    "postgres_version": {
        "cardinality": "single",
        "synonyms": ["postgres", "postgresql", "postgres version", "postgres_version", "pg"],
    },
    "os": {
        "cardinality": "single",
        "synonyms": ["os", "operating system", "operating_system", "distro"],
    },
    "location": {
        "cardinality": "single",
        "synonyms": ["location", "city", "lives in", "based in", "residence", "home"],
    },
    "job": {
        "cardinality": "single",
        "synonyms": ["job", "role", "title", "occupation", "position", "works as"],
    },
    "status": {
        "cardinality": "single",
        "synonyms": ["status", "state", "health", "lifecycle"],
    },
    "owner": {
        "cardinality": "single",
        "synonyms": ["owner", "maintainer", "lead", "team"],
    },
    "preference": {
        "cardinality": "multi",
        "synonyms": ["preference", "prefers", "likes", "favorite", "fav"],
    },
    "installed_package": {
        "cardinality": "multi",
        "synonyms": ["installed_package", "package", "pkg", "library", "module"],
    },
    "open_port": {
        "cardinality": "multi",
        "synonyms": ["open_port", "port", "listening_port", "tcp_port"],
    },
    "depends_on": {
        "cardinality": "multi",
        "synonyms": ["depends_on", "depends on", "requires", "upstream"],
    },
}

# Decision engine & resolution thresholds
ENTITY_FUZZY_THRESHOLD: float = 0.86
ENTITY_SUGGESTION_MIN_SCORE: float = 0.80
ENTITY_SUGGESTION_MAX_SCORE: float = 0.95
CONFLICT_TIMESTAMP_TOLERANCE_SECONDS: int = 60
CONFLICT_TRUST_DIFF_THRESHOLD: float = 0.15
LOWER_TRUST_REJECT_THRESHOLD: float = 0.15
PROVENANCE_CONFIDENCE_BOOST: float = 0.05
PLAN_MAX_CONFIDENCE: float = 0.40


def normalize_attribute(raw_attr: str | None) -> str | None:
    """Map an attribute name or synonym through ATTRIBUTE_REGISTRY."""
    if raw_attr is None:
        return None
    cleaned = " ".join(raw_attr.strip().lower().replace("-", "_").split())
    if not cleaned:
        return None

    snake = cleaned.replace(" ", "_")
    if snake in ATTRIBUTE_REGISTRY:
        return snake

    for canonical, spec in ATTRIBUTE_REGISTRY.items():
        if cleaned in spec["synonyms"] or snake in spec["synonyms"]:
            return canonical

    return snake


def is_multi_valued(attribute: str) -> bool:
    """Return True if the canonical attribute allows multiple concurrent values."""
    spec = ATTRIBUTE_REGISTRY.get(attribute)
    if spec is None:
        return False
    return spec["cardinality"] == "multi"
