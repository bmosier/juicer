# JUICER System Architecture

## 1. The Identity Correlation Problem

Enterprise IAM pipelines routinely span three loosely coupled systems with conflicting primary keys:

| System | Primary Key | Mutability & Uniqueness Caveats |
| :--- | :--- | :--- |
| **HRIS** (e.g., SuccessFactors, Workday) | `EmployeeId` | Immutable per person, but missing on manual/shadow-IT Entra accounts and *not* enforced unique by Entra ID. |
| **Directory** (Microsoft Entra ID) | `ObjectId` (GUID) | Truly immutable per tenant, but HR and ITSM tickets do not know it ahead of time. `UserPrincipalName` is unique but mutable (name changes, domain migrations). |
| **ITSM** (Jira Service Management) | `IssueKey` | Correlates via custom `EmployeeId` field on New Hire / Offboarding tickets, which may arrive *after* provisioning events or contain typos. |

JUICER resolves this mismatch by separating **ingestion partitioning** (always keyed by immutable `ObjectId`) from **routing correlation** (dynamically resolved via the `identity_aggregate` projection and `JiraMirrorCache`).

---

## 2. Table Storage Data Model

### `IAMEventAggregator` Table

| PartitionKey | RowKey | Purpose | Key Properties |
| :--- | :--- | :--- | :--- |
| `<EntraObjectId>` | `identity_aggregate` | Latest correlated identity projection | `UserPrincipalName`, `EmployeeId`, `DisplayName`, `LastEventTime` |
| `<EntraObjectId>` | `<EventId>` | Immutable Entra audit event record | `OperationName`, `ActivityDateTime`, `ActorDisplay`, `Prop_*`, `Delivered_<IssueKey>` |

Using `UpdateMode.MERGE` and omitting `None` fields on `identity_aggregate` guarantees that subsequent `Update user` events without an `EmployeeId` delta never clobber the cached `EmployeeId`.

### `JiraMirrorCache` Table

| PartitionKey | RowKey | Purpose | Key Properties |
| :--- | :--- | :--- | :--- |
| `<IssueKey>` | `issue_aggregate` | Latest Jira issue state from webhook | `ProjectKey`, `Status`, `Components`, `Labels`, `EmployeeId`, `TrackedObjectId` |

---

## 3. Failure Modes & Handling

| Failure Mode | JUICER Behavior |
| :--- | :--- |
| Entra user created manually without `EmployeeId` | Event is stored under `ObjectId`; an alert issue is opened in `JIRA_ALERT_PROJECT` stamped with `juicer-tracking-id: <ObjectId>`. |
| Admin later populates `EmployeeId` & HR creates New Hire ticket | Aggregate merges `EmployeeId`; Jira webhook wakes the user's Actor; full chronological event history backfills onto the New Hire ticket without duplicating comments on the alert ticket. |
| Duplicate `EmployeeId` assigned to two Entra accounts | `find_aggregates_by_employee_id` returns both accounts so both change streams surface on the ticket, making the collision immediately visible to IAM engineers. |
| UPN renamed mid-onboarding | `PartitionKey` (`ObjectId`) does not change; `identity_aggregate.UserPrincipalName` updates in place while retaining `EmployeeId` and full history. |
| Out-of-scope record inside a multi-record Event Hub batch | Filtered record is skipped via `continue`; remaining valid records in the batch are processed normally with `Add user` ordered ahead of `Update user`. |
| Duplicate Event Hub delivery or Actor replay | Per-issue `Delivered_<IssueKey>` markers make comment delivery strictly idempotent. |
| Unwanted comments on a resolved or mis-linked ticket | Removing the `juicer-tracked` label in Jira immediately halts delivery to that issue. |
