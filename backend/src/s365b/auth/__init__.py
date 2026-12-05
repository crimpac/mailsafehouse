"""Authentication and authorisation for the web UI.

* **Entra ID** (OpenID Connect) for day-to-day sign-in; roles come from app
  roles assigned in Entra.
* **Local break-glass admins** for when Microsoft 365 is unavailable:
  password + TOTP (or a one-time recovery code), optional network
  allow-list, and an alert on every use.

Sessions are server-side; the browser holds only an opaque cookie.
"""
