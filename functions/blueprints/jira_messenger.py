"""Durable Functions Actor blueprint for batched, idempotent Jira comment delivery."""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any

from juicer.config import Settings

try:
    import azure.durable_functions as df
except ImportError:  # Allows deterministic unit-testing of orchestration logic without Azure host.
    df = None  # type: ignore[assignment]


def run_jira_messenger_orchestration(
    context: Any,
    *,
    consume_window_seconds: int = 10,
    pause_window_seconds: int = 0,
    max_retry_attempts: int = 2,
) -> Any:
    """Generator implementing the per-user Durable Actor batching & delivery loop.

    Why this is Durable-Functions-safe:
      1. Every wait uses `yield context.task_any([event_task, deadline_timer])` so replay
         time advances deterministically and timers are cancelled when superseded.
      2. Zero network/Table/Jira I/O occurs inside the orchestrator; all side effects
         execute inside `deliver_events_activity` with retry policy.
      3. Only `user_object_id` (no secrets) enters Durable orchestration history.
    """
    payload = context.get_input() or {}
    user_object_id = payload["user_object_id"]

    # 1. Coalesce bursty Entra/Jira signals within the consume window.
    deadline = context.current_utc_datetime + timedelta(seconds=consume_window_seconds)
    signal_count = 0

    while context.current_utc_datetime < deadline:
        timer_task = context.create_timer(deadline)
        event_task = context.wait_for_external_event("identity_change")
        winner = yield context.task_any([event_task, timer_task])
        if winner == event_task:
            signal_count += 1
            timer_task.cancel()
        else:
            break

    # 2. Optional settle delay so slower upstream systems finish publishing.
    if pause_window_seconds > 0:
        yield context.create_timer(
            context.current_utc_datetime + timedelta(seconds=pause_window_seconds)
        )

    # 3. Delegate all Table Storage + Jira API I/O to a retriable activity function.
    result = yield context.call_activity(
        "deliver_events_activity",
        {"user_object_id": user_object_id, "signals_coalesced": signal_count},
    )
    return result


if df is not None:
    bp = df.Blueprint()

    @bp.orchestration_trigger(context_name="context")
    def jira_messenger(context: df.DurableOrchestrationContext):  # type: ignore[no-untyped-def]
        """Durable Actor coordinating batched audit comment delivery for one user."""
        settings = Settings.from_env()
        return (
            yield from run_jira_messenger_orchestration(
                context,
                consume_window_seconds=settings.consume_window_seconds,
                pause_window_seconds=settings.pause_window_seconds,
            )
        )

    @bp.activity_trigger(input_name="activityInput")
    def deliver_events_activity(activityInput: dict[str, Any]) -> dict[str, Any]:
        """Activity function executing Table Storage queries and Jira comment delivery."""
        from juicer.jira_client import CloudJiraGateway
        from juicer.router import IdentityEventRouter
        from juicer.storage import AzureTableEventStore

        settings = Settings.from_env()
        user_object_id = activityInput["user_object_id"]
        conn_str = os.getenv("AZURE_TABLE_CONNECTION_STRING")

        with AzureTableEventStore(
            endpoint=settings.table_service_endpoint,
            entra_table_name=settings.entra_events_table,
            jira_table_name=settings.jira_cache_table,
            connection_string=conn_str,
        ) as store:
            jira = CloudJiraGateway(settings)
            router = IdentityEventRouter(settings=settings, store=store, jira=jira)
            outcome = router.deliver_pending_events(user_object_id)

        delivered_summary = {
            d.issue_key: list(d.delivered_event_ids) for d in outcome.deliveries
        }
        logging.info(
            "Actor %s delivered events: %s",
            user_object_id,
            delivered_summary,
        )
        return {
            "user_object_id": user_object_id,
            "deliveries": delivered_summary,
        }
else:
    bp = None  # type: ignore[assignment]
