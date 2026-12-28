# ADR 0001: Partition Table Storage by Immutable Entra ObjectId

- **Status:** Accepted
- **Date:** 2025-05-01

## Context

Early prototypes partitioned Azure Table Storage by `UserPrincipalName` (UPN) or `EmployeeId`. Both choices failed under real enterprise directory behavior:
- UPNs change during onboarding corrections and legal name changes, stranding historical events in an orphaned partition.
- `EmployeeId` is absent on manually created accounts, absent from many Entra AuditLog payloads, and not enforced unique in Entra ID.

## Decision

Partition `IAMEventAggregator` exclusively by the tenant-immutable **Entra ID User `ObjectId`** (`PartitionKey = <ObjectId>`):
- Row `RowKey = "identity_aggregate"` maintains the latest merged `UserPrincipalName`, `EmployeeId`, and `DisplayName`.
- Event rows `RowKey = <EventId>` sit in the same partition for single-partition point/range queries with zero cross-partition joins.

## Consequences

- **Positive:** UPN renames and late `EmployeeId` assignments never orphan event history; per-user throughput scales horizontally across Table Storage partitions.
- **Trade-off:** Correlating inbound Jira issues (which carry `EmployeeId`) requires querying `RowKey eq 'identity_aggregate' and EmployeeId eq '...'`, which is fast at enterprise user-directory scale and naturally detects duplicate `EmployeeId` collisions.
