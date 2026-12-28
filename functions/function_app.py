"""Azure Functions v2 + Durable Functions entry point for JUICER."""

from __future__ import annotations

import json
import logging
import os

import azure.durable_functions as df
import azure.functions as func

from blueprints.jira_messenger import bp as messenger_bp
from blueprints.jira_webhook import bp as webhook_bp
from juicer.config import Settings
from juicer.jira_client import CloudJiraGateway
from juicer.parsers import parse_entra_event_batch, parse_jira_webhook_payload
from juicer.router import IdentityEventRouter
from juicer.storage import AzureTableEventStore

app = df.DFApp()
app.register_blueprint(webhook_bp)
app.register_blueprint(messenger_bp)


def _build_router(settings: Settings) -> tuple[IdentityEventRouter, AzureTableEventStore]:
    conn_str = os.getenv("AZURE_TABLE_CONNECTION_STRING")
    store = AzureTableEventStore(
        endpoint=settings.table_service_endpoint,
        entra_table_name=settings.entra_events_table,
        jira_table_name=settings.jira_cache_table,
        connection_string=conn_str,
    )
    jira = CloudJiraGateway(settings)
    return IdentityEventRouter(settings=settings, store=store, jira=jira), store


async def _wake_actor(client: df.DurableOrchestrationClient, user_object_id: str) -> None:
    """Ensure the per-user Durable Actor exists and raise an external wake-up signal."""
    instance_id = IdentityEventRouter.actor_instance_id(user_object_id)
    status = await client.get_status(instance_id)
    if status is None or status.runtime_status not in (
        df.OrchestrationRuntimeStatus.Running,
        df.OrchestrationRuntimeStatus.Pending,
    ):
        await client.start_new(
            "jira_messenger",
            instance_id=instance_id,
            client_input={"user_object_id": user_object_id},
        )
    await client.raise_event(instance_id, "identity_change", {"user_object_id": user_object_id})


@app.function_name(name="entraid_eventhub_trigger")
@app.event_hub_message_trigger(
    arg_name="azevent",
    event_hub_name=os.getenv("EVH_NAME_ENTRAID", "evh-juicer-entra"),
    connection="EVH_CONNECTION",
    consumer_group=os.getenv("EVH_CONSUMER_GROUP_ENTRAID", "juicer-processor"),
)
@app.durable_client_input(client_name="starter")
async def entraid_eventhub_trigger(
    azevent: func.EventHubEvent,
    starter: df.DurableOrchestrationClient,
) -> None:
    """Ingest Entra ID Diagnostic Settings Event Hub messages and signal user Actors."""
    settings = Settings.from_env()
    payload = json.loads(azevent.get_body().decode("utf-8"))
    events = parse_entra_event_batch(
        payload,
        upn_domain_filter=settings.upn_domain_filter,
        tracked_operations=settings.tracked_operations,
    )
    if not events:
        return

    router, store = _build_router(settings)
    try:
        signaled: set[str] = set()
        for event in events:
            try:
                outcome = router.ingest_entra_event(event)
                signaled.add(outcome.event.user_object_id)
            except Exception:
                logging.exception("Failed ingesting Entra event %s", event.event_id)
                continue

        for user_object_id in signaled:
            await _wake_actor(starter, user_object_id)
    finally:
        store.close()


@app.function_name(name="jira_eventhub_trigger")
@app.event_hub_message_trigger(
    arg_name="azevent",
    event_hub_name=os.getenv("EVH_NAME_JIRA", "evh-juicer-jira"),
    connection="EVH_CONNECTION",
    consumer_group=os.getenv("EVH_CONSUMER_GROUP_JIRA", "juicer-processor"),
)
@app.durable_client_input(client_name="starter")
async def jira_eventhub_trigger(
    azevent: func.EventHubEvent,
    starter: df.DurableOrchestrationClient,
) -> None:
    """Ingest Jira issue change events from Event Hub and wake affected user Actors."""
    settings = Settings.from_env()
    payload = json.loads(azevent.get_body().decode("utf-8"))
    issue = parse_jira_webhook_payload(
        payload,
        employee_id_field=settings.jira_employee_id_field,
    )
    if issue is None:
        logging.warning("Ignoring malformed Jira Event Hub payload.")
        return

    router, store = _build_router(settings)
    try:
        affected_object_ids = router.ingest_jira_event(issue)
        for user_object_id in affected_object_ids:
            await _wake_actor(starter, user_object_id)
    finally:
        store.close()
