"""Phase 6 tests: Gemini extractor validation, retry, and fallback (mocked; no live API calls)."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from memorymesh.extractor import extract_facts, extract_with_gemini, is_gemini_active


class _FakeModels:
    def __init__(self, payloads: list[str]):
        self._payloads = list(payloads)
        self.calls = 0

    def generate_content(self, **_kwargs):
        self.calls += 1
        text = self._payloads.pop(0)
        return SimpleNamespace(text=text)


class _FakeClient:
    def __init__(self, payloads: list[str]):
        self.models = _FakeModels(payloads)


def test_fallback_when_api_key_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert is_gemini_active() is False
    facts, extractor_used = extract_facts(
        "Server A uses Python 3.10",
        ingest_timestamp="2026-01-10",
        source="config_file",
        use_llm=True,
    )
    assert extractor_used == "rules"
    assert facts[0].entity == "Server A"
    assert facts[0].attribute == "python_version"
    assert facts[0].extractor == "rules"


def test_gemini_retries_once_and_validates() -> None:
    good_payload = json.dumps(
        {
            "facts": [
                {
                    "entity": "Server A",
                    "entity_type": "server",
                    "attribute": "python",
                    "value": "3.12",
                    "scope": "global",
                    "hedged": False,
                    "confidence": 0.92,
                }
            ]
        }
    )
    fake = _FakeClient(["not-json", good_payload])
    facts = extract_with_gemini(
        "Server A uses Python 3.12",
        ingest_timestamp="2026-06-10",
        source="deploy_log",
        client=fake,
    )
    assert fake.models.calls == 2
    assert len(facts) == 1
    assert facts[0].attribute == "python_version"
    assert facts[0].extractor == "llm"


def test_extract_facts_falls_back_on_gemini_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-key")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("API unavailable")

    monkeypatch.setattr("memorymesh.extractor.extract_with_gemini", _boom)
    facts, extractor_used = extract_facts(
        "Server A migrated to Python 3.12",
        ingest_timestamp="2026-06-10",
        source="deploy_log",
        use_llm=True,
    )
    assert extractor_used == "rules"
    assert facts[0].value == "3.12"
