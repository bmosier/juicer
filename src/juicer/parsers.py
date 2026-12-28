"""Safe, deterministic parsers for Entra ID Event Hub batches and Jira webhooks."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from juicer.models import ModifiedProperty, NormalizedEntraEvent, NormalizedJiraEvent

logger = logging.getLogger(__name__)

_TRACKING_ID_RE = re.compile(r"juicer-tracking-id:\s*([A-Za-z0-9_-]{3,64})")


def _scalar_to_str(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def unwrap_entra_value(raw: Any) -> str | None:
    """Safely unwrap Entra ID `modifiedProperties` JSON-encoded values.

    Entra ID encodes modified property values as JSON strings such as `'"12345"'`,
    `'["alice@contoso.com"]'`, `'[true]'`, `'[]'`, or `None`. Using `json.loads`
    avoids corrupting values that legitimately contain brackets or quotes.
    """
    if raw is None:
        return None

    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped or stripped in ("[]", "null", '""'):
            return None
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return stripped
    else:
        parsed = raw

    if parsed is None:
        return None
    if isinstance(parsed, list):
        non_empty = [item for item in parsed if item not in (None, "")]
        if not non_empty:
            return None
        if len(non_empty) == 1:
            return _scalar_to_str(non_empty[0])
        return ", ".join(_scalar_to_str(item) for item in non_empty)
    if isinstance(parsed, bool):
        return _scalar_to_str(parsed)
    value_str = str(parsed).strip()
    return value_str if value_str else None


def _parse_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    low = value.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return None


def _extract_upn_domain(upn: str | None) -> str | None:
    if not upn or "@" not in upn:
        return None
    parts = upn.rsplit("@", 1)
    if len(parts) != 2 or not parts[1]:
        return None
    return parts[1].strip().lower()


def parse_entra_record(
    record: dict[str, Any],
    *,
    upn_domain_filter: str | None = None,
    tracked_operations: tuple[str, ...] = ("Add user", "Update user", "Delete user"),
) -> NormalizedEntraEvent | None:
    """Parse and filter a single Entra ID AuditLogs record.

    Returns `None` when the record is out of scope (operation or domain mismatch)
    or lacks mandatory identifiers.
    """
    operation = record.get("operationName")
    if not operation or operation not in tracked_operations:
        return None

    props = record.get("properties") or {}
    targets = props.get("targetResources") or []
    if not isinstance(targets, list) or not targets:
        logger.debug("Skipping Entra record without targetResources: %s", props.get("id"))
        return None

    target = targets[0] or {}
    user_object_id = target.get("id")
    upn = target.get("userPrincipalName")
    if not user_object_id or not upn:
        logger.debug("Skipping Entra record missing user objectId or UPN: %s", props.get("id"))
        return None

    if upn_domain_filter:
        domain = _extract_upn_domain(upn)
        if domain != upn_domain_filter.strip().lower():
            return None

    initiated_by = props.get("initiatedBy") or {}
    user_actor = initiated_by.get("user")
    app_actor = initiated_by.get("app")
    if isinstance(user_actor, dict) and (
        user_actor.get("userPrincipalName") or user_actor.get("id")
    ):
        actor_type = "user"
        actor_display = str(
            user_actor.get("userPrincipalName") or user_actor.get("displayName") or "unknown-user"
        )
        actor_id = user_actor.get("id")
    elif isinstance(app_actor, dict) and (
        app_actor.get("displayName") or app_actor.get("servicePrincipalId")
    ):
        actor_type = "app"
        actor_display = str(app_actor.get("displayName") or "unknown-app")
        actor_id = app_actor.get("servicePrincipalId") or app_actor.get("appId")
    else:
        actor_type = "unknown"
        actor_display = "system"
        actor_id = None

    raw_mods = target.get("modifiedProperties") or []
    modified_props: list[ModifiedProperty] = []
    employee_id_new: str | None = None
    employee_id_old: str | None = None
    upn_new: str | None = None
    upn_old: str | None = None
    display_name: str | None = target.get("displayName")
    account_enabled_new: bool | None = None
    account_enabled_old: bool | None = None

    for item in raw_mods:
        if not isinstance(item, dict):
            continue
        name = str(item.get("displayName") or "").strip()
        if not name:
            continue
        new_val = unwrap_entra_value(item.get("newValue"))
        old_val = unwrap_entra_value(item.get("oldValue"))
        if new_val is None and old_val is None:
            continue
        modified_props.append(ModifiedProperty(name=name, old_value=old_val, new_value=new_val))

        key_lower = name.lower()
        if key_lower == "employeeid":
            employee_id_new = new_val
            employee_id_old = old_val
        elif key_lower == "userprincipalname":
            upn_new = new_val
            upn_old = old_val
        elif key_lower == "displayname" and new_val:
            display_name = new_val
        elif key_lower == "accountenabled":
            account_enabled_new = _parse_bool(new_val)
            account_enabled_old = _parse_bool(old_val)

    event_id = str(props.get("id") or record.get("correlationId") or "")
    if not event_id:
        logger.warning("Skipping Entra record without event id for user %s", user_object_id)
        return None

    return NormalizedEntraEvent(
        event_id=event_id,
        correlation_id=str(record.get("correlationId") or props.get("correlationId") or event_id),
        operation_name=str(operation),
        activity_datetime=str(props.get("activityDateTime") or record.get("time") or ""),
        user_object_id=str(user_object_id),
        user_principal_name=str(upn),
        actor_type=actor_type,
        actor_display=actor_display,
        actor_id=str(actor_id) if actor_id else None,
        display_name=display_name,
        employee_id_new=employee_id_new,
        employee_id_old=employee_id_old,
        upn_new=upn_new,
        upn_old=upn_old,
        account_enabled_new=account_enabled_new,
        account_enabled_old=account_enabled_old,
        modified_properties=tuple(modified_props),
    )


def parse_entra_event_batch(
    payload: dict[str, Any],
    *,
    upn_domain_filter: str | None = None,
    tracked_operations: tuple[str, ...] = ("Add user", "Update user", "Delete user"),
) -> list[NormalizedEntraEvent]:
    """Parse an Entra ID Diagnostic Settings Event Hub payload (`{"records": [...]}`).

    Orders `Add user` records ahead of `Update user` / `Delete user` records so
    aggregates are initialized before subsequent mutations in the same batch.
    Out-of-scope records are skipped via `continue` rather than aborting the batch.
    """
    records = payload.get("records")
    if not isinstance(records, list):
        return []

    priority = {"Add user": 0, "Update user": 1, "Delete user": 2}
    ordered = sorted(
        (r for r in records if isinstance(r, dict)),
        key=lambda r: (priority.get(str(r.get("operationName")), 99), str(r.get("time") or "")),
    )

    parsed: list[NormalizedEntraEvent] = []
    for record in ordered:
        event = parse_entra_record(
            record,
            upn_domain_filter=upn_domain_filter,
            tracked_operations=tracked_operations,
        )
        if event is None:
            continue
        parsed.append(event)
    return parsed


def extract_tracking_object_id(description: str | None) -> str | None:
    """Extract an embedded JUICER objectId tracking marker from an alert issue description."""
    if not description:
        return None
    match = _TRACKING_ID_RE.search(description)
    return match.group(1) if match else None


def parse_jira_webhook_payload(
    payload: dict[str, Any],
    *,
    employee_id_field: str = "customfield_10100",
) -> NormalizedJiraEvent | None:
    """Normalize an inbound Jira webhook payload into a `NormalizedJiraEvent`."""
    issue = payload.get("issue")
    webhook_event = payload.get("webhookEvent")
    if not isinstance(issue, dict) or not webhook_event:
        return None

    issue_key = issue.get("key")
    issue_id = issue.get("id")
    if not issue_key or not issue_id:
        return None

    fields = issue.get("fields") or {}
    project = fields.get("project") or {}
    project_key = str(project.get("key") or str(issue_key).split("-", 1)[0])
    status = str((fields.get("status") or {}).get("name") or "Unknown")
    raw_components = fields.get("components") or []
    components = tuple(
        str(c.get("name")) for c in raw_components if isinstance(c, dict) and c.get("name")
    )
    raw_labels = fields.get("labels") or []
    labels = tuple(str(lbl) for lbl in raw_labels if lbl)
    description = str(fields.get("description") or "")

    raw_emp_id = fields.get(employee_id_field)
    employee_id = str(raw_emp_id).strip() if raw_emp_id not in (None, "") else None

    return NormalizedJiraEvent(
        issue_key=str(issue_key),
        issue_id=str(issue_id),
        webhook_event=str(webhook_event),
        timestamp_ms=int(payload.get("timestamp") or 0),
        summary=str(fields.get("summary") or ""),
        status=status,
        project_key=project_key,
        components=components,
        labels=labels,
        employee_id=employee_id,
        tracked_object_id=extract_tracking_object_id(description),
        description=description,
    )
