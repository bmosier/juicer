# ADR 0003: HMAC-SHA256 Webhook Gate & Passwordless Azure RBAC

- **Status:** Accepted
- **Date:** 2025-05-01

## Context

Jira Cloud webhooks must reach an internet-accessible Azure Functions HTTP endpoint (`AuthLevel.ANONYMOUS` when Atlassian cannot inject Function host keys), creating an obvious Event Hub injection vector if unauthenticated. Meanwhile, connection strings and SAS keys in app settings increase secret sprawl and rotation risk.

## Decision

1. **Mandatory HMAC-SHA256 Verification:** `/api/jira/webhook` verifies `X-Hub-Signature` against raw request bytes using `hmac.compare_digest` before deserializing JSON or emitting to Event Hubs. Missing or invalid signatures return `403 Forbidden`.
2. **Passwordless Azure Infrastructure:** Bicep enforces `allowSharedKeyAccess: false` on Storage and `disableLocalAuth: true` on Event Hubs, granting the Function App's System-Assigned Managed Identity least-privilege RBAC roles (`Storage Table Data Contributor`, `Azure Event Hubs Data Owner`, `Key Vault Secrets User`).
3. **Key Vault Secret References:** Third-party credentials (`JIRA_API_TOKEN`, `JIRA_WEBHOOK_HMAC_SECRET`) are injected strictly via `@Microsoft.KeyVault(...)` references and never stored in code or Durable Functions history.

## Consequences

- **Positive:** Eliminates unauthenticated Event Hub injection and Azure SAS/storage-key leakage.
- **Trade-off:** Local development uses Azurite/Event Hubs Emulator connection strings via git-ignored `local.settings.json`, while staging/prod stay 100% Managed Identity.
