"""A mock of the Mail Safehouse API, for UI checks and documentation screenshots.

Made-up data only (Contoso). Run it, then the web app against it:

    python3 scripts/mockapi.py 8099
    cd frontend && MAILSAFEHOUSE_DEV_API=http://127.0.0.1:8099 npx vite --port 5199

It answers as a signed-in admin. Flags change that while it runs, e.g.
``curl -X POST localhost:8099/__mock -d '{"anon": true}'``:

- ``anon``: not signed in (the sign-in page shows);
- ``dark``: the organization's default theme is dark;
- ``slow``: most answers take 1.5 seconds (to check loading states).

Writes (POST, PUT) change nothing except the setup wizard's choices.
"""

import json
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).parent
VERSION = re.search(
    r'__version__ = "([^"]+)"', (HERE.parent / "backend/src/mailsafehouse/__init__.py").read_text()
)[1]
FLAGS = {"anon": False, "dark": False, "slow": False}
now = datetime.now(UTC)


def iso(**kw):
    return (now - timedelta(**kw)).isoformat()


MODULES = [
    {
        "id": "exchange", "display_name": "Exchange Online",
        "description": "Mail, calendars, contacts and To Do tasks of every mailbox.",
        "version": "1.4.0", "enabled": True, "config": {}, "config_schema": {},
        "backup_permissions": ["Mail.Read", "Calendars.Read", "Contacts.Read", "Tasks.Read.All"],
        "restore_permissions": ["Mail.ReadWrite", "Calendars.ReadWrite"],
        "export_formats": ["eml", "pst"], "item_types": [], "object_noun": ["mailbox", "mailboxes"], "restore": True,
    },
    {
        "id": "onedrive", "display_name": "OneDrive",
        "description": "Every user's OneDrive files, with their versions.",
        "version": "1.2.0", "enabled": True, "config": {}, "config_schema": {},
        "backup_permissions": ["Files.Read.All"], "restore_permissions": ["Files.ReadWrite.All"],
        "export_formats": ["zip"], "item_types": [], "object_noun": ["drive", "drives"], "restore": True,
    },
    {
        "id": "entra", "display_name": "Entra ID",
        "description": "Users, groups, app registrations and policies, for audit and recovery.",
        "version": "1.0.3", "enabled": True, "config": {}, "config_schema": {},
        "backup_permissions": ["Directory.Read.All", "Policy.Read.All"], "restore_permissions": [],
        "export_formats": ["json"], "item_types": [], "object_noun": ["directory", "directories"], "restore": False,
    },
    {
        "id": "sharepoint", "display_name": "SharePoint sites",
        "description": "Document libraries of SharePoint and Teams sites.",
        "version": "0.9.0", "enabled": False, "config": {}, "config_schema": {},
        "backup_permissions": ["Sites.Read.All"], "restore_permissions": ["Sites.ReadWrite.All"],
        "export_formats": ["zip"], "item_types": [], "object_noun": ["site", "sites"], "restore": True,
    },
]

def run(id, job_id, status, hours_ago, minutes, new=0, changed=0, deleted=0, kind="backup", name="Nightly backup", error=None):
    started = now - timedelta(hours=hours_ago)
    finished = None if status in ("running", "queued") else started + timedelta(minutes=minutes)
    return {
        "id": id, "job_id": job_id, "kind": kind, "status": status, "requested_by": "schedule",
        "queued_at": started.isoformat(), "started_at": started.isoformat(),
        "finished_at": finished.isoformat() if finished else None, "error": error,
        "stats": {"totals": {"new": new, "changed": changed, "deleted": deleted, "unchanged": 48211, "bytes": 2_300_000_000}},
        "progress": ({"phase": "backing_up", "modules_total": 3, "modules_done": 1, "module": "onedrive",
                      "objects_total": 12, "objects_done": 5, "object": "Megan Bowen"} if status == "running" else {"phase": "done"}),
        "stop_requested": False, "job_name": name,
    }

RUNS = [
    run(41, 1, "running", 0.3, 0),
    run(40, 1, "success", 24, 18, new=312, changed=40, deleted=3),
    run(39, 2, "warning", 26, 7, new=12, changed=2, name="Hourly mail", error="1 mailbox skipped: MailboxNotEnabledForRESTAPI"),
    run(38, 1, "success", 48, 21, new=280, changed=35),
    run(37, 1, "failed", 72, 2, name="Nightly backup", error="The repository is locked by another run."),
    run(36, None, "success", 80, 4, kind="restore", name=None),
]

JOBS = [
    {"id": 1, "name": "Nightly backup", "enabled": True, "schedule": "0 22 * * *", "repository_id": 1,
     "modules": ["exchange", "onedrive", "entra"], "selection": {}, "next_run_at": (now + timedelta(hours=5)).isoformat(), "last_run": RUNS[1]},
    {"id": 2, "name": "Hourly mail", "enabled": True, "schedule": "15 * * * *", "repository_id": 1,
     "modules": ["exchange"], "selection": {"exchange": {"include": ["a", "b", "c"]}}, "next_run_at": (now + timedelta(minutes=40)).isoformat(), "last_run": RUNS[2]},
    {"id": 3, "name": "Archive (paused)", "enabled": False, "schedule": "0 3 * * 0", "repository_id": 2,
     "modules": ["onedrive"], "selection": {}, "next_run_at": None, "last_run": None},
]

REPOS = [
    {"id": 1, "name": "Primary", "backend": "local", "location": "primary", "repo_id": "8f2c1a7e", "created_at": iso(days=40),
     "blobs": 182233, "stored_bytes": 41_800_000_000, "raw_bytes": 63_200_000_000, "error": None, "keep_days": 2555},
    {"id": 2, "name": "Offsite NAS", "backend": "local", "location": "nas/msh", "repo_id": "c0ffee12", "created_at": iso(days=12),
     "blobs": 50211, "stored_bytes": 9_100_000_000, "raw_bytes": 12_000_000_000, "error": None, "keep_days": None},
]

USERS = [
    {"id": 1, "source": "local", "username": "breakglass", "display_name": "Break-glass 1", "role": "admin", "disabled": False,
     "totp_confirmed": True, "recovery_codes_left": 10, "locked_until": None, "last_login_at": iso(hours=3)},
    {"id": 2, "source": "local", "username": "breakglass2", "display_name": "", "role": "admin", "disabled": False,
     "totp_confirmed": False, "recovery_codes_left": 10, "locked_until": None, "last_login_at": None},
    {"id": 3, "source": "entra", "username": "megan@contoso.com", "display_name": "Megan Bowen", "role": "admin", "disabled": False,
     "totp_confirmed": False, "recovery_codes_left": 0, "locked_until": None, "last_login_at": iso(hours=1)},
    {"id": 4, "source": "entra", "username": "adele@contoso.com", "display_name": "Adele Vance", "role": "restore_operator", "disabled": False,
     "totp_confirmed": False, "recovery_codes_left": 0, "locked_until": None, "last_login_at": iso(days=2)},
    {"id": 5, "source": "entra", "username": "lee@contoso.com", "display_name": "Lee Gu", "role": "auditor", "disabled": True,
     "totp_confirmed": False, "recovery_codes_left": 0, "locked_until": None, "last_login_at": iso(days=9)},
]

STEPS = [{"key": k, "label": l, "status": "done", "detail": ""} for k, l in
         [("signin", "Signed in"), ("apps", "App registrations"), ("grant", "Permissions granted"), ("store", "Saved"), ("verify", "Verified")]]
CONNECT_STATE = {"status": "done", "mode": "wizard", "session_expires_at": None, "user_code": "", "verification_uri": "",
                 "expires_at": None, "interval": 5, "message": "Connected to Contoso.", "admin_upn": "megan@contoso.com", "steps": STEPS}
TENANT = {
    "state": CONNECT_STATE,
    "tenant": {"tenant_id": "6e1b7a1e-0000-4c2b-9d1f-1234567890ab", "display_name": "Contoso", "default_domain": "contoso.com",
               "apps": [{"purpose": p, "display_name": f"Mail Safehouse – {n}", "client_id": f"0000{i}aaa-bbbb-cccc-dddd-eeeeffff0000",
                         "sp_object_id": f"1111{i}aaa-bbbb-cccc-dddd-eeeeffff0000", "cert_not_after": (now + timedelta(days=700)).isoformat(),
                         "permissions": perms}
                        for i, (p, n, perms) in enumerate([("backup", "Backup", ["Mail.Read", "Files.Read.All", "Directory.Read.All"]),
                                                            ("restore", "Restore", ["Mail.ReadWrite", "Files.ReadWrite.All"]),
                                                            ("notifications", "Notifications", ["Mail.Send"]),
                                                            ("signin", "Sign-in", [])])]},
    "plan": [], "admin_scopes": ["Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All"], "public_client_id": "x",
}

EVENTS = [
    {"id": 9, "created_at": iso(hours=26), "type": "backup.warning", "severity": "warning", "subject": "Hourly mail finished with warnings",
     "body": {}, "delivery_status": "sent", "delivered_at": iso(hours=26), "delivery_error": None, "delivery_attempts": 1},
    {"id": 8, "created_at": iso(hours=72), "type": "backup.failed", "severity": "error", "subject": "Nightly backup failed",
     "body": {}, "delivery_status": "sent", "delivered_at": iso(hours=72), "delivery_error": None, "delivery_attempts": 1},
    {"id": 7, "created_at": iso(days=5), "type": "entra.change", "severity": "info", "subject": "A conditional access policy changed",
     "body": {}, "delivery_status": "skipped", "delivered_at": None, "delivery_error": None, "delivery_attempts": 0},
]

BRANDING = {
    "product_name": "Mail Safehouse", "tagline": "Microsoft 365 backup", "primary_color": "#2563eb", "accent_color": "#0d9488",
    "default_theme": "system", "default_language": "auto", "login_message": "", "support_email": "", "support_url": None,
    "email_footer": "", "logo_url": None, "logo_dark_url": None, "favicon_url": None,
}

ROUTES = {
    "/branding": BRANDING,
    "/auth/session": {"username": "megan@contoso.com", "display_name": "Megan Bowen", "role": "admin", "method": "entra",
                      "break_glass": False, "csrf_token": "x"},
    "/auth/options": {"entra_enabled": True, "bootstrap_required": False},
    "/system": {"version": VERSION, "modules_installed": [m["id"] for m in MODULES], "module_names": [m["display_name"] for m in MODULES],
                "setup_complete": True, "has_admin": True, "tenant_connected": True, "timezone": "America/Chicago"},
    "/modules": MODULES,
    "/jobs": JOBS,
    "/runs": RUNS,
    "/repositories": REPOS,
    "/repositories/defaults": {"root": "/var/lib/mailsafehouse/backup", "min_passphrase": 16},
    "/users": USERS,
    "/setup/tenant": TENANT,
    "/events": EVENTS,
    "/permissions": {"apps": []},
    "/settings/notifications": {"enabled": False, "recipients": [], "min_severity": "warning", "throttle_hours": 6,
                                "subject_prefix": "[Mail Safehouse]", "method": "graph", "fallback": "none",
                                "graph_sender": "", "smtp_host": "", "smtp_port": 587, "smtp_security": "starttls",
                                "smtp_username": "", "smtp_from": "", "has_smtp_password": False,
                                "suggested_sender": "backup-alerts@contoso.com", "notifications_app": None, "exchange_script": ""},
    "/settings/housekeeping": {"audit_log_days": 2192, "alert_days": 365, "run_log_days": 90, "run_hour": 3},
    "/browse/snapshots": [],
    "/browse/objects": {"total": 0, "objects": []},
    "/browse/areas": [],
    "/auth/entra/config": {"enabled": True, "tenant_id": "6e1b7a1e-0000-4c2b-9d1f-1234567890ab", "client_id": "00003aaa-bbbb-cccc-dddd-eeeeffff0000",
                           "credential": "certificate", "client_secret_set": False, "redirect_uri": "https://backup.contoso.com/api/v1/auth/entra/callback"},
    "/auth/local/settings": {"allowed_networks": ["10.0.0.0/8"]},
}

WIZARD = {
    "state": {**CONNECT_STATE, "status": "signed_in", "message": "", "steps": [],
              "session_expires_at": (now + timedelta(minutes=27)).isoformat()},
    "choices": {"discovery": {"tenant_id": "6e1b7a1e-0000-4c2b-9d1f-1234567890ab", "organization": "Contoso", "domains": ["contoso.com"],
                              "admin_name": "Megan Bowen", "admin_upn": "megan@contoso.com", "admin_email": "megan@contoso.com",
                              "licences": [{"sku": "Microsoft 365 Business Premium", "in_use": 25, "exchange": True, "files": True}],
                              "existing_apps": [], "suggested_modules": ["exchange", "onedrive"]},
                "modules": None, "alert_method": None, "recipients": [], "people": []},
    "plan": [], "admin_scopes": ["Application.ReadWrite.All", "AppRoleAssignment.ReadWrite.All"], "server_time": now.isoformat(),
}
ROUTES["/setup/wizard"] = WIZARD


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path.removeprefix("/api/v1").rstrip("/") or "/"
        if FLAGS["slow"] and path not in ("/auth/session", "/branding", "/system", "/runs"):
            time.sleep(1.5)
        if path == "/auth/session" and FLAGS["anon"]:
            return self._send(401, {"detail": "not signed in"})
        if path == "/branding":
            return self._send(200, {**BRANDING, "default_theme": "dark" if FLAGS["dark"] else "light"})
        if path.endswith("/retention/preview"):
            return self._send(200, {"keep_days": 2555, "versions": 120, "items": 4000, "size": 1_200_000_000, "held_objects": 1, "cutoff": iso(days=2555)})
        if path in ROUTES:
            return self._send(200, ROUTES[path])
        self._send(404, {"detail": f"mock has no {path}"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/__mock":
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            FLAGS.update({k: bool(v) for k, v in body.items() if k in FLAGS})
            return self._send(200, FLAGS)
        self._send(200, {})

    def do_PUT(self):
        path = urlparse(self.path).path.removeprefix("/api/v1").rstrip("/")
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        if path == "/setup/wizard/choices":
            WIZARD["choices"].update({k: v for k, v in body.items() if k in WIZARD["choices"]})
            return self._send(200, WIZARD)
        self._send(200, body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
