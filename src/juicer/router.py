"""Core JUICER event routing, untracked-change alerting, and idempotent delivery engine."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from juicer.config import Settings
from juicer.formatter import format_event_batch_comment, format_untracked_alert_fields
from juicer.jira_client import JiraGateway
from juicer.models import (
    AlertResult,
    DeliveryResult,
    IdentityAggregate,
    NormalizedEntraEvent,
    NormalizedJiraEvent,
)
from juicer.storage import IdentityEventStore

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class IngestOutcome:
    """Summary of ingesting a single Entra ID event."""

    event: NormalizedEntraEvent
    aggregate: IdentityAggregate
    alert: AlertResult
    actor_instance_id: str


@dataclass(slots=True)
class FlushOutcome:
    """Summary of flushing pending events for a user to all matching Jira issues."""

    user_object_id: str
    deliveries: list[DeliveryResult] = field(default_factory=list)


class IdentityEventRouter:
    """Coordinates Entra ID ingestion, anomaly alerting, and idempotent Jira delivery."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: IdentityEventStore,
        jira: JiraGateway,
    ) -> None:
        self.settings = settings
        self.store = store
        self.jira = jira

    @staticmethod
    def actor_instance_id(user_object_id: str) -> str:
        """Stable Durable Functions Actor instance ID keyed by immutable Entra ObjectId."""
        return f"jira_messenger_{user_object_id}"

    def ingest_entra_event(self, event: NormalizedEntraEvent) -> IngestOutcome:
        """Persist an Entra event, update the user's aggregate, and evaluate alert rules."""
        aggregate = self.store.upsert_entra_event(event)
        alert = self._evaluate_untracked_alert(event, aggregate)
        return IngestOutcome(
            event=event,
            aggregate=aggregate,
            alert=alert,
            actor_instance_id=self.actor_instance_id(event.user_object_id),
        )

    def ingest_jira_event(self, issue: NormalizedJiraEvent) -> list[str]:
        """Cache a Jira issue update and return affected user ObjectIds to wake their actors."""
        self.store.upsert_jira_issue(issue)
        affected_object_ids: set[str] = set()
        if issue.employee_id:
            for agg in self.store.find_aggregates_by_employee_id(issue.employee_id):
                affected_object_ids.add(agg.user_object_id)
        if issue.tracked_object_id:
            affected_object_ids.add(issue.tracked_object_id)
        return sorted(affected_object_ids)

    def deliver_pending_events(self, user_object_id: str) -> FlushOutcome:
        """Deliver all undelivered events for a user to every currently matched Jira issue.

        Guarantees:
          - Events are sorted chronologically by source `activity_datetime`.
          - Each event is delivered at most once per target Jira issue (idempotent).
          - If an EmployeeId is later added or corrected, historical events backfill
            automatically into the newly matched HR/ITSM issue.
          - If multiple users share a duplicate EmployeeId, both users' events surface
            on the ticket so admins immediately see the identity collision.
        """
        aggregate = self.store.get_aggregate(user_object_id)
        if aggregate is None:
            return FlushOutcome(user_object_id=user_object_id)

        target_issues = self.store.find_jira_issues_for_user(
            employee_id=aggregate.employee_id,
            user_object_id=user_object_id,
        )
        outcome = FlushOutcome(user_object_id=user_object_id)

        for issue in target_issues:
            # Manual override: removing the tracking label unlinks the issue cleanly.
            if (
                self.settings.jira_tracking_label
                and self.settings.jira_tracking_label not in issue.labels
            ):
                logger.info(
                    "Skipping unlinked issue %s (missing label %s)",
                    issue.issue_key,
                    self.settings.jira_tracking_label,
                )
                continue

            pending = self.store.list_undelivered_events(
                user_object_id,
                issue.issue_key,
                limit=self.settings.max_events_per_comment,
            )
            if not pending:
                continue

            comment_body = format_event_batch_comment(pending, aggregate)
            self.jira.add_comment(issue.issue_key, comment_body)

            delivered_ids = [ev.event_id for ev in pending]
            self.store.mark_events_delivered(user_object_id, delivered_ids, issue.issue_key)
            outcome.deliveries.append(
                DeliveryResult(
                    issue_key=issue.issue_key,
                    delivered_event_ids=tuple(delivered_ids),
                    comment_body=comment_body,
                )
            )
        return outcome

    def _evaluate_untracked_alert(
        self,
        event: NormalizedEntraEvent,
        aggregate: IdentityAggregate,
    ) -> AlertResult:
        """Detect untracked user creations and untracked account deactivations."""
        is_creation = event.operation_name == "Add user"
        is_deactivation = (
            event.operation_name == "Update user" and event.account_enabled_new is False
        )
        if not is_creation and not is_deactivation:
            return AlertResult(alert_created=False)

        component = (
            self.settings.jira_new_hire_component
            if is_creation
            else self.settings.jira_offboarding_component
        )
        alert_kind = "untracked_creation" if is_creation else "untracked_deactivation"
        effective_emp_id = event.employee_id_new or aggregate.employee_id

        # 1. Check if a legitimate ITSM ticket already exists for this EmployeeId.
        if effective_emp_id:
            sd_matches = self.jira.find_service_desk_issues(
                employee_id=effective_emp_id,
                component=component,
            )
            if sd_matches:
                return AlertResult(
                    alert_created=False,
                    reason=f"Tracked by service desk issue {sd_matches[0]}",
                )

        # 2. Avoid opening duplicate alert tickets for the same Entra ObjectId.
        existing_alerts = self.jira.find_alert_issues_by_object_id(event.user_object_id)
        if existing_alerts:
            return AlertResult(
                alert_created=False,
                issue_key=existing_alerts[0],
                reason=f"Already tracked by alert issue {existing_alerts[0]}",
            )

        # 3. Create a new alert ticket and register it in the local cache so events stream there.
        if not effective_emp_id:
            reason = "User has no EmployeeId attribute; cannot match to an HR/ITSM ticket."
        else:
            reason = (
                f"EmployeeId '{effective_emp_id}' does not match any '{component}' ticket "
                f"in project '{self.settings.jira_service_desk_project}'."
            )

        fields = format_untracked_alert_fields(
            event=event,
            alert_kind=alert_kind,
            reason=reason,
            project_key=self.settings.jira_alert_project,
            issue_type=self.settings.jira_alert_issue_type,
            tracking_label=self.settings.jira_tracking_label,
        )
        new_key = self.jira.create_alert_issue(fields)

        # Register the new alert issue in the mirror cache immediately.
        self.store.upsert_jira_issue(
            NormalizedJiraEvent(
                issue_key=new_key,
                issue_id=new_key,
                webhook_event="juicer:alert_created",
                timestamp_ms=0,
                summary=str(fields["summary"]),
                status="Open",
                project_key=self.settings.jira_alert_project,
                labels=tuple(fields["labels"]),  # type: ignore[arg-type]
                tracked_object_id=event.user_object_id,
                description=str(fields["description"]),
            )
        )
        return AlertResult(alert_created=True, issue_key=new_key, reason=reason)
