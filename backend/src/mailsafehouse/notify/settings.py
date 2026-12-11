"""Notification settings (stored in the database, edited in the web UI)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from mailsafehouse.core.settings_store import SettingsGroup

Method = Literal["graph", "smtp"]
SEVERITY_ORDER = {"info": 0, "warning": 1, "error": 2}


class NotificationSettings(SettingsGroup):
    """Who gets email, and how it is sent.

    The SMTP password is stored separately, encrypted (``save_secrets`` with
    the same key).

    Attributes:
        enabled: Send email at all. Events are recorded either way.
        recipients: Addresses of the backup admins.
        min_severity: Lowest severity emailed immediately.
        throttle_hours: The same alert (same de-duplication key) is sent at
            most once per this many hours.
        subject_prefix: Prefix for subjects; empty means ``[<product name>]``.
        method: Primary sending method.
        fallback: Method used when the primary fails, or ``none``.
        graph_sender: Mailbox the Notifications app sends as (Graph).
        smtp_host: SMTP relay host.
        smtp_port: SMTP port.
        smtp_security: ``starttls``, implicit ``tls``, or ``none`` (trusted
            internal relay only).
        smtp_username: SMTP user; empty for no authentication.
        smtp_from: From address for SMTP.
    """

    key = "notifications"

    enabled: bool = False
    recipients: list[str] = Field(default_factory=list)
    min_severity: Literal["info", "warning", "error"] = "warning"
    throttle_hours: int = Field(6, ge=0, le=168)
    subject_prefix: str = Field("", max_length=64)
    method: Method = "graph"
    fallback: Literal["none", "graph", "smtp"] = "none"
    graph_sender: str = ""
    smtp_host: str = ""
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: str = ""
    smtp_from: str = ""
