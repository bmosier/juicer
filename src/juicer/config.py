"""Typed runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Settings:
    """Application settings for JUICER.

    All deployment-specific identifiers (domains, Jira projects, custom field IDs,
    table names, and Key Vault names) are externalized via environment variables.
    """

    # Event filtering
    upn_domain_filter: str = "contoso.com"
    tracked_operations: tuple[str, ...] = ("Add user", "Update user", "Delete user")

    # Azure Storage Tables
    table_service_endpoint: str = "http://127.0.0.1:10002/devstoreaccount1"
    entra_events_table: str = "IAMEventAggregator"
    jira_cache_table: str = "JiraMirrorCache"

    # Event Hubs
    evh_name_entra: str = "evh-juicer-entra"
    evh_consumer_group_entra: str = "juicer-processor"
    evh_name_jira: str = "evh-juicer-jira"
    evh_consumer_group_jira: str = "juicer-processor"

    # Jira integration
    jira_base_url: str = "https://your-org.atlassian.net"
    jira_email: str = ""
    jira_api_token: str = ""
    jira_service_desk_project: str = "ITSD"
    jira_new_hire_component: str = "New Hire"
    jira_offboarding_component: str = "Offboarding"
    jira_alert_project: str = "IAMALERT"
    jira_alert_issue_type: str = "Task"
    jira_tracking_label: str = "juicer-tracked"
    jira_employee_id_field: str = "customfield_10100"
    jira_lookback_days: int = 60

    # Security
    webhook_hmac_secret: str = ""
    key_vault_url: str = ""

    # Durable Actor batching & retention
    consume_window_seconds: int = 10
    pause_window_seconds: int = 0
    max_events_per_comment: int = 50
    oldest_record_cutoff_days: int = 7

    @classmethod
    def from_env(cls) -> Settings:
        """Build Settings from process environment variables."""
        ops_raw = os.getenv("JUICER_TRACKED_OPERATIONS", "Add user,Update user,Delete user")
        tracked_ops = tuple(op.strip() for op in ops_raw.split(",") if op.strip())
        return cls(
            upn_domain_filter=os.getenv("UPN_DOMAIN_FILTER", "contoso.com").strip().lower(),
            tracked_operations=tracked_ops,
            table_service_endpoint=os.getenv(
                "TABLE_SERVICE_ENDPOINT", "http://127.0.0.1:10002/devstoreaccount1"
            ),
            entra_events_table=os.getenv("TABLE_NAME_ENTRA", "IAMEventAggregator"),
            jira_cache_table=os.getenv("TABLE_NAME_JIRA", "JiraMirrorCache"),
            evh_name_entra=os.getenv("EVH_NAME_ENTRAID", "evh-juicer-entra"),
            evh_consumer_group_entra=os.getenv("EVH_CONSUMER_GROUP_ENTRAID", "juicer-processor"),
            evh_name_jira=os.getenv("EVH_NAME_JIRA", "evh-juicer-jira"),
            evh_consumer_group_jira=os.getenv("EVH_CONSUMER_GROUP_JIRA", "juicer-processor"),
            jira_base_url=os.getenv("JIRA_BASE_URL", "https://your-org.atlassian.net"),
            jira_email=os.getenv("JIRA_EMAIL", ""),
            jira_api_token=os.getenv("JIRA_API_TOKEN", ""),
            jira_service_desk_project=os.getenv("JIRA_SERVICE_DESK_PROJECT", "ITSD"),
            jira_new_hire_component=os.getenv("JIRA_NEW_HIRE_COMPONENT", "New Hire"),
            jira_offboarding_component=os.getenv("JIRA_OFFBOARDING_COMPONENT", "Offboarding"),
            jira_alert_project=os.getenv("JIRA_ALERT_PROJECT", "IAMALERT"),
            jira_alert_issue_type=os.getenv("JIRA_ALERT_ISSUE_TYPE", "Task"),
            jira_tracking_label=os.getenv("JIRA_TRACKING_LABEL", "juicer-tracked"),
            jira_employee_id_field=os.getenv("JIRA_EMPLOYEE_ID_FIELD", "customfield_10100"),
            jira_lookback_days=int(os.getenv("JIRA_LOOKBACK_DAYS", "60")),
            webhook_hmac_secret=os.getenv("JIRA_WEBHOOK_HMAC_SECRET", ""),
            key_vault_url=os.getenv("KEY_VAULT_URL", ""),
            consume_window_seconds=int(os.getenv("JUICER_CONSUME_SECONDS", "10")),
            pause_window_seconds=int(os.getenv("JUICER_PAUSE_SECONDS", "0")),
            max_events_per_comment=int(os.getenv("JUICER_MAX_EVENTS_PER_COMMENT", "50")),
            oldest_record_cutoff_days=int(os.getenv("JUICER_OLDEST_CUTOFF_DAYS", "7")),
        )
