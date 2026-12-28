"""Persistence abstractions for Azure Table Storage and in-memory local testing."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Protocol

from juicer.models import (
    IdentityAggregate,
    ModifiedProperty,
    NormalizedEntraEvent,
    NormalizedJiraEvent,
)

logger = logging.getLogger(__name__)

_SAFE_COL_RE = re.compile(r"[^A-Za-z0-9_]")


def delivery_column_name(issue_key: str) -> str:
    """Return a Table-Storage-safe property name marking delivery to a specific Jira issue."""
    sanitized = _SAFE_COL_RE.sub("_", issue_key)
    return f"Delivered_{sanitized}"


class IdentityEventStore(Protocol):
    """Repository contract for Entra events, identity aggregates, and Jira issue cache."""

    def upsert_entra_event(self, event: NormalizedEntraEvent) -> IdentityAggregate:
        """Persist an Entra event and merge its identity aggregate atomically per user partition."""
        ...

    def get_aggregate(self, user_object_id: str) -> IdentityAggregate | None:
        """Fetch the identity aggregate for a given Entra ObjectId."""
        ...

    def find_aggregates_by_employee_id(self, employee_id: str) -> list[IdentityAggregate]:
        """Find all user aggregates currently associated with an EmployeeId (supports detecting duplicates)."""
        ...

    def list_undelivered_events(
        self,
        user_object_id: str,
        issue_key: str,
        *,
        limit: int = 50,
    ) -> list[NormalizedEntraEvent]:
        """Return chronologically ordered events for `user_object_id` not yet delivered to `issue_key`."""
        ...

    def mark_events_delivered(
        self,
        user_object_id: str,
        event_ids: list[str],
        issue_key: str,
        delivered_at: str | None = None,
    ) -> None:
        """Record idempotent delivery timestamps for each event delivered to `issue_key`."""
        ...

    def upsert_jira_issue(self, issue: NormalizedJiraEvent) -> None:
        """Persist or update a Jira issue mirror entry."""
        ...

    def find_jira_issues_for_user(
        self,
        *,
        employee_id: str | None,
        user_object_id: str,
    ) -> list[NormalizedJiraEvent]:
        """Return all cached Jira issues targeting this user by EmployeeId or tracked ObjectId."""
        ...


class InMemoryEventStore:
    """Pure-Python in-memory implementation of `IdentityEventStore` for tests & local demo."""

    def __init__(self) -> None:
        self._aggregates: dict[str, IdentityAggregate] = {}
        self._events: dict[str, dict[str, NormalizedEntraEvent]] = {}
        self._deliveries: dict[tuple[str, str], dict[str, str]] = {}
        self._jira_issues: dict[str, NormalizedJiraEvent] = {}

    def upsert_entra_event(self, event: NormalizedEntraEvent) -> IdentityAggregate:
        existing = self._aggregates.get(event.user_object_id)
        if existing is None:
            agg = IdentityAggregate(
                user_object_id=event.user_object_id,
                user_principal_name=event.upn_new or event.user_principal_name,
                employee_id=event.employee_id_new,
                display_name=event.display_name,
                last_event_time=event.activity_datetime,
            )
            self._aggregates[event.user_object_id] = agg
        else:
            existing.user_principal_name = event.upn_new or event.user_principal_name
            if event.employee_id_new is not None:
                existing.employee_id = event.employee_id_new
            if event.display_name is not None:
                existing.display_name = event.display_name
            existing.last_event_time = event.activity_datetime
            agg = existing

        user_events = self._events.setdefault(event.user_object_id, {})
        user_events[event.event_id] = event
        return agg

    def get_aggregate(self, user_object_id: str) -> IdentityAggregate | None:
        return self._aggregates.get(user_object_id)

    def find_aggregates_by_employee_id(self, employee_id: str) -> list[IdentityAggregate]:
        return [agg for agg in self._aggregates.values() if agg.employee_id == employee_id]

    def list_undelivered_events(
        self,
        user_object_id: str,
        issue_key: str,
        *,
        limit: int = 50,
    ) -> list[NormalizedEntraEvent]:
        user_events = self._events.get(user_object_id, {})
        pending: list[NormalizedEntraEvent] = []
        for event_id, event in user_events.items():
            delivered_map = self._deliveries.get((user_object_id, event_id), {})
            if issue_key not in delivered_map:
                pending.append(event)
        pending.sort(key=lambda e: (e.activity_datetime, e.event_id))
        return pending[:limit]

    def mark_events_delivered(
        self,
        user_object_id: str,
        event_ids: list[str],
        issue_key: str,
        delivered_at: str | None = None,
    ) -> None:
        ts = delivered_at or datetime.now(timezone.utc).isoformat()
        for event_id in event_ids:
            self._deliveries.setdefault((user_object_id, event_id), {})[issue_key] = ts

    def upsert_jira_issue(self, issue: NormalizedJiraEvent) -> None:
        self._jira_issues[issue.issue_key] = issue

    def find_jira_issues_for_user(
        self,
        *,
        employee_id: str | None,
        user_object_id: str,
    ) -> list[NormalizedJiraEvent]:
        matches: list[NormalizedJiraEvent] = []
        for issue in self._jira_issues.values():
            if employee_id and issue.employee_id == employee_id:
                matches.append(issue)
            elif issue.tracked_object_id == user_object_id:
                matches.append(issue)
        return sorted(matches, key=lambda i: i.issue_key)

    def snapshot_counts(self) -> dict[str, int]:
        """Convenience summary for diagnostics and demo output."""
        total_events = sum(len(v) for v in self._events.values())
        total_deliveries = sum(len(v) for v in self._deliveries.values())
        return {
            "identity_aggregates": len(self._aggregates),
            "entra_events": total_events,
            "jira_issues_cached": len(self._jira_issues),
            "event_deliveries_recorded": total_deliveries,
        }


class AzureTableEventStore:
    """Production Azure Table Storage implementation using Managed Identity (`DefaultAzureCredential`).

    Partitioning design:
      - Entra table (`IAMEventAggregator`):
          PartitionKey = immutable `EntraIdUserObjectId`
          RowKey       = `'identity_aggregate'` OR `<event_id>`
      - Jira cache table (`JiraMirrorCache`):
          PartitionKey = `JiraIssueKey`
          RowKey       = `'issue_aggregate'`
    """

    def __init__(
        self,
        endpoint: str,
        *,
        entra_table_name: str = "IAMEventAggregator",
        jira_table_name: str = "JiraMirrorCache",
        connection_string: str | None = None,
    ) -> None:
        from azure.data.tables import TableServiceClient
        from azure.identity import DefaultAzureCredential

        self._entra_table_name = entra_table_name
        self._jira_table_name = jira_table_name
        if connection_string:
            self._service_client = TableServiceClient.from_connection_string(connection_string)
        else:
            self._service_client = TableServiceClient(
                endpoint=endpoint,
                credential=DefaultAzureCredential(exclude_environment_credential=True),
            )
        self._entra_table = self._service_client.create_table_if_not_exists(entra_table_name)
        self._jira_table = self._service_client.create_table_if_not_exists(jira_table_name)

    def close(self) -> None:
        """Release underlying HTTP pools cleanly."""
        self._entra_table.close()
        self._jira_table.close()
        self._service_client.close()

    def __enter__(self) -> AzureTableEventStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def upsert_entra_event(self, event: NormalizedEntraEvent) -> IdentityAggregate:
        from azure.data.tables import UpdateMode

        agg = IdentityAggregate(
            user_object_id=event.user_object_id,
            user_principal_name=event.upn_new or event.user_principal_name,
            employee_id=event.employee_id_new,
            display_name=event.display_name,
            last_event_time=event.activity_datetime,
        )
        # MERGE preserves previously stored EmployeeId when a subsequent event omits it.
        self._entra_table.upsert_entity(entity=agg.to_table_entity(), mode=UpdateMode.MERGE)
        self._entra_table.upsert_entity(entity=event.to_table_entity(), mode=UpdateMode.MERGE)
        return self.get_aggregate(event.user_object_id) or agg

    def get_aggregate(self, user_object_id: str) -> IdentityAggregate | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            entity = self._entra_table.get_entity(
                partition_key=user_object_id,
                row_key="identity_aggregate",
            )
        except ResourceNotFoundError:
            return None
        return _entity_to_aggregate(entity)

    def find_aggregates_by_employee_id(self, employee_id: str) -> list[IdentityAggregate]:
        safe_emp = employee_id.replace("'", "''")
        query = f"RowKey eq 'identity_aggregate' and EmployeeId eq '{safe_emp}'"
        return [_entity_to_aggregate(e) for e in self._entra_table.query_entities(query)]

    def list_undelivered_events(
        self,
        user_object_id: str,
        issue_key: str,
        *,
        limit: int = 50,
    ) -> list[NormalizedEntraEvent]:
        safe_pk = user_object_id.replace("'", "''")
        query = f"PartitionKey eq '{safe_pk}' and RowKey ne 'identity_aggregate'"
        col = delivery_column_name(issue_key)
        pending: list[NormalizedEntraEvent] = []
        for entity in self._entra_table.query_entities(query):
            if entity.get(col):
                continue
            pending.append(_entity_to_entra_event(entity))
        pending.sort(key=lambda e: (e.activity_datetime, e.event_id))
        return pending[:limit]

    def mark_events_delivered(
        self,
        user_object_id: str,
        event_ids: list[str],
        issue_key: str,
        delivered_at: str | None = None,
    ) -> None:
        from azure.data.tables import UpdateMode

        ts = delivered_at or datetime.now(timezone.utc).isoformat()
        col = delivery_column_name(issue_key)
        for event_id in event_ids:
            self._entra_table.upsert_entity(
                entity={
                    "PartitionKey": user_object_id,
                    "RowKey": event_id,
                    col: ts,
                },
                mode=UpdateMode.MERGE,
            )

    def upsert_jira_issue(self, issue: NormalizedJiraEvent) -> None:
        from azure.data.tables import UpdateMode

        self._jira_table.upsert_entity(entity=issue.to_table_entity(), mode=UpdateMode.MERGE)

    def find_jira_issues_for_user(
        self,
        *,
        employee_id: str | None,
        user_object_id: str,
    ) -> list[NormalizedJiraEvent]:
        clauses: list[str] = []
        if employee_id:
            safe_emp = employee_id.replace("'", "''")
            clauses.append(f"EmployeeId eq '{safe_emp}'")
        safe_oid = user_object_id.replace("'", "''")
        clauses.append(f"TrackedObjectId eq '{safe_oid}'")
        query = f"RowKey eq 'issue_aggregate' and ({' or '.join(clauses)})"
        return [_entity_to_jira_event(e) for e in self._jira_table.query_entities(query)]


def _entity_to_aggregate(entity: dict[str, Any]) -> IdentityAggregate:
    return IdentityAggregate(
        user_object_id=str(entity["PartitionKey"]),
        user_principal_name=str(entity.get("UserPrincipalName") or ""),
        employee_id=entity.get("EmployeeId"),
        display_name=entity.get("DisplayName"),
        last_event_time=entity.get("LastEventTime"),
    )


def _entity_to_entra_event(entity: dict[str, Any]) -> NormalizedEntraEvent:
    props: list[ModifiedProperty] = []
    seen_names: set[str] = set()
    for key in entity:
        if key.startswith("Prop_") and (key.endswith("_new") or key.endswith("_old")):
            base = key[len("Prop_") : -4]
            if base in seen_names:
                continue
            seen_names.add(base)
            props.append(
                ModifiedProperty(
                    name=base.replace("_", " "),
                    old_value=entity.get(f"Prop_{base}_old"),
                    new_value=entity.get(f"Prop_{base}_new"),
                )
            )
    return NormalizedEntraEvent(
        event_id=str(entity["RowKey"]),
        correlation_id=str(entity.get("CorrelationId") or entity["RowKey"]),
        operation_name=str(entity.get("OperationName") or ""),
        activity_datetime=str(entity.get("ActivityDateTime") or ""),
        user_object_id=str(entity["PartitionKey"]),
        user_principal_name=str(entity.get("UserPrincipalName") or ""),
        actor_type=str(entity.get("ActorType") or "unknown"),
        actor_display=str(entity.get("ActorDisplay") or "system"),
        actor_id=entity.get("ActorId"),
        display_name=entity.get("DisplayName"),
        employee_id_new=entity.get("EmployeeId_new"),
        employee_id_old=entity.get("EmployeeId_old"),
        upn_new=entity.get("UserPrincipalName_new"),
        upn_old=entity.get("UserPrincipalName_old"),
        modified_properties=tuple(props),
    )


def _entity_to_jira_event(entity: dict[str, Any]) -> NormalizedJiraEvent:
    components_raw = str(entity.get("Components") or "")
    labels_raw = str(entity.get("Labels") or "")
    return NormalizedJiraEvent(
        issue_key=str(entity["PartitionKey"]),
        issue_id=str(entity.get("IssueId") or ""),
        webhook_event=str(entity.get("WebhookEvent") or ""),
        timestamp_ms=int(entity.get("TimestampMs") or 0),
        summary=str(entity.get("Summary") or ""),
        status=str(entity.get("Status") or "Unknown"),
        project_key=str(entity.get("ProjectKey") or ""),
        components=tuple(c for c in components_raw.split(",") if c),
        labels=tuple(lbl for lbl in labels_raw.split(",") if lbl),
        employee_id=entity.get("EmployeeId"),
        tracked_object_id=entity.get("TrackedObjectId"),
    )
