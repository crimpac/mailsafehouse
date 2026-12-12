"""A mock of the Mail Safehouse API, for UI checks and documentation screenshots.

Made-up data only (Contoso). Run it, then the web app against it:

    python3 scripts/mockapi.py 8099
    cd frontend && MAILSAFEHOUSE_DEV_API=http://127.0.0.1:8099 npx vite --port 5199

It answers as a signed-in admin. Flags change that while it runs, e.g.
``curl -X POST localhost:8099/__mock -d '{"anon": true}'``:

- ``anon``: not signed in (the sign-in page shows);
- ``dark``: the organization's default theme is dark;
- ``slow``: most answers take 1.5 seconds (to check loading states);
- ``first_run``: no admin yet (the first-run setup page shows);
- ``wizard``: where the setup wizard is: ``idle``, ``waiting`` (for the
  Microsoft sign-in), ``signed_in``, ``provisioning``, ``storage`` (applied,
  no storage yet), ``job`` (no job yet) or ``done`` (the default).

Writes (POST, PUT) change nothing except the setup wizard's choices.

Modules, the setup wizard's app plan and its step labels come from the real
backend, saved in ``mock_data.json``. After changing them, refresh it with
the backend's environment:

    backend/.venv/bin/python scripts/mockapi.py --refresh
"""

import json
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).parent
VERSION = re.search(
    r'__version__ = "([^"]+)"', (HERE.parent / "backend/src/mailsafehouse/__init__.py").read_text()
)[1]
FLAGS = {"anon": False, "dark": False, "slow": False, "first_run": False, "wizard": "done"}
now = datetime.now(UTC)
DATA_FILE = HERE / "mock_data.json"


def refresh():
    """Write ``mock_data.json`` from the backend (run with its Python)."""
    import types

    from mailsafehouse.api.routes_modules import _out
    from mailsafehouse.api.routes_setup import _planned
    from mailsafehouse.modules.registry import ModuleRegistry
    from mailsafehouse.setup import connect

    reg = ModuleRegistry.from_entry_points()
    services = types.SimpleNamespace(registry=reg)
    on = types.SimpleNamespace(config=None, enabled=True)
    configs = {m: reg.parse_config(m, None) for m in reg.ids()}
    data = {
        "modules": [_out(services, m, on).model_dump(mode="json") for m in reg.ids()],
        "plan": [p.model_dump(mode="json") for p in _planned(connect.plans(services, configs, "https://backup.contoso.com"))],
        "steps": connect.STEP_LABELS,
    }
    DATA_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def iso(**kw):
    return (now - timedelta(**kw)).isoformat()


MODULES = json.loads(DATA_FILE.read_text())["modules"] if DATA_FILE.exists() else []

def run(id, job_id, status, hours_ago, minutes, new=0, changed=0, deleted=0, kind="backup", name="Nightly backup", error=None):
    started = now - timedelta(hours=hours_ago)
    finished = None if status in ("running", "queued") else started + timedelta(minutes=minutes)
    return {
        "id": id, "job_id": job_id, "kind": kind, "status": status, "requested_by": "schedule",
        "queued_at": started.isoformat(), "started_at": started.isoformat(),
        "finished_at": finished.isoformat() if finished else None, "error": error,
        "stats": {"totals": {"new": new, "changed": changed, "deleted": deleted, "unchanged": 48211, "bytes": 2_300_000_000},
                  "objects": [
                      {"module": m, "object": o, "new": n, "changed": c, "deleted": d, "unchanged": u, "bytes": b, "error": None,
                       "outcome": "complete", "held_items": u + n + c}
                      for m, o, n, c, d, u, b in [
                          ("entra", "Users", 0, 2, 0, 23, 41_000), ("entra", "Conditional Access", 0, 1, 0, 3, 9_000),
                          ("exchange", "Megan Bowen", new // 3, changed // 2, deleted, 18_030, 1_100_000_000),
                          ("exchange", "Adele Vance", new // 4, changed // 4, 0, 9_300, 700_000_000),
                          ("onedrive", "Megan Bowen", new // 6, 2, 0, 1_280, 500_000_000)]] if new else []},
        "progress": ({"phase": "backing_up", "modules_total": 3, "modules_done": 1, "module": "onedrive",
                      "module_name": "OneDrive", "noun": ["drive", "drives"], "objects_total": 12, "objects_done": 5,
                      "object": "Megan Bowen"} if status == "running" else {"phase": "done"}),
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



# -- browse ------------------------------------------------------------------

def _obj(id, module, kind, name, items, meta=None, gone=False, hold=False):
    mod = next((m for m in MODULES if m["id"] == module), {"display_name": module})
    return {"id": id, "module_id": module, "module_name": mod["display_name"], "kind": kind,
            "external_id": f"{id:04d}aaaa-0000-4000-8000-00000000{id:04d}", "display_name": name,
            "metadata": meta or {}, "items": items, "last_backup_at": RUNS[1]["finished_at"], "gone": gone,
            "hold": hold, "hold_reason": "Legal matter 2026-14" if hold else None,
            "hold_by": "megan@contoso.com" if hold else None, "hold_at": iso(days=30) if hold else None}

OBJECTS = [
    _obj(1, "exchange", "mailbox", "Megan Bowen", 18342, {"mail": "megan@contoso.com", "type": "user"}),
    _obj(2, "exchange", "mailbox", "Adele Vance", 9411, {"mail": "adele@contoso.com", "type": "user"}),
    _obj(3, "exchange", "mailbox", "Contoso Sales", 2210, {"mail": "sales@contoso.com", "type": "shared"}),
    _obj(4, "exchange", "mailbox", "Lee Gu", 6120, {"mail": "lee@contoso.com", "type": "user"}, gone=True, hold=True),
    _obj(5, "onedrive", "drive", "Megan Bowen", 1290, {"upn": "megan@contoso.com"}),
    _obj(6, "onedrive", "drive", "Adele Vance", 655, {"upn": "adele@contoso.com"}),
    _obj(7, "entra", "category", "Users", 25),
    _obj(8, "entra", "category", "Groups", 9),
    _obj(9, "entra", "category", "Conditional Access", 4),
]

PEOPLE = [("Adele Vance", "adele"), ("Alex Wilber", "alexw"), ("Diego Siciliani", "diegos"),
          ("Grady Archie", "gradya"), ("Isaiah Langer", "isaiahl"), ("Johanna Lorenz", "johannal"),
          ("Lidia Holloway", "lidiah"), ("Nestor Wilke", "nestorw"), ("Patti Fernandez", "pattif")]
MAIL = [
    ("Inbox", "Patti Fernandez", "pattif", "Q4 budget review: final numbers", 2),
    ("Inbox", "Diego Siciliani", "diegos", "Re: Contract renewal for Fabrikam", 5),
    ("Inbox", "Alex Wilber", "alexw", "Team offsite – agenda draft", 9),
    ("Inbox", "Microsoft 365", "no-reply", "Your weekly usage report", 20),
    ("Inbox", "Johanna Lorenz", "johannal", "Invoice INV-20431 approved", 26),
    ("Inbox", "Grady Archie", "gradya", "Lunch on Thursday?", 30),
    ("Inbox", "Lidia Holloway", "lidiah", "Customer survey results", 44),
    ("Inbox/Projects", "Nestor Wilke", "nestorw", "Project Falcon status update", 50),
    ("Inbox/Projects", "Isaiah Langer", "isaiahl", "Falcon: design review notes", 70),
    ("Inbox/Projects", "Nestor Wilke", "nestorw", "Re: Falcon launch date", 96),
    ("Sent Items", "Megan Bowen", "megan", "Re: Q4 budget review: final numbers", 3),
    ("Sent Items", "Megan Bowen", "megan", "Offsite RSVP", 12),
    ("Archive", "Adele Vance", "adele", "2025 planning kickoff", 400),
    ("Archive", "Patti Fernandez", "pattif", "Holiday schedule", 520),
]

def _addr(name, alias):
    return f"{name} <{alias}@contoso.com>"

ITEMS = [
    {"item_id": 100 + n, "version_id": 500 + n, "item_key": f"msg{n}", "item_type": "message", "name": subject,
     "path": path, "metadata": {"from": _addr(name, alias), "received": iso(hours=hours), "to": _addr("Megan Bowen", "megan"),
                                "read": hours > 4, "attachments": n in (0, 4)},
     "deleted": False, "size": 18_000 + 3_700 * n, "valid_from": iso(hours=hours - 1)}
    for n, (path, name, alias, subject, hours) in enumerate(MAIL)
]
ITEMS.append({**ITEMS[5], "item_id": 199, "version_id": 599, "item_key": "msg-del", "name": "Parking passes for December",
              "deleted": True, "metadata": {**ITEMS[5]["metadata"], "from": _addr("Alex Wilber", "alexw")}})

FILES = [
    {"item_id": 300 + n, "version_id": 700 + n, "item_key": f"f{n}", "item_type": "file", "name": name, "path": path,
     "metadata": {"modified": iso(days=days), "modified_by": by}, "deleted": False, "size": size, "valid_from": iso(days=days)}
    for n, (path, name, days, by, size) in enumerate([
        ("Documents", "Q4 Budget.xlsx", 1, "Patti Fernandez", 482_000),
        ("Documents", "Board presentation.pptx", 3, "Megan Bowen", 6_200_000),
        ("Documents/Contracts", "Fabrikam renewal.docx", 5, "Diego Siciliani", 210_000),
        ("Documents/Contracts", "NDA template.docx", 60, "Megan Bowen", 88_000),
        ("Pictures", "Offsite 2025.jpg", 200, "Megan Bowen", 3_400_000),
    ])
]

def _items(oid, q, path, deleted):
    rows = FILES if oid in (5, 6) else ITEMS if oid in (1, 2, 3, 4) else []
    shown = [r for r in rows if deleted or not r["deleted"]]
    paths = {}
    for r in shown:
        paths[r["path"]] = paths.get(r["path"], 0) + 1
    if path is not None:
        shown = [r for r in shown if r["path"] == path or r["path"].startswith(path + "/")]
    if q:
        shown = [r for r in shown if q.lower() in (r["name"] + json.dumps(r["metadata"])).lower()]
    return {"total": len(shown), "items": shown, "paths": paths}

CHANGES = [
    {"change": c, "item_id": it["item_id"], "item_type": "message", "name": it["name"], "path": it["path"],
     "version_id": it["version_id"], "previous_version_id": it["version_id"] - 50 if c == "changed" else None, "at": it["valid_from"]}
    for c, it in [("new", ITEMS[0]), ("new", ITEMS[1]), ("changed", ITEMS[3]), ("new", ITEMS[10]), ("deleted", ITEMS[-1])]
]

def _message(vid):
    it = next((i for i in ITEMS if i["version_id"] == vid), ITEMS[0])
    return {"subject": it["name"], "sender": it["metadata"]["from"], "to": it["metadata"]["to"], "cc": "",
            "date": it["metadata"]["received"], "body_was_html": True, "truncated": False,
            "body": "Hi Megan,\n\nAttached are the final Q4 numbers. Travel came in 4% under plan; the extra "
                    "headcount for support is in from November.\n\nCan we go through them on Thursday before "
                    "the board pack goes out?\n\nThanks,\nPatti",
            "attachments": [{"filename": "Q4 Budget.xlsx", "content_type": "application/vnd.ms-excel", "size": 482_000}]
            if it["metadata"]["attachments"] else []}

ROUTES |= {
    "/browse/snapshots": [{"run_id": r["id"], "job_id": r["job_id"], "at": r["finished_at"], "status": r["status"]}
                          for r in RUNS if r["kind"] == "backup" and r["finished_at"] and r["status"] != "failed"],
    "/browse/areas": [{"module_id": m, "module_name": n, "objects": c}
                      for m, n, c in [("exchange", "Exchange Online", 4), ("onedrive", "OneDrive", 2), ("entra", "Entra ID", 9)]],
}

# -- setup wizard and first run ----------------------------------------------

DATA = json.loads(DATA_FILE.read_text()) if DATA_FILE.exists() else {"plan": [], "steps": {}}
WIZARD["plan"] = DATA["plan"]
WIZARD["choices"]["people"] = [{"id": "p1", "name": "Adele Vance", "upn": "adele@contoso.com",
                                "email": "adele@contoso.com", "role": "restore_operator"}]

def _wizard():
    stage = FLAGS["wizard"]
    st = dict(WIZARD["state"])
    if stage == "idle":
        st |= {"status": "idle", "session_expires_at": None}
    elif stage == "waiting":
        st |= {"status": "waiting", "session_expires_at": None, "user_code": "H7KQ-2MXP",
               "verification_uri": "https://microsoft.com/devicelogin", "expires_at": iso(minutes=-14)}
    elif stage == "provisioning":
        keys = list(DATA["steps"])
        st |= {"status": "provisioning", "session_expires_at": None, "message": "",
               "steps": [{"key": k, "label": v, "status": "done" if n < 4 else "running" if n == 4 else "pending", "detail": ""}
                         for n, (k, v) in enumerate(DATA["steps"].items())] if keys else []}
    elif stage in ("storage", "job", "done"):
        st |= {"status": "done", "session_expires_at": None, "message": "Connected to Contoso.",
               "steps": [{"key": k, "label": v, "status": "done", "detail": ""} for k, v in DATA["steps"].items()]}
    return {**WIZARD, "state": st, "server_time": datetime.now(UTC).isoformat()}

ENROLMENT = {"username": "breakglass", "totp_secret": "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
             "totp_uri": "otpauth://totp/Mail%20Safehouse:breakglass?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=Mail%20Safehouse",
             "recovery_codes": ["7KQ2-MX4P", "HD8W-2NQF", "P4ZC-VT6R", "Q9LM-3BXE", "W2RT-8KJD",
                                "C6NV-H3QA", "J5XP-7MWL", "T8GD-4FZK", "B3YH-9RCN", "M7QE-5UVS"]}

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

    def _body(self):
        return json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path.removeprefix("/api/v1").rstrip("/") or "/"
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if FLAGS["slow"] and path not in ("/auth/session", "/branding", "/system", "/runs"):
            time.sleep(1.5)
        stage = FLAGS["wizard"]
        if path == "/auth/session" and (FLAGS["anon"] or FLAGS["first_run"]):
            return self._send(401, {"detail": "not signed in"})
        if path == "/auth/session" and stage != "done":
            # Setting up: only the break-glass admin exists so far.
            return self._send(200, {"username": "breakglass", "display_name": "Break-glass 1", "role": "admin",
                                    "method": "local", "break_glass": True, "csrf_token": "x"})
        if path in ("/runs", "/events") and stage != "done":
            return self._send(200, [])
        if path == "/auth/options":
            return self._send(200, {"entra_enabled": not FLAGS["first_run"], "bootstrap_required": FLAGS["first_run"]})
        if path == "/system":
            first = FLAGS["first_run"]
            return self._send(200, {**ROUTES["/system"], "setup_complete": not first and stage == "done",
                                    "has_admin": not first, "tenant_connected": stage in ("storage", "job", "done")})
        if path == "/branding":
            return self._send(200, {**BRANDING, "default_theme": "dark" if FLAGS["dark"] else "light"})
        if path == "/setup/wizard":
            return self._send(200, _wizard())
        if path == "/setup/wizard/people":
            q = query.get("q", "").lower()
            return self._send(200, [{"id": a, "name": n, "upn": f"{a}@contoso.com", "email": f"{a}@contoso.com", "role": "auditor"}
                                    for n, a in PEOPLE if q in n.lower()])
        if path == "/repositories" and stage not in ("job", "done"):
            return self._send(200, [])
        if path == "/jobs" and stage != "done":
            return self._send(200, [])
        if path.endswith("/retention/preview"):
            return self._send(200, {"keep_days": 2555, "versions": 120, "items": 4000, "size": 1_200_000_000,
                                    "held_objects": 1, "cutoff": iso(days=2555)})
        if path == "/browse/objects":
            rows = [o for o in OBJECTS if not query.get("module_id") or o["module_id"] == query["module_id"]]
            if q := query.get("q", "").lower():
                rows = [o for o in rows if q in o["display_name"].lower()]
            return self._send(200, {"total": len(rows), "objects": rows[: int(query.get("limit", 50))]})
        parts = path.split("/")
        if path.startswith("/browse/objects/") and len(parts) == 4:
            return self._send(200, next((o for o in OBJECTS if o["id"] == int(parts[3])), OBJECTS[0]))
        if path.startswith("/browse/objects/") and parts[-1] == "items":
            return self._send(200, _items(int(parts[3]), query.get("q"), query.get("path"), query.get("include_deleted") == "true"))
        if path.startswith("/browse/objects/") and parts[-1] == "changes":
            return self._send(200, CHANGES)
        if path.startswith("/browse/versions/") and parts[-1] == "message":
            return self._send(200, _message(int(parts[3])))
        if path.startswith("/browse/items/") and parts[-1] == "versions":
            it = next((i for i in ITEMS + FILES if i["item_id"] == int(parts[3])), ITEMS[0])
            return self._send(200, [{"version_id": it["version_id"], "run_id": 40, "valid_from": it["valid_from"], "valid_to": None,
                                     "deleted": it["deleted"], "name": it["name"], "size": it["size"]}])
        if path in ROUTES:
            return self._send(200, ROUTES[path])
        self._send(404, {"detail": f"mock has no {path}"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/__mock":
            FLAGS.update({k: v for k, v in self._body().items() if k in FLAGS})
            return self._send(200, FLAGS)
        path = path.removeprefix("/api/v1").rstrip("/")
        if path == "/auth/bootstrap":
            return self._send(200, ENROLMENT)
        if path.startswith("/setup/wizard") or path.startswith("/setup/tenant"):
            return self._send(200, _wizard())
        if path == "/restores/preview":
            return self._send(200, {"items": 18342, "bytes": 4_870_000_000, "without_copy": 0, "folders": 23})
        if path == "/restores":
            return self._send(200, {**RUNS[-1], "id": 42, "status": "queued"})
        self._send(200, {})

    def do_PUT(self):
        path = urlparse(self.path).path.removeprefix("/api/v1").rstrip("/")
        body = self._body()
        if path == "/setup/wizard/choices":
            WIZARD["choices"].update({k: v for k, v in body.items() if k in WIZARD["choices"]})
            return self._send(200, _wizard())
        self._send(200, body)


if __name__ == "__main__":
    if sys.argv[1:] == ["--refresh"]:
        refresh()
        sys.exit()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
