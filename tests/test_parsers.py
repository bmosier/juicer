"""Tests for Entra ID batch parsing and Jira webhook normalization."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from juicer.parsers import (
    extract_tracking_object_id,
    parse_entra_event_batch,
    parse_jira_webhook_payload,
    unwrap_entra_value,
)

FIXTURES = Path(__file__).parent / "fixtures"


class TestParsers(unittest.TestCase):
    def test_unwrap_entra_value_preserves_brackets_and_quotes(self) -> None:
        self.assertEqual(unwrap_entra_value('["EMP-123"]'), "EMP-123")
        self.assertEqual(unwrap_entra_value('"[Contractor] Jane"'), "[Contractor] Jane")
        self.assertEqual(unwrap_entra_value("[true]"), "true")
        self.assertIsNone(unwrap_entra_value("[]"))
        self.assertIsNone(unwrap_entra_value(None))
        self.assertIsNone(unwrap_entra_value('""'))

    def test_parse_fixture_add_user(self) -> None:
        payload = json.loads((FIXTURES / "entra_add_user_app.json").read_text())
        events = parse_entra_event_batch(payload, upn_domain_filter="contoso.com")
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev.user_object_id, "11111111-1111-4111-8111-111111111111")
        self.assertEqual(ev.employee_id_new, "EMP-5001")
        self.assertEqual(ev.actor_type, "app")
        self.assertEqual(ev.actor_display, "HRIS Provisioning Engine")
        self.assertTrue(ev.account_enabled_new)

    def test_batch_skips_filtered_records_without_aborting_remaining(self) -> None:
        """Regression test: non-matching records must `continue`, not `return`."""
        payload = {
            "records": [
                {
                    "operationName": "Update group",
                    "properties": {
                        "id": "evt-skip-op",
                        "targetResources": [{"id": "g1", "userPrincipalName": "x@contoso.com"}],
                    },
                },
                {
                    "operationName": "Add user",
                    "properties": {
                        "id": "evt-skip-domain",
                        "targetResources": [
                            {"id": "u-ext", "userPrincipalName": "guest@other.org"}
                        ],
                    },
                },
                {
                    "operationName": "Update user",
                    "time": "2025-05-01T09:05:00Z",
                    "properties": {
                        "id": "evt-valid-update",
                        "activityDateTime": "2025-05-01T09:05:00Z",
                        "targetResources": [
                            {
                                "id": "u1",
                                "userPrincipalName": "valid@contoso.com",
                                "modifiedProperties": [],
                            }
                        ],
                    },
                },
                {
                    "operationName": "Add user",
                    "time": "2025-05-01T09:01:00Z",
                    "properties": {
                        "id": "evt-valid-add",
                        "activityDateTime": "2025-05-01T09:01:00Z",
                        "targetResources": [
                            {
                                "id": "u1",
                                "userPrincipalName": "valid@contoso.com",
                                "modifiedProperties": [],
                            }
                        ],
                    },
                },
            ]
        }
        events = parse_entra_event_batch(payload, upn_domain_filter="contoso.com")
        # Add user must be ordered ahead of Update user, and neither skipped record may abort the batch.
        self.assertEqual([e.event_id for e in events], ["evt-valid-add", "evt-valid-update"])

    def test_malformed_upn_does_not_crash(self) -> None:
        payload = {
            "records": [
                {
                    "operationName": "Add user",
                    "properties": {
                        "id": "evt-bad-upn",
                        "targetResources": [{"id": "u1", "userPrincipalName": "not-an-email"}],
                    },
                },
                {
                    "operationName": "Add user",
                    "properties": {"id": "evt-no-target", "targetResources": []},
                },
            ]
        }
        self.assertEqual(parse_entra_event_batch(payload, upn_domain_filter="contoso.com"), [])

    def test_parse_jira_webhook_payload_and_tracking_id(self) -> None:
        payload = {
            "timestamp": 1746000000000,
            "webhookEvent": "jira:issue_updated",
            "issue": {
                "id": "55",
                "key": "IAMALERT-101",
                "fields": {
                    "project": {"key": "IAMALERT"},
                    "summary": "ALERT Untracked User Creation",
                    "status": {"name": "Open"},
                    "labels": ["juicer-tracked"],
                    "customfield_10100": "EMP-777",
                    "description": "juicer-tracking-id: 11111111-1111-4111-8111-111111111111\nDetails...",
                },
            },
        }
        parsed = parse_jira_webhook_payload(payload, employee_id_field="customfield_10100")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.issue_key, "IAMALERT-101")
        self.assertEqual(parsed.employee_id, "EMP-777")
        self.assertEqual(parsed.tracked_object_id, "11111111-1111-4111-8111-111111111111")
        self.assertIsNone(extract_tracking_object_id(None))


if __name__ == "__main__":
    unittest.main()
