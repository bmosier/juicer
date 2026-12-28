"""Tests for storage partitioning, aggregate merges, and idempotent delivery tracking."""

from __future__ import annotations

import unittest

from juicer.models import NormalizedEntraEvent
from juicer.storage import InMemoryEventStore, delivery_column_name


class TestStorage(unittest.TestCase):
    def test_aggregate_merge_preserves_employee_id_across_updates(self) -> None:
        store = InMemoryEventStore()
        add_ev = NormalizedEntraEvent(
            event_id="evt-1",
            correlation_id="c1",
            operation_name="Add user",
            activity_datetime="2025-05-01T09:00:00Z",
            user_object_id="oid-1",
            user_principal_name="alice@contoso.com",
            actor_type="app",
            actor_display="HRIS",
            employee_id_new="EMP-100",
        )
        store.upsert_entra_event(add_ev)

        # Follow-up UPN rename does NOT include EmployeeId — must not wipe it!
        rename_ev = NormalizedEntraEvent(
            event_id="evt-2",
            correlation_id="c2",
            operation_name="Update user",
            activity_datetime="2025-05-01T10:00:00Z",
            user_object_id="oid-1",
            user_principal_name="alice.new@contoso.com",
            actor_type="user",
            actor_display="admin@contoso.com",
            upn_new="alice.new@contoso.com",
            upn_old="alice@contoso.com",
        )
        agg = store.upsert_entra_event(rename_ev)
        self.assertEqual(agg.user_principal_name, "alice.new@contoso.com")
        self.assertEqual(agg.employee_id, "EMP-100")

    def test_idempotent_per_issue_delivery_tracking(self) -> None:
        store = InMemoryEventStore()
        for idx in (2, 1):
            store.upsert_entra_event(
                NormalizedEntraEvent(
                    event_id=f"evt-{idx}",
                    correlation_id=f"c-{idx}",
                    operation_name="Update user",
                    activity_datetime=f"2025-05-01T0{idx}:00:00Z",
                    user_object_id="oid-1",
                    user_principal_name="alice@contoso.com",
                    actor_type="app",
                    actor_display="HRIS",
                )
            )

        pending_a = store.list_undelivered_events("oid-1", "ITSD-1")
        # Must be returned chronologically.
        self.assertEqual([e.event_id for e in pending_a], ["evt-1", "evt-2"])

        store.mark_events_delivered("oid-1", ["evt-1", "evt-2"], "ITSD-1")
        self.assertEqual(store.list_undelivered_events("oid-1", "ITSD-1"), [])
        # A different issue (e.g. retroactive New Hire ticket) must still receive both events.
        pending_b = store.list_undelivered_events("oid-1", "ITSD-2")
        self.assertEqual([e.event_id for e in pending_b], ["evt-1", "evt-2"])

    def test_delivery_column_sanitization(self) -> None:
        self.assertEqual(delivery_column_name("ITSD-149133"), "Delivered_ITSD_149133")


if __name__ == "__main__":
    unittest.main()
