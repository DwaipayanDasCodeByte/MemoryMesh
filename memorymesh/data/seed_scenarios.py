"""Seed demo scenarios for MemoryMesh with expected contradiction-engine outcomes."""

from typing import Any

SEED_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": 1,
        "name": "Initial baseline fact",
        "steps": [
            {
                "raw_input": "Server A uses Python 3.10",
                "source": "config_file",
                "timestamp": "2026-01-15T00:00:00",
                "expected_action": "ADD",
            }
        ],
    },
    {
        "id": 2,
        "name": "Upgrade via deploy log",
        "steps": [
            {
                "raw_input": "Server A migrated to Python 3.12",
                "source": "deploy_log",
                "timestamp": "2026-06-10T00:00:00",
                "expected_action": "REPLACE",
            }
        ],
    },
    {
        "id": 3,
        "name": "Stale low-trust chat message",
        "steps": [
            {
                "raw_input": "Server A uses Python 3.9",
                "source": "chat_message",
                "timestamp": "2026-02-10T00:00:00",
                "expected_action": "REJECT",
            }
        ],
    },
    {
        "id": 4,
        "name": "Different scope / entity context",
        "steps": [
            {
                "raw_input": "Staging uses Python 3.10",
                "source": "engineer_note",
                "timestamp": "2026-07-01T00:00:00",
                "expected_action": "COEXIST",
            }
        ],
    },
    {
        "id": 5,
        "name": "Hedged future plan",
        "steps": [
            {
                "raw_input": "We might upgrade Server A to Python 3.13",
                "source": "meeting_notes",
                "timestamp": "2026-07-05T00:00:00",
                "expected_action": "PLAN",
            }
        ],
    },
    {
        "id": 6,
        "name": "Duplicate fact with different wording",
        "steps": [
            {
                "raw_input": "Server A is running Python 3.12",
                "source": "engineer_note",
                "timestamp": "2026-08-01T00:00:00",
                "expected_action": "REJECT",
            }
        ],
    },
    {
        "id": 7,
        "name": "Equal trust and timestamp conflict",
        "steps": [
            {
                "raw_input": "Database X uses Postgres 15",
                "source": "architecture_doc",
                "timestamp": "2026-07-15T12:00:00",
                "expected_action": "ADD",
            },
            {
                "raw_input": "Database X uses Postgres 16",
                "source": "architecture_doc",
                "timestamp": "2026-07-15T12:00:00",
                "expected_action": "FLAG_CONFLICT",
            },
        ],
    },
    {
        "id": 8,
        "name": "Dependency edge and REPLACE impact warning",
        "steps": [
            {
                "raw_input": "App B depends on Server A",
                "source": "architecture_doc",
                "timestamp": "2026-08-10T00:00:00",
                "expected_action": "ADD",
            },
            {
                "raw_input": "Server A migrated to Python 3.14",
                "source": "config_file",
                "timestamp": "2026-09-01T00:00:00",
                "expected_action": "REPLACE",
                "expected_warning_entity": "App B",
            },
        ],
    },
]
