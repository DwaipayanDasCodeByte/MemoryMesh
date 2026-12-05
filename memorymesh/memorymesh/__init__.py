"""MemoryMesh: conflict-aware long-term AI memory system."""

from memorymesh.config import ATTRIBUTE_REGISTRY, GEMINI_MODEL, MANUAL_OVERRIDE_SOURCE, SOURCE_TRUST
from memorymesh.db import verify_database_integrity
from memorymesh.evaluation import (
    compute_data_fingerprint,
    evaluate_input_formats,
    evaluate_suite,
    invalidate_evaluation_cache,
    run_evaluation,
    run_my_data_evaluation,
)
from memorymesh.models import ConflictCase, Decision, Fact, MemoryRecord
from memorymesh.pipeline import ingest, manual_override, undo_manual_override
from memorymesh.retrieval import answer, query_memory

__all__ = [
    "ATTRIBUTE_REGISTRY",
    "ConflictCase",
    "Decision",
    "Fact",
    "GEMINI_MODEL",
    "MANUAL_OVERRIDE_SOURCE",
    "MemoryRecord",
    "SOURCE_TRUST",
    "answer",
    "compute_data_fingerprint",
    "evaluate_input_formats",
    "evaluate_suite",
    "ingest",
    "invalidate_evaluation_cache",
    "manual_override",
    "query_memory",
    "run_evaluation",
    "run_my_data_evaluation",
    "undo_manual_override",
    "verify_database_integrity",
]
