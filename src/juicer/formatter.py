"""Formatters for Jira audit stream comments and untracked-change alert issues."""

from __future__ import annotations

from juicer.models import IdentityAggregate, NormalizedEntraEvent


def format_event_batch_comment(
    events: list[NormalizedEntraEvent],
    aggregate: IdentityAggregate | None = None,
) -> str:
    """Render a chronological batch of identity change events as a single Jira comment."""
    ordered = sorted(events, key=lambda e: (e.activity_datetime, e.event_id))
    header_upn = aggregate.user_principal_name if aggregate else ordered[-1].user_principal_name
    header_emp = (
        aggregate.employee_id if aggregate and aggregate.employee_id else "Unassigned"
    )

    lines = [
        f"h3. JUICER Identity Change Stream ({len(ordered)} event{'s' if len(ordered) != 1 else ''})",
        f"*User:* {header_upn} | *EmployeeId:* {header_emp} | *ObjectId:* {{{{{ordered[-1].user_object_id}}}}}",
        "",
    ]

    for ev in ordered:
        lines.append(
            f"* *{ev.activity_datetime}* — *{ev.operation_name}* by `{ev.actor_display}` ({ev.actor_type})"
        )
        if ev.modified_properties:
            for prop in ev.modified_properties:
                old_disp = prop.old_value if prop.old_value is not None else "∅"
                new_disp = prop.new_value if prop.new_value is not None else "∅"
                lines.append(f"** `{prop.name}`: `{old_disp}` -> `{new_disp}`")
        lines.append(f"** _EventId:_ {{{{{ev.event_id}}}}}")

    return "\n".join(lines)


def format_untracked_alert_fields(
    *,
    event: NormalizedEntraEvent,
    alert_kind: str,
    reason: str,
    project_key: str,
    issue_type: str,
    tracking_label: str,
) -> dict[str, object]:
    """Build Jira issue creation payload for an untracked creation or deactivation alert."""
    summary_prefix = (
        "ALERT Untracked User Creation"
        if alert_kind == "untracked_creation"
        else "ALERT Untracked User Deactivation"
    )
    emp_display = event.employee_id_new or "None"
    description = (
        f"juicer-tracking-id: {event.user_object_id}\n\n"
        f"JUICER AUTOMATED AUDIT ALERT\n\n"
        f"Reason: {reason}\n\n"
        f"Event Details:\n"
        f"- UserPrincipalName: {event.user_principal_name}\n"
        f"- DisplayName: {event.display_name or 'Unknown'}\n"
        f"- EmployeeId: {emp_display}\n"
        f"- UserObjectId: {event.user_object_id}\n"
        f"- Operation: {event.operation_name}\n"
        f"- ActivityDateTime: {event.activity_datetime}\n"
        f"- Actor: {event.actor_display} ({event.actor_type})\n"
    )
    return {
        "project": {"key": project_key},
        "summary": f"{summary_prefix}: {event.user_principal_name}",
        "description": description,
        "issuetype": {"name": issue_type},
        "labels": [tracking_label, alert_kind],
    }
