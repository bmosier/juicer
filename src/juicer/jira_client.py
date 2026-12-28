"""Jira API gateway abstraction with in-memory simulator and Cloud Jira client."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from juicer.config import Settings
from juicer.models import NormalizedJiraEvent
from juicer.parsers import extract_tracking_object_id

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class JiraIssueRecord:
    """Lightweight representation of a Jira issue and its comments."""

    key: str
    project_key: str
    summary: str
    description: str
    components: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    employee_id: str | None = None
    tracked_object_id: str | None = None
    comments: list[str] = field(default_factory=list)


class JiraGateway(Protocol):
    """Contract for searching, alerting, and commenting on Jira issues."""

    def find_service_desk_issues(
        self,
        *,
        employee_id: str,
        component: str,
    ) -> list[str]:
        """Return issue keys matching `employee_id` and `component` in the service desk project."""
        ...

    def find_alert_issues_by_object_id(self, user_object_id: str) -> list[str]:
        """Return existing alert issue keys tracking `user_object_id`."""
        ...

    def create_alert_issue(self, fields: dict[str, Any]) -> str:
        """Create an alert issue and return its new Jira issue key."""
        ...

    def add_comment(self, issue_key: str, body: str) -> None:
        """Post an audit comment to an existing Jira issue."""
        ...


class InMemoryJiraGateway:
    """In-memory Jira implementation for zero-cloud demos and deterministic unit tests."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.issues: dict[str, JiraIssueRecord] = {}
        self._counters: dict[str, int] = {}

    def seed_issue(self, issue: NormalizedJiraEvent) -> JiraIssueRecord:
        """Insert a pre-existing issue into the simulated Jira instance."""
        record = JiraIssueRecord(
            key=issue.issue_key,
            project_key=issue.project_key,
            summary=issue.summary,
            description=issue.description,
            components=issue.components,
            labels=issue.labels,
            employee_id=issue.employee_id,
            tracked_object_id=issue.tracked_object_id,
        )
        self.issues[issue.issue_key] = record
        return record

    def find_service_desk_issues(
        self,
        *,
        employee_id: str,
        component: str,
    ) -> list[str]:
        matches = [
            rec.key
            for rec in self.issues.values()
            if rec.project_key == self._settings.jira_service_desk_project
            and rec.employee_id == employee_id
            and component in rec.components
        ]
        return sorted(matches)

    def find_alert_issues_by_object_id(self, user_object_id: str) -> list[str]:
        matches = [
            rec.key
            for rec in self.issues.values()
            if rec.project_key == self._settings.jira_alert_project
            and rec.tracked_object_id == user_object_id
        ]
        return sorted(matches)

    def create_alert_issue(self, fields: dict[str, Any]) -> str:
        project_key = str(fields["project"]["key"])
        next_num = self._counters.get(project_key, 100) + 1
        self._counters[project_key] = next_num
        issue_key = f"{project_key}-{next_num}"
        description = str(fields.get("description") or "")
        record = JiraIssueRecord(
            key=issue_key,
            project_key=project_key,
            summary=str(fields.get("summary") or ""),
            description=description,
            labels=tuple(fields.get("labels") or ()),
            tracked_object_id=extract_tracking_object_id(description),
        )
        self.issues[issue_key] = record
        return issue_key

    def add_comment(self, issue_key: str, body: str) -> None:
        if issue_key not in self.issues:
            raise KeyError(f"Unknown Jira issue key: {issue_key}")
        self.issues[issue_key].comments.append(body)


def _escape_jql(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


class CloudJiraGateway:
    """Production Jira Cloud adapter using targeted server-side JQL queries.

    Unlike naive scans that download thousands of issues to filter client-side,
    queries filter directly on the configured EmployeeId custom field and tracking ID.
    """

    def __init__(self, settings: Settings) -> None:
        from jira import JIRA

        self._settings = settings
        self._client = JIRA(
            basic_auth=(settings.jira_email, settings.jira_api_token),
            options={"server": settings.jira_base_url},
        )

    def _jql_custom_field_ref(self) -> str:
        field_name = self._settings.jira_employee_id_field
        if field_name.startswith("customfield_"):
            field_num = field_name.removeprefix("customfield_")
            return f"cf[{field_num}]"
        return field_name

    def find_service_desk_issues(
        self,
        *,
        employee_id: str,
        component: str,
    ) -> list[str]:
        cf_ref = self._jql_custom_field_ref()
        jql = (
            f'project = "{_escape_jql(self._settings.jira_service_desk_project)}" '
            f'AND component = "{_escape_jql(component)}" '
            f'AND {cf_ref} ~ "{_escape_jql(employee_id)}" '
            f'AND created >= "-{self._settings.jira_lookback_days}d" '
            "ORDER BY created DESC"
        )
        issues = self._client.search_issues(jql_str=jql, maxResults=50)
        matched: list[str] = []
        for issue in issues:
            val = getattr(issue.fields, self._settings.jira_employee_id_field, None)
            if val is not None and str(val).strip() == employee_id:
                matched.append(str(issue.key))
        return matched

    def find_alert_issues_by_object_id(self, user_object_id: str) -> list[str]:
        marker = f"juicer-tracking-id: {user_object_id}"
        jql = (
            f'project = "{_escape_jql(self._settings.jira_alert_project)}" '
            f'AND labels = "{_escape_jql(self._settings.jira_tracking_label)}" '
            f'AND text ~ "{_escape_jql(user_object_id)}" '
            f'AND created >= "-{self._settings.jira_lookback_days}d" '
            "ORDER BY created DESC"
        )
        issues = self._client.search_issues(jql_str=jql, maxResults=25)
        matched: list[str] = []
        for issue in issues:
            # Guard against None descriptions safely.
            description = getattr(issue.fields, "description", None) or ""
            if marker in description:
                matched.append(str(issue.key))
        return matched

    def create_alert_issue(self, fields: dict[str, Any]) -> str:
        created = self._client.create_issue(fields=fields)
        return str(created.key)

    def add_comment(self, issue_key: str, body: str) -> None:
        self._client.add_comment(issue_key, body)
