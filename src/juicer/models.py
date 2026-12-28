"""Domain models for Entra ID events, identity aggregates, and Jira issues."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ModifiedProperty:
    """Single attribute delta reported inside an Entra ID AuditLog record."""

    name: str
    old_value: str | None = None
    new_value: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedEntraEvent:
    """Canonical representation of an Entra ID user lifecycle audit event."""

    event_id: str
    correlation_id: str
    operation_name: str
    activity_datetime: str
    user_object_id: str
    user_principal_name: str
    actor_type: str  # "user" | "app" | "unknown"
    actor_display: str
    actor_id: str | None = None
    display_name: str | None = None
    employee_id_new: str | None = None
    employee_id_old: str | None = None
    upn_new: str | None = None
    upn_old: str | None = None
    account_enabled_new: bool | None = None
    account_enabled_old: bool | None = None
    modified_properties: tuple[ModifiedProperty, ...] = ()
    delivered_issues: dict[str, str] = field(default_factory=dict)

    def to_table_entity(self) -> dict[str, Any]:
        """Serialize into an Azure Table Storage entity keyed by (ObjectId, EventId)."""
        entity: dict[str, Any] = {
            "PartitionKey": self.user_object_id,
            "RowKey": self.event_id,
            "EntityType": "entra_event",
            "CorrelationId": self.correlation_id,
            "OperationName": self.operation_name,
            "ActivityDateTime": self.activity_datetime,
            "UserPrincipalName": self.user_principal_name,
            "ActorType": self.actor_type,
            "ActorDisplay": self.actor_display,
        }
        if self.actor_id:
            entity["ActorId"] = self.actor_id
        if self.display_name is not None:
            entity["DisplayName"] = self.display_name
        if self.employee_id_new is not None:
            entity["EmployeeId_new"] = self.employee_id_new
        if self.employee_id_old is not None:
            entity["EmployeeId_old"] = self.employee_id_old
        if self.upn_new is not None:
            entity["UserPrincipalName_new"] = self.upn_new
        if self.upn_old is not None:
            entity["UserPrincipalName_old"] = self.upn_old
        if self.account_enabled_new is not None:
            entity["AccountEnabled_new"] = str(self.account_enabled_new)
        if self.account_enabled_old is not None:
            entity["AccountEnabled_old"] = str(self.account_enabled_old)
        for prop in self.modified_properties:
            safe_key = prop.name.replace(" ", "_")
            if prop.new_value is not None:
                entity[f"Prop_{safe_key}_new"] = prop.new_value
            if prop.old_value is not None:
                entity[f"Prop_{safe_key}_old"] = prop.old_value
        return entity


@dataclass(slots=True)
class IdentityAggregate:
    """Mutable per-user identity correlation aggregate stored at RowKey='identity_aggregate'."""

    user_object_id: str
    user_principal_name: str
    employee_id: str | None = None
    display_name: str | None = None
    last_event_time: str | None = None

    def to_table_entity(self) -> dict[str, Any]:
        """Build a MERGE-safe Azure Table entity (omits None fields to avoid wiping values)."""
        entity: dict[str, Any] = {
            "PartitionKey": self.user_object_id,
            "RowKey": "identity_aggregate",
            "EntityType": "identity_aggregate",
            "UserPrincipalName": self.user_principal_name,
        }
        if self.employee_id is not None:
            entity["EmployeeId"] = self.employee_id
        if self.display_name is not None:
            entity["DisplayName"] = self.display_name
        if self.last_event_time is not None:
            entity["LastEventTime"] = self.last_event_time
        return entity


@dataclass(frozen=True, slots=True)
class NormalizedJiraEvent:
    """Canonical representation of an inbound Jira issue webhook event."""

    issue_key: str
    issue_id: str
    webhook_event: str
    timestamp_ms: int
    summary: str
    status: str
    project_key: str
    components: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    employee_id: str | None = None
    tracked_object_id: str | None = None
    description: str = ""

    def to_table_entity(self) -> dict[str, Any]:
        """Serialize Jira issue state for the JiraMirrorCache table."""
        entity: dict[str, Any] = {
            "PartitionKey": self.issue_key,
            "RowKey": "issue_aggregate",
            "IssueId": self.issue_id,
            "WebhookEvent": self.webhook_event,
            "TimestampMs": self.timestamp_ms,
            "Summary": self.summary,
            "Status": self.status,
            "ProjectKey": self.project_key,
            "Components": ",".join(self.components),
            "Labels": ",".join(self.labels),
        }
        if self.employee_id:
            entity["EmployeeId"] = self.employee_id
        if self.tracked_object_id:
            entity["TrackedObjectId"] = self.tracked_object_id
        return entity


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """Result of delivering a batch of identity change events to a single Jira issue."""

    issue_key: str
    delivered_event_ids: tuple[str, ...]
    comment_body: str


@dataclass(frozen=True, slots=True)
class AlertResult:
    """Result of evaluating whether an event requires an untracked-change alert issue."""

    alert_created: bool
    issue_key: str | None = None
    reason: str = ""
