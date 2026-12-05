"""Scripted conflict-aware memory demo scenarios (1-12) and final verification queries."""

from typing import Any

SCENARIOS: list[dict[str, Any]] = [
    {
        "id": 1,
        "title": "Baseline config fact",
        "steps": [
            {
                "raw_input": "Server A uses Python 3.10",
                "source": "config_file",
                "timestamp": "2026-01-10T09:00:00",
                "input_type": "text",
                "expected_action": "ADD",
            }
        ],
    },
    {
        "id": 2,
        "title": "Newer deploy log supersedes baseline",
        "steps": [
            {
                "raw_input": "Server A migrated to Python 3.12",
                "source": "deploy_log",
                "timestamp": "2026-06-10T10:00:00",
                "input_type": "text",
                "expected_action": "REPLACE",
            }
        ],
    },
    {
        "id": 3,
        "title": "Stale low-trust chat message rejected",
        "steps": [
            {
                "raw_input": "Server A uses Python 3.9",
                "source": "chat_message",
                "timestamp": "2026-02-01T11:00:00",
                "input_type": "text",
                "expected_action": "REJECT",
            }
        ],
    },
    {
        "id": 4,
        "title": "Different environment scope coexists",
        "steps": [
            {
                "raw_input": "Staging uses Python 3.10",
                "source": "engineer_note",
                "timestamp": "2026-07-01T12:00:00",
                "input_type": "text",
                "expected_action": "COEXIST",
            }
        ],
    },
    {
        "id": 5,
        "title": "Hedged future intent stored as PLAN",
        "steps": [
            {
                "raw_input": "We might upgrade Server A to Python 3.13",
                "source": "meeting_notes",
                "timestamp": "2026-07-05T14:00:00",
                "input_type": "text",
                "expected_action": "PLAN",
            }
        ],
    },
    {
        "id": 6,
        "title": "Paraphrased duplicate merges provenance",
        "steps": [
            {
                "raw_input": "Server A is running Python 3.12",
                "source": "engineer_note",
                "timestamp": "2026-08-01T15:00:00",
                "input_type": "text",
                "expected_action": "REJECT",
                "expect_provenance_merge": True,
            }
        ],
    },
    {
        "id": 7,
        "title": "Dependency edge added to memory graph",
        "steps": [
            {
                "raw_input": "App B depends on Server A",
                "source": "architecture_doc",
                "timestamp": "2026-07-10T08:00:00",
                "input_type": "text",
                "expected_action": "ADD",
            }
        ],
    },
    {
        "id": 8,
        "title": "Upgrade emits downstream dependency warning",
        "steps": [
            {
                "raw_input": "Server A migrated to Python 3.13",
                "source": "deploy_log",
                "timestamp": "2026-09-01T10:00:00",
                "input_type": "text",
                "expected_action": "REPLACE",
                "expected_warning_entity": "App B",
            }
        ],
    },
    {
        "id": 9,
        "title": "Equal trust and timestamp triggers conflict",
        "steps": [
            {
                "raw_input": "Server C uses Node 18",
                "source": "engineer_note",
                "timestamp": "2026-09-05T12:00:00",
                "input_type": "text",
                "expected_action": "ADD",
            },
            {
                "raw_input": "Server C uses Node 20",
                "source": "engineer_note",
                "timestamp": "2026-09-05T12:00:00",
                "input_type": "text",
                "expected_action": "FLAG_CONFLICT",
            },
        ],
    },
    {
        "id": 10,
        "title": "Old chat key-value rejected as stale",
        "steps": [
            {
                "raw_input": "Server A python=3.8",
                "source": "chat_message",
                "timestamp": "2025-12-01T09:00:00",
                "input_type": "text",
                "expected_action": "REJECT",
            }
        ],
    },
    {
        "id": 11,
        "title": "Personal memory location update",
        "steps": [
            {
                "raw_input": "I live in Pune",
                "source": "engineer_note",
                "timestamp": "2026-01-05T09:00:00",
                "input_type": "text",
                "expected_action": "ADD",
            },
            {
                "raw_input": "I moved to Hyderabad",
                "source": "engineer_note",
                "timestamp": "2026-08-15T09:00:00",
                "input_type": "text",
                "expected_action": "REPLACE",
            },
        ],
    },
    {
        "id": 12,
        "title": "Unstructured noise rejected without creating Unknown",
        "steps": [
            {
                "raw_input": "I use a ps5",
                "source": "chat_message",
                "timestamp": "2026-09-10T10:00:00",
                "input_type": "text",
                "expected_action": "REJECT",
                "forbid_entity": "Unknown",
            }
        ],
    },
    {
        "id": 13,
        "title": "Refinement update modifies existing memory value",
        "steps": [
            {
                "raw_input": "Server D uses Postgres 15",
                "source": "architecture_doc",
                "timestamp": "2026-09-12T09:00:00",
                "input_type": "text",
                "expected_action": "ADD",
            },
            {
                "raw_input": "Server D uses Postgres 15.4",
                "source": "config_file",
                "timestamp": "2026-09-13T10:00:00",
                "input_type": "text",
                "expected_action": "MODIFY",
            },
        ],
    },
]

