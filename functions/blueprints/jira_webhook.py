"""Authenticated Jira webhook HTTP ingress blueprint."""

from __future__ import annotations

import json
import logging
import os

import azure.durable_functions as df
import azure.functions as func

from juicer.security import verify_hmac_signature

bp = df.Blueprint()


def _resolve_hmac_secret() -> str:
    """Fetch the webhook HMAC secret from environment (populated via Key Vault reference)."""
    return os.getenv("JIRA_WEBHOOK_HMAC_SECRET", "")


@bp.function_name(name="jira_webhook")
@bp.route(route="jira/webhook", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
@bp.event_hub_output(
    arg_name="outputEvent",
    event_hub_name=os.getenv("EVH_NAME_JIRA", "evh-juicer-jira"),
    connection="EVH_CONNECTION",
)
def jira_webhook(
    req: func.HttpRequest,
    outputEvent: func.Out[str],
) -> func.HttpResponse:
    """Verify HMAC-SHA256 signature on inbound Jira webhooks and publish to Event Hub."""
    raw_body = req.get_body()
    signature = req.headers.get("X-Hub-Signature") or req.headers.get("X-Hub-Signature-256")
    secret = _resolve_hmac_secret()

    if not verify_hmac_signature(raw_body, signature, secret):
        logging.warning("Rejected Jira webhook with invalid or missing HMAC signature.")
        return func.HttpResponse("Invalid webhook signature.", status_code=403)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return func.HttpResponse("Malformed JSON payload.", status_code=400)

    issue_key = (payload.get("issue") or {}).get("key")
    webhook_event = payload.get("webhookEvent")
    if not issue_key or not webhook_event:
        return func.HttpResponse(
            "Invalid Jira payload: missing issue.key or webhookEvent.",
            status_code=400,
        )

    outputEvent.set(json.dumps(payload))
    logging.info("Published Jira event '%s' for issue %s to Event Hub.", webhook_event, issue_key)
    return func.HttpResponse("Accepted.", status_code=202)
