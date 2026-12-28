# JUICER — Just-in-time User Identity Change Event Router

[![CI](https://github.com/bmosier/juicer/actions/workflows/ci.yml/badge.svg)](https://github.com/bmosier/juicer/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Azure Durable Functions](https://img.shields.io/badge/Azure-Durable%20Functions-0078D4?logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/en-us/azure/azure-functions/durable/)
[![IaC: Bicep](https://img.shields.io/badge/IaC-Azure%20Bicep-0078D4?logo=microsoftazure&logoColor=white)](infra/main.bicep)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**JUICER** is an event-driven IAM audit & lifecycle streaming platform built for **Microsoft Entra ID**, **Azure Event Hubs**, **Azure Table Storage**, **Azure Durable Functions**, and **Jira Cloud**.

It solves a ubiquitous enterprise IAM failure mode: HRIS systems key employees by `EmployeeId`, directories mutate `UserPrincipalName` and allow non-unique or missing `EmployeeId` attributes, and ITSM change tickets (New Hire / Offboarding) routinely arrive *after* automated or manual directory changes have already happened. JUICER captures Entra ID user lifecycle events in real time, correlates identities across mutable attributes using immutable Entra `ObjectId` partitions, detects untracked creations and deactivations immediately, and delivers chronologically ordered, **at-most-once** batched audit streams to target Jira issues via per-user Durable Functions Actors.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Event Sources"]
        Entra["Entra ID<br/>Diagnostic Settings<br/>(AuditLogs)"]
        JiraWH["Jira Cloud<br/>Issue Webhooks"]
    end

    subgraph Ingress["Authenticated Ingress & Streaming"]
        WHFunc["HTTP Function<br/>/api/jira/webhook<br/>HMAC-SHA256 Gate"]
        EvhEntra["Azure Event Hub<br/>evh-juicer-entra"]
        EvhJira["Azure Event Hub<br/>evh-juicer-jira"]
    end

    subgraph Compute["Azure Functions v2 + Durable Functions"]
        EntraTrig["entraid_eventhub_trigger<br/>Normalize & Filter"]
        JiraTrig["jira_eventhub_trigger<br/>Cache & Correlate"]
        Actor["Durable Actor<br/>jira_messenger<br/>(1 instance per ObjectId)"]
        Activity["Activity Function<br/>deliver_events_activity"]
    end

    subgraph State["Storage & Secrets (Managed Identity RBAC)"]
        TableEntra["Azure Table Storage<br/>IAMEventAggregator<br/>PK=ObjectId"]
        TableJira["Azure Table Storage<br/>JiraMirrorCache<br/>PK=IssueKey"]
        KV["Azure Key Vault<br/>Jira API Token &<br/>Webhook HMAC Secret"]
    end

    subgraph Target["System of Record"]
        JiraAPI["Jira Cloud REST API<br/>Batched Audit Comments &<br/>Untracked Change Alerts"]
    end

    Entra --> EvhEntra --> EntraTrig
    JiraWH -->|"X-Hub-Signature"| WHFunc --> EvhJira --> JiraTrig

    EntraTrig --> TableEntra
    EntraTrig -->|"Raise signal"| Actor
    EntraTrig -.->|"Untracked creation /<br/>deactivation alert"| JiraAPI

    JiraTrig --> TableJira
    JiraTrig -->|"Wake matching actors"| Actor

    Actor -->|"Coalesce window<br/>task_any(event, timer)"| Activity
    Activity <--> TableEntra
    Activity <--> TableJira
    Activity -->|"Idempotent comments"| JiraAPI
    KV -.->|"Key Vault References"| WHFunc
    KV -.->|"Key Vault References"| Activity
```

### Out-of-Order & Late-Ticket Reconciliation Flow

```mermaid
sequenceDiagram
    autonumber
    participant Admin as Entra ID / Admin
    participant Router as JUICER Router
    participant Store as Table Storage (PK=ObjectId)
    participant Actor as Durable Actor (jira_messenger)
    participant Jira as Jira Cloud

    Admin->>Router: Add user (No EmployeeId)
    Router->>Store: Upsert identity_aggregate + evt-1
    Router->>Jira: Create IAMALERT-101 (juicer-tracking-id: ObjectId)
    Router->>Actor: Signal identity_change
    Actor->>Jira: Post batched comment [evt-1] to IAMALERT-101
    Actor->>Store: Mark evt-1 Delivered_IAMALERT_101

    Note over Admin,Jira: Hours later: Admin fixes EmployeeId & HR opens ITSD-402

    Admin->>Router: Update user (EmployeeId=EMP-20099)
    Router->>Store: Merge identity_aggregate (EMP-20099) + evt-2
    Jira->>Router: Webhook jira:issue_created (ITSD-402, EMP-20099)
    Router->>Store: Upsert JiraMirrorCache (ITSD-402)
    Router->>Actor: Wake actor for ObjectId
    Actor->>Jira: Backfill [evt-1, evt-2] to ITSD-402
    Actor->>Jira: Post delta [evt-2] to IAMALERT-101
    Actor->>Store: Mark delivery timestamps (zero duplicates)
```

---

## Quickstart (Zero Cloud Required — 10 Seconds)

The core routing engine, security verifier, parsers, and simulator have **zero third-party runtime dependencies**, so you can run the full 6-scenario enterprise simulation and the complete unit/orchestration test suite locally with nothing but Python 3.11+:

```bash
git clone https://github.com/bmosier/juicer.git
cd juicer

# Run the interactive 6-scenario simulation (HMAC gate, onboarding, shadow-IT alert,
# late-ticket reconciliation, UPN rename, untracked deactivation)
make demo

# Run the full test suite (parsers, HMAC, Table storage, router, Durable Actor replay)
make test
```

### Optional: Full Dev Tooling & Local Azure Emulators

```bash
# Install dev & Azure SDK extras
pip install -e ".[dev,azure]"

# Run pytest with coverage, ruff lint/format, and mypy
pytest -v --cov=juicer
make lint
make typecheck

# Spin up local Azurite (Table/Blob/Queue) + Azure Event Hubs Emulator
make emulator-up
cp functions/local.settings.example.json functions/local.settings.json
```

---

## Implemented Engineering Patterns

Every pattern below is directly implemented and verified by automated tests:

| Pattern | Implementation | Where |
| :--- | :--- | :--- |
| **Immutable Partition Aggregate** | Partitions Table Storage by Entra `ObjectId` with an `identity_aggregate` row alongside immutable event rows — surviving UPN renames and EmployeeId edits without data loss. | [`src/juicer/storage.py`](src/juicer/storage.py) |
| **Durable Actor / Debounce Window** | One `jira_messenger` orchestrator per user coalescing bursty signals with `context.task_any([event_task, timer_task])` and cancelling superseded timers before invoking an activity function. | [`functions/blueprints/jira_messenger.py`](functions/blueprints/jira_messenger.py) |
| **Idempotent Per-Issue Delivery** | Marks each event entity with a per-issue delivery timestamp (`Delivered_<IssueKey>`), guaranteeing at-most-once delivery per target while still backfilling new tickets automatically. | [`src/juicer/router.py`](src/juicer/router.py) |
| **Constant-Time HMAC Gate** | Verifies Atlassian `X-Hub-Signature: sha256=<hex>` using `hmac.compare_digest` over raw request bytes before publishing to Event Hubs. | [`src/juicer/security.py`](src/juicer/security.py) |
| **Zero-Secret IaC (Managed Identity)** | Modular Azure Bicep deploys Storage, Event Hubs, Key Vault, and Function App with `allowSharedKeyAccess: false`, `disableLocalAuth: true`, RBAC assignments, and Key Vault secret references. | [`infra/main.bicep`](infra/main.bicep) |
| **Ports & Adapters (Hexagonal)** | Core domain depends only on `IdentityEventStore` and `JiraGateway` protocols — enabling instant offline tests and zero-cloud demos alongside production Azure SDK adapters. | [`src/juicer/storage.py`](src/juicer/storage.py), [`src/juicer/jira_client.py`](src/juicer/jira_client.py) |

---

## Key Capabilities

- **Multi-Record Event Hub Batch Safety**: Orders `Add user` ahead of `Update user` within bundled Entra Diagnostic payloads and safely skips out-of-scope operations/domains without aborting remaining batch records.
- **Safe Entra Attribute Unwrapping**: Uses `json.loads()` instead of naive string stripping to decode Entra `modifiedProperties` values without corrupting strings containing brackets or quotes.
- **Untracked User Creation & Deactivation Alerts**: Queries Jira via targeted server-side JQL (`cf[...]` + tracking marker), deduplicates existing alerts by immutable `ObjectId`, and handles `None` descriptions safely.
- **Manual Killswitch**: Removing the configured tracking label (`juicer-tracked`) from any Jira issue immediately unlinks it from future comment delivery without code changes.

---

## Production Deployment (Azure Bicep + OIDC)

```bash
az group create --name rg-juicer-dev-eastus --location eastus

az deployment group create \
  --resource-group rg-juicer-dev-eastus \
  --template-file infra/main.bicep \
  --parameters infra/main.bicepparam
```

Store `jira-api-token` and `jira-webhook-hmac-secret` in the provisioned Key Vault, then trigger the OIDC deployment workflow in [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml).

---

## Architecture Decision Records (ADRs)

- [ADR 0001 — Immutable Entra ObjectId Partitioning vs. UPN / EmployeeId](docs/adr/0001-immutable-objectid-partitioning.md)
- [ADR 0002 — Durable Functions Actor Batching & Per-Issue Idempotency](docs/adr/0002-durable-actor-batching-and-idempotency.md)
- [ADR 0003 — HMAC-SHA256 Webhook Auth & Passwordless Azure RBAC](docs/adr/0003-hmac-webhook-and-managed-identity.md)
- [System Architecture Deep Dive](docs/architecture.md)

---

## License

MIT — see [LICENSE](LICENSE).
