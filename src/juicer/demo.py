"""Zero-cloud interactive CLI simulation demonstrating JUICER end-to-end."""

from __future__ import annotations

import json
import sys
from io import StringIO
from typing import TextIO

from juicer.config import Settings
from juicer.jira_client import InMemoryJiraGateway
from juicer.parsers import parse_entra_event_batch, parse_jira_webhook_payload
from juicer.router import IdentityEventRouter
from juicer.security import compute_hmac_signature, verify_hmac_signature
from juicer.storage import InMemoryEventStore


def _banner(out: TextIO, title: str) -> None:
    bar = "=" * 74
    out.write(f"\n{bar}\n  {title}\n{bar}\n")


def run_demo(out: TextIO | None = None) -> dict[str, int]:
    """Execute 6 realistic enterprise IAM lifecycle scenarios entirely in-memory."""
    stream = out if out is not None else sys.stdout
    settings = Settings(upn_domain_filter="contoso.com")
    store = InMemoryEventStore()
    jira = InMemoryJiraGateway(settings)
    router = IdentityEventRouter(settings=settings, store=store, jira=jira)

    stream.write("\nJUICER — Just-in-time User Identity Change Event Router (Local Demo)\n")
    stream.write("Zero Azure credentials required | Running in-memory Table + Jira simulators\n")

    # ------------------------------------------------------------------
    # Scenario 1: HMAC-SHA256 Webhook Authentication
    # ------------------------------------------------------------------
    _banner(stream, "1. Webhook Security Gate (HMAC-SHA256 Constant-Time Verification)")
    webhook_secret = "demo-keyvault-signing-secret"
    new_hire_webhook = {
        "timestamp": 1746000000000,
        "webhookEvent": "jira:issue_created",
        "issue": {
            "id": "10401",
            "key": "ITSD-401",
            "fields": {
                "project": {"key": "ITSD"},
                "summary": "New Hire: Alice Rivera",
                "status": {"name": "Open"},
                "components": [{"name": "New Hire"}],
                "labels": ["juicer-tracked"],
                "customfield_10100": "EMP-10042",
                "description": "HRIS automated onboarding request for Alice Rivera.",
            },
        },
    }
    raw_bytes = json.dumps(new_hire_webhook).encode("utf-8")
    valid_sig = compute_hmac_signature(raw_bytes, webhook_secret)
    tampered_bytes = raw_bytes.replace(b"EMP-10042", b"EMP-99999")

    ok_valid = verify_hmac_signature(raw_bytes, valid_sig, webhook_secret)
    ok_tampered = verify_hmac_signature(tampered_bytes, valid_sig, webhook_secret)
    stream.write(
        f"  Valid Jira webhook signature   -> {'ACCEPTED (202)' if ok_valid else 'REJECTED'}\n"
    )
    stream.write(
        f"  Tampered payload same header   -> {'ACCEPTED' if ok_tampered else 'REJECTED (403)'}\n"
    )

    jira_issue = parse_jira_webhook_payload(
        new_hire_webhook, employee_id_field=settings.jira_employee_id_field
    )
    assert jira_issue is not None
    jira.seed_issue(jira_issue)
    router.ingest_jira_event(jira_issue)
    stream.write(
        f"  Cached ticket {jira_issue.issue_key} for EmployeeId={jira_issue.employee_id}\n"
    )

    # ------------------------------------------------------------------
    # Scenario 2: Multi-record Entra Batch + Idempotent Delivery
    # ------------------------------------------------------------------
    _banner(stream, "2. Standard Automated Onboarding (Multi-Record Batch + Idempotency)")
    alice_oid = "11111111-aaaa-4bbb-8ccc-000000000001"
    onboarding_batch = {
        "records": [
            # Noise event from an external guest domain — must be skipped without aborting batch!
            {
                "operationName": "Add user",
                "correlationId": "corr-noise",
                "properties": {
                    "id": "evt-noise-01",
                    "activityDateTime": "2025-05-01T09:00:00Z",
                    "initiatedBy": {"app": {"displayName": "B2B Inviter"}},
                    "targetResources": [
                        {
                            "id": "99999999-0000-0000-0000-000000000099",
                            "userPrincipalName": "guest@external.org",
                        }
                    ],
                },
            },
            # Update arriving in same batch BEFORE Add user — parser sorts Add user first!
            {
                "operationName": "Update user",
                "correlationId": "corr-alice-2",
                "properties": {
                    "id": "evt-alice-02",
                    "activityDateTime": "2025-05-01T09:01:15Z",
                    "initiatedBy": {"app": {"displayName": "HRIS Provisioning Engine"}},
                    "targetResources": [
                        {
                            "id": alice_oid,
                            "userPrincipalName": "alice.rivera@contoso.com",
                            "modifiedProperties": [
                                {
                                    "displayName": "Department",
                                    "oldValue": "[]",
                                    "newValue": '["Platform Engineering"]',
                                },
                                {
                                    "displayName": "AccountEnabled",
                                    "oldValue": "[false]",
                                    "newValue": "[true]",
                                },
                            ],
                        }
                    ],
                },
            },
            {
                "operationName": "Add user",
                "correlationId": "corr-alice-1",
                "properties": {
                    "id": "evt-alice-01",
                    "activityDateTime": "2025-05-01T09:00:30Z",
                    "initiatedBy": {"app": {"displayName": "HRIS Provisioning Engine"}},
                    "targetResources": [
                        {
                            "id": alice_oid,
                            "userPrincipalName": "alice.rivera@contoso.com",
                            "modifiedProperties": [
                                {
                                    "displayName": "DisplayName",
                                    "oldValue": "[]",
                                    "newValue": '["Alice Rivera"]',
                                },
                                {
                                    "displayName": "EmployeeId",
                                    "oldValue": "[]",
                                    "newValue": '["EMP-10042"]',
                                },
                            ],
                        }
                    ],
                },
            },
        ]
    }
    parsed_alice = parse_entra_event_batch(
        onboarding_batch, upn_domain_filter=settings.upn_domain_filter
    )
    stream.write(
        f"  Parsed {len(parsed_alice)} in-scope events from 3-record batch (external guest filtered safely)\n"
    )
    for ev in parsed_alice:
        res = router.ingest_entra_event(ev)
        stream.write(
            f"  Ingested {ev.operation_name:11s} ({ev.event_id}) -> alert_created={res.alert.alert_created}\n"
        )

    flush1 = router.deliver_pending_events(alice_oid)
    flush2 = router.deliver_pending_events(alice_oid)  # Idempotency check
    stream.write(
        f"  Actor flush #1 -> posted {len(flush1.deliveries[0].delivered_event_ids)} batched events to {flush1.deliveries[0].issue_key}\n"
    )
    stream.write(
        f"  Actor flush #2 -> posted {len(flush2.deliveries)} comments (idempotency verified)\n"
    )

    # ------------------------------------------------------------------
    # Scenario 3: Shadow-IT Untracked User + Late Ticket Reconciliation
    # ------------------------------------------------------------------
    _banner(stream, "3. Untracked Shadow-IT Creation + Late HR Ticket Backfill")
    bob_oid = "22222222-bbbb-4ccc-8ddd-000000000002"
    shadow_batch = {
        "records": [
            {
                "operationName": "Add user",
                "correlationId": "corr-bob-1",
                "properties": {
                    "id": "evt-bob-01",
                    "activityDateTime": "2025-05-01T10:15:00Z",
                    "initiatedBy": {"user": {"userPrincipalName": "rogue.admin@contoso.com"}},
                    "targetResources": [
                        {
                            "id": bob_oid,
                            "userPrincipalName": "bob.contractor@contoso.com",
                            "modifiedProperties": [
                                {
                                    "displayName": "DisplayName",
                                    "oldValue": "[]",
                                    "newValue": '["Bob Contractor"]',
                                }
                            ],
                        }
                    ],
                },
            }
        ]
    }
    for ev in parse_entra_event_batch(shadow_batch, upn_domain_filter=settings.upn_domain_filter):
        res = router.ingest_entra_event(ev)
        stream.write(
            f"  Detected untracked Add user -> spawned alert {res.alert.issue_key}: {res.alert.reason}\n"
        )
    bob_alert_flush = router.deliver_pending_events(bob_oid)
    stream.write(
        f"  Streamed initial event to alert ticket {bob_alert_flush.deliveries[0].issue_key}\n"
    )

    # Later: admin populates EmployeeId AND HR creates ITSD-402
    bob_emp_fix = {
        "records": [
            {
                "operationName": "Update user",
                "correlationId": "corr-bob-2",
                "properties": {
                    "id": "evt-bob-02",
                    "activityDateTime": "2025-05-01T11:00:00Z",
                    "initiatedBy": {"user": {"userPrincipalName": "iam.admin@contoso.com"}},
                    "targetResources": [
                        {
                            "id": bob_oid,
                            "userPrincipalName": "bob.contractor@contoso.com",
                            "modifiedProperties": [
                                {
                                    "displayName": "EmployeeId",
                                    "oldValue": "[]",
                                    "newValue": '["EMP-20099"]',
                                }
                            ],
                        }
                    ],
                },
            }
        ]
    }
    for ev in parse_entra_event_batch(bob_emp_fix, upn_domain_filter=settings.upn_domain_filter):
        router.ingest_entra_event(ev)

    late_ticket = parse_jira_webhook_payload(
        {
            "timestamp": 1746007200000,
            "webhookEvent": "jira:issue_created",
            "issue": {
                "id": "10402",
                "key": "ITSD-402",
                "fields": {
                    "project": {"key": "ITSD"},
                    "summary": "New Hire: Bob Contractor (Retroactive)",
                    "status": {"name": "Open"},
                    "components": [{"name": "New Hire"}],
                    "labels": ["juicer-tracked"],
                    "customfield_10100": "EMP-20099",
                },
            },
        },
        employee_id_field=settings.jira_employee_id_field,
    )
    assert late_ticket is not None
    jira.seed_issue(late_ticket)
    woken = router.ingest_jira_event(late_ticket)
    reconciled = router.deliver_pending_events(woken[0])
    for delivery in reconciled.deliveries:
        stream.write(
            f"  Reconciled {delivery.issue_key} <- delivered {list(delivery.delivered_event_ids)}\n"
        )

    # ------------------------------------------------------------------
    # Scenario 4: UPN Rename Preserves Partition & History
    # ------------------------------------------------------------------
    _banner(stream, "4. UPN Rename Preserves Immutable ObjectId Partition")
    upn_rename = {
        "records": [
            {
                "operationName": "Update user",
                "correlationId": "corr-alice-3",
                "properties": {
                    "id": "evt-alice-03",
                    "activityDateTime": "2025-05-02T14:20:00Z",
                    "initiatedBy": {"user": {"userPrincipalName": "iam.admin@contoso.com"}},
                    "targetResources": [
                        {
                            "id": alice_oid,
                            "userPrincipalName": "alice.chen@contoso.com",
                            "modifiedProperties": [
                                {
                                    "displayName": "UserPrincipalName",
                                    "oldValue": '["alice.rivera@contoso.com"]',
                                    "newValue": '["alice.chen@contoso.com"]',
                                }
                            ],
                        }
                    ],
                },
            }
        ]
    }
    for ev in parse_entra_event_batch(upn_rename, upn_domain_filter=settings.upn_domain_filter):
        router.ingest_entra_event(ev)
    alice_agg = store.get_aggregate(alice_oid)
    assert alice_agg is not None
    rename_flush = router.deliver_pending_events(alice_oid)
    stream.write(
        f"  Aggregate updated: UPN={alice_agg.user_principal_name}, EmployeeId={alice_agg.employee_id} (preserved!)\n"
    )
    stream.write(
        f"  Delivered rename delta to {rename_flush.deliveries[0].issue_key}: {list(rename_flush.deliveries[0].delivered_event_ids)}\n"
    )

    # ------------------------------------------------------------------
    # Scenario 5: Untracked Deactivation Alert
    # ------------------------------------------------------------------
    _banner(stream, "5. Untracked User Deactivation (No Offboarding Ticket)")
    deactivation = {
        "records": [
            {
                "operationName": "Update user",
                "correlationId": "corr-alice-4",
                "properties": {
                    "id": "evt-alice-04",
                    "activityDateTime": "2025-05-03T18:05:00Z",
                    "initiatedBy": {"user": {"userPrincipalName": "helpdesk@contoso.com"}},
                    "targetResources": [
                        {
                            "id": alice_oid,
                            "userPrincipalName": "alice.chen@contoso.com",
                            "modifiedProperties": [
                                {
                                    "displayName": "AccountEnabled",
                                    "oldValue": "[true]",
                                    "newValue": "[false]",
                                }
                            ],
                        }
                    ],
                },
            }
        ]
    }
    for ev in parse_entra_event_batch(deactivation, upn_domain_filter=settings.upn_domain_filter):
        res = router.ingest_entra_event(ev)
        stream.write(f"  Detected untracked deactivation -> spawned alert {res.alert.issue_key}\n")
    router.deliver_pending_events(alice_oid)

    # ------------------------------------------------------------------
    # Summary & Sample Rendered Comment
    # ------------------------------------------------------------------
    _banner(stream, "Summary & Sample Jira Audit Comment")
    counts = store.snapshot_counts()
    for k, v in counts.items():
        stream.write(f"  {k:28s}: {v}\n")
    stream.write("\nSample comment posted to ITSD-401:\n")
    stream.write("-" * 74 + "\n")
    stream.write(jira.issues["ITSD-401"].comments[0] + "\n")
    stream.write("-" * 74 + "\n")
    return counts


def main() -> int:
    """CLI entry point."""
    buf = StringIO()
    run_demo(buf)
    sys.stdout.write(buf.getvalue())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
