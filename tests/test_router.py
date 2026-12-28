"""End-to-end router tests covering onboarding, shadow-IT alerts, reconciliation, and killswitch."""

from __future__ import annotations

import unittest

from juicer.config import Settings
from juicer.jira_client import InMemoryJiraGateway
from juicer.models import ModifiedProperty, NormalizedEntraEvent, NormalizedJiraEvent
from juicer.router import IdentityEventRouter
from juicer.storage import InMemoryEventStore


class TestIdentityEventRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(upn_domain_filter="contoso.com")
        self.store = InMemoryEventStore()
        self.jira = InMemoryJiraGateway(self.settings)
        self.router = IdentityEventRouter(
            settings=self.settings,
            store=self.store,
            jira=self.jira,
        )

    def _seed_ticket(
        self,
        key: str,
        *,
        employee_id: str | None = None,
        components: tuple[str, ...] = ("New Hire",),
        labels: tuple[str, ...] = ("juicer-tracked",),
    ) -> NormalizedJiraEvent:
        issue = NormalizedJiraEvent(
            issue_key=key,
            issue_id=key,
            webhook_event="jira:issue_created",
            timestamp_ms=1746000000000,
            summary=f"Ticket {key}",
            status="Open",
            project_key=self.settings.jira_service_desk_project,
            components=components,
            labels=labels,
            employee_id=employee_id,
        )
        self.jira.seed_issue(issue)
        self.router.ingest_jira_event(issue)
        return issue

    def test_tracked_new_hire_streams_without_alert(self) -> None:
        self._seed_ticket("ITSD-10", employee_id="EMP-10")
        ev = NormalizedEntraEvent(
            event_id="evt-10",
            correlation_id="c-10",
            operation_name="Add user",
            activity_datetime="2025-05-01T09:00:00Z",
            user_object_id="oid-10",
            user_principal_name="new.hire@contoso.com",
            actor_type="app",
            actor_display="HRIS",
            employee_id_new="EMP-10",
            modified_properties=(ModifiedProperty("EmployeeId", None, "EMP-10"),),
        )
        outcome = self.router.ingest_entra_event(ev)
        self.assertFalse(outcome.alert.alert_created)

        flush = self.router.deliver_pending_events("oid-10")
        self.assertEqual(len(flush.deliveries), 1)
        self.assertEqual(flush.deliveries[0].issue_key, "ITSD-10")
        self.assertEqual(len(self.jira.issues["ITSD-10"].comments), 1)

        # Second flush must be a no-op (at-most-once per issue).
        self.assertEqual(self.router.deliver_pending_events("oid-10").deliveries, [])

    def test_untracked_user_spawns_single_alert_and_reconciles_on_late_ticket(self) -> None:
        # 1. Shadow-IT creation with no EmployeeId
        ev1 = NormalizedEntraEvent(
            event_id="evt-shadow-1",
            correlation_id="c-s1",
            operation_name="Add user",
            activity_datetime="2025-05-01T10:00:00Z",
            user_object_id="oid-shadow",
            user_principal_name="shadow@contoso.com",
            actor_type="user",
            actor_display="rogue@contoso.com",
        )
        res1 = self.router.ingest_entra_event(ev1)
        self.assertTrue(res1.alert.alert_created)
        alert_key = res1.alert.issue_key
        assert alert_key is not None

        # Duplicate Add user event for same ObjectId must NOT create a second alert.
        res_dup = self.router.ingest_entra_event(ev1)
        self.assertFalse(res_dup.alert.alert_created)
        self.assertEqual(res_dup.alert.issue_key, alert_key)

        self.router.deliver_pending_events("oid-shadow")
        self.assertEqual(len(self.jira.issues[alert_key].comments), 1)

        # 2. EmployeeId is added later + retroactive New Hire ticket arrives.
        ev2 = NormalizedEntraEvent(
            event_id="evt-shadow-2",
            correlation_id="c-s2",
            operation_name="Update user",
            activity_datetime="2025-05-01T11:00:00Z",
            user_object_id="oid-shadow",
            user_principal_name="shadow@contoso.com",
            actor_type="user",
            actor_display="iam@contoso.com",
            employee_id_new="EMP-999",
        )
        self.router.ingest_entra_event(ev2)
        self._seed_ticket("ITSD-999", employee_id="EMP-999")

        reconciled = self.router.deliver_pending_events("oid-shadow")
        by_key = {d.issue_key: d.delivered_event_ids for d in reconciled.deliveries}
        # New Hire ticket receives FULL chronological history (evt-1 + evt-2).
        self.assertEqual(by_key["ITSD-999"], ("evt-shadow-1", "evt-shadow-2"))
        # Alert ticket receives only the delta (evt-2), never duplicating evt-1.
        self.assertEqual(by_key[alert_key], ("evt-shadow-2",))

    def test_untracked_deactivation_alerts_unless_offboarding_ticket_exists(self) -> None:
        # User without offboarding ticket -> alert created
        deact = NormalizedEntraEvent(
            event_id="evt-deact-1",
            correlation_id="c-d1",
            operation_name="Update user",
            activity_datetime="2025-05-02T17:00:00Z",
            user_object_id="oid-term-1",
            user_principal_name="departing@contoso.com",
            actor_type="user",
            actor_display="admin@contoso.com",
            employee_id_new="EMP-555",
            account_enabled_new=False,
            account_enabled_old=True,
        )
        res = self.router.ingest_entra_event(deact)
        self.assertTrue(res.alert.alert_created)

        # User WITH offboarding ticket -> no alert
        self._seed_ticket("ITSD-700", employee_id="EMP-700", components=("Offboarding",))
        deact_tracked = NormalizedEntraEvent(
            event_id="evt-deact-2",
            correlation_id="c-d2",
            operation_name="Update user",
            activity_datetime="2025-05-02T17:05:00Z",
            user_object_id="oid-term-2",
            user_principal_name="leaving@contoso.com",
            actor_type="app",
            actor_display="HRIS",
            employee_id_new="EMP-700",
            account_enabled_new=False,
            account_enabled_old=True,
        )
        res2 = self.router.ingest_entra_event(deact_tracked)
        self.assertFalse(res2.alert.alert_created)

    def test_manual_killswitch_removing_tracking_label_stops_delivery(self) -> None:
        self._seed_ticket("ITSD-50", employee_id="EMP-50", labels=())  # label removed
        ev = NormalizedEntraEvent(
            event_id="evt-50",
            correlation_id="c-50",
            operation_name="Update user",
            activity_datetime="2025-05-01T12:00:00Z",
            user_object_id="oid-50",
            user_principal_name="muted@contoso.com",
            actor_type="app",
            actor_display="HRIS",
            employee_id_new="EMP-50",
        )
        self.router.ingest_entra_event(ev)
        flush = self.router.deliver_pending_events("oid-50")
        self.assertEqual(flush.deliveries, [])
        self.assertEqual(self.jira.issues["ITSD-50"].comments, [])


if __name__ == "__main__":
    unittest.main()
