# ADR 0002: Durable Functions Actor Batching & Per-Issue Idempotency

- **Status:** Accepted
- **Date:** 2025-05-01

## Context

Automated provisioning routinely fires 4–10 Entra `Update user` events within seconds (account creation, EmployeeId writeback, department/manager sync, license/group activation). Posting a separate Jira comment per event floods service desk tickets and hits Jira API rate limits. Conversely, naive polling scripts introduce high latency and lose real-time alerting value.

## Decision

1. **Per-User Durable Actor (`jira_messenger`):** Keyed by `jira_messenger_<ObjectId>`. When signaled, the orchestrator runs a bounded coalesce loop using `yield context.task_any([wait_for_external_event("identity_change"), create_timer(deadline)])`, cancelling superseded timers on each incoming signal.
2. **Strict Orchestrator Determinism:** All Table Storage reads/writes and Jira REST calls execute inside `deliver_events_activity`, never inside the orchestrator function. No API tokens or secrets are passed through orchestration inputs or history.
3. **Per-Issue Idempotency Markers:** Rather than a single boolean `posted=true` flag, each event row records `Delivered_<IssueKey> = <UTC timestamp>`.

## Consequences

- **Positive:** Bursts collapse into a single chronological comment per ticket; zero duplicate comments on retries; retroactive tickets receive full historical backfills independently of earlier alert tickets.
- **Trade-off:** Adds Durable Functions task hub storage overhead, which is negligible on Azure Consumption/Flex plans.
