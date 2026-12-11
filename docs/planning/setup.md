# First-run setup and tenant connection

Setup is entirely web-based. **No app registration is needed beforehand**: the
setup wizard creates and configures the Entra app registrations itself, using
a one-time **device code sign-in** by a tenant administrator.

## Before you start

Nothing is required in advance. Optionally:

- **Create the alerts mailbox yourself.** In the Exchange admin center,
  create a shared mailbox `backup-alerts@<your domain>`. The wizard finds it
  and uses it instead of creating one. The send permission still has to be
  scoped to it, so the Exchange sign-in step (or the manual commands) still
  runs; only mailbox creation is skipped.
- **Check device code sign-in is allowed** for the admin account (see
  [Fallbacks](#fallbacks)).

## Wizard steps

```{note}
Being rebuilt as the wizard below (December 2026). Built so far: step 1, and
*Microsoft 365 tenant → Connect tenant*, which signs in and creates the
Backup, Restore and Sign-in apps in one go.
```

One wizard, one step per screen, with a progress bar. Choices are saved on
the server as you go, so closing the browser or restarting the server resumes
where you left off. Only steps 2 to 6 need the Microsoft sign-in, and only
they are timed. After setup, the same screens are the places to change
things: Modules, Notifications, Users and *Connect tenant* (certificate
renewal, permission changes) keep working on their own.

```
1 Secure    2 Connect    3 Back up   4 Alerts    5 People    6 Apply     7 Store     8 Done
this     →  tenant    →  what     →  who gets →  who signs → review &  → where    → first
server      (sign in,    (modules)   email       in          create in   backups    backup
            read only)                                       Entra       go
            └──────────────── 30 minutes from sign-in to Apply ─────────┘
```

1. **Secure this server.** The one-time **setup token** printed by the
   installer (or `docker compose exec api mailsafehouse setup-token`), then
   the break-glass username and password, authenticator enrolment and
   recovery codes. It comes first because the token proves access to the
   server. This account is for emergencies when Microsoft 365 sign-in is
   unavailable; see {doc}`authentication`.
2. **Connect your tenant.** One device code sign-in by a tenant
   administrator (see [Who has to sign in](#who-has-to-sign-in)). Nothing is
   created yet: the wizard only reads, and shows what it found:

   | Shown | Read from | Scope |
   |---|---|---|
   | Organization name, verified domains | `GET /organization` | `Organization.Read.All` |
   | Licences in use (SKU name, seats used) and which workloads they include (Exchange, SharePoint/OneDrive) | `GET /subscribedSkus` (`consumedUnits`, `servicePlans`) | `Organization.Read.All` |
   | Who signed in, their email address | `GET /me` | `User.Read` |
   | Mail Safehouse apps from an earlier install, to be reused | `GET /applications?$filter=tags/any(...)` | `Application.ReadWrite.All` |

   Licence counts are seats in use per SKU, not mailboxes: a mailbox count
   needs Exchange or `User.Read.All`, which the wizard does not ask for.
3. **What to back up.** Modules are pre-ticked from what the tenant has:
   Exchange when a licence includes Exchange Online, OneDrive when one
   includes SharePoint Online, Entra ID always. Each shows the permissions it
   needs (collapsed).
4. **Alerts.** Recipients, pre-filled with the signed-in admin's address.
   How to send:
   - **A shared mailbox the wizard creates** (`backup-alerts@<domain>`,
     recommended). Creating it and scoping the send permission to it needs a
     second, short sign-in for Exchange Online during Apply; the screen says
     so.
   - **SMTP relay.**
   - **Later.**
5. **Who can sign in.** The admin who signed in is listed as Admin. Add
   others by name or email address: the wizard searches the tenant
   (`User.ReadBasic.All`) and you pick a role (Admin, Operator, Restore
   operator, Auditor). This only records the choices: the Sign-in app they
   are assigned to does not exist until Apply.
6. **Review and apply.** One screen lists everything that will be created in
   the tenant: the apps and their permissions, the role assignments, the
   alerts mailbox. **Apply** runs the provisioning (see below) with the
   progress list, then drops the sign-in.
7. **Where backups go.** Storage location (default: the `backup-repo`
   volume), repository passphrase, recovery kit download. It needs no
   Microsoft sign-in, so it is outside the timed part.
8. **Done.** Each enabled module's health check shows what it can see. **Run
   the first backup now** creates a nightly job and starts it. Next time,
   sign in with Microsoft.

### The 30-minute sign-in session

Reading first and creating at the end means the delegated token from step 2
is kept until Apply, instead of being used at once and dropped:

- **In memory only.** The token is held by the API process, never written to
  the database or disk, never logged or audited. No refresh token exists:
  `offline_access` is not requested.
- **30 minutes at most.** The session ends 30 minutes after Entra issues the
  token, or earlier if the token itself expires sooner (with a margin). The
  deadline (`session_expires_at`) is stored, so the countdown survives a page
  reload.
- **The deadline is for starting Apply.** Apply needs a few minutes left
  (the screen says when it is too late); once started it runs to the end.
- **On screen:** a countdown, "Finish these steps within 29:41". Screen
  readers hear it at 10, 5 and 1 minutes left, not every second.
- **When it ends** (deadline, cancel, server restart): the token is dropped
  and the wizard goes back to step 2, "Sign in again to continue". The
  choices made in steps 3 to 5 are kept.
- **After Apply** the token is dropped, whatever the outcome.

### Changes after setup

- **Add people:** on the Users page, **Add people** asks a tenant
  administrator to sign in again (device code) for that change only. The app
  holds no standing right to assign roles in Entra.
- **Modules:** enabling one shows the extra permissions and runs *Connect
  tenant* again to grant them.

## What happens during "Connect tenant"

```mermaid
sequenceDiagram
    participant UI as Setup wizard
    participant API as mailsafehouse api
    participant AAD as Entra ID
    participant Admin as Tenant admin (any browser)

    UI->>API: start connection
    API->>AAD: device code request (public client, delegated scopes)
    AAD-->>API: user code + verification URL
    API-->>UI: show code
    Admin->>AAD: microsoft.com/devicelogin, sign in, consent
    API->>AAD: poll until token issued
    API->>API: generate key pair (private key stays on server)
    API->>AAD: create "Mail Safehouse – Backup" app + service principal, upload public cert
    API->>AAD: grant application permissions (app role assignments) for enabled modules
    API->>AAD: create "Mail Safehouse – Restore" app the same way (write permissions)
    API->>AAD: if Graph email chosen: create "Mail Safehouse – Notifications" app (no Entra permissions)
    API->>API: discard delegated token, store tenant ID, app IDs, encrypted private keys
    API->>AAD: test app-only sign-in with certificate
    API-->>UI: connected
```

Key points:

- **The delegated token is kept for one setup session at most** (30 minutes,
  in memory; see above) and thrown away after Apply. No refresh token exists.
  From then on the app runs app-only with certificate credentials.
- **Private keys are generated on the server** and never leave it. Only the
  public certificate is uploaded to Entra.
- **Admin consent is granted by the wizard** by creating app role
  assignments on the Microsoft Graph service principal. Permission IDs are
  looked up by name from the tenant's Microsoft Graph service principal, not
  hard-coded.
- **Least privilege by module.** Only the enabled modules' permissions are
  granted. Enabling a module later shows "additional permissions needed" and
  runs the device code step again to add just those (and removes permissions
  for modules that were disabled, if the admin agrees).
- **Certificate renewal.** Certificates are valid for 1 year. Re-running
  *Connect tenant* issues new ones; the certificate in use stays registered
  next to the new one until the following renewal, so running jobs and Entra
  servers that have not yet seen the new key keep working. Expiry warnings
  30 days ahead are planned.
- **Idempotent.** Re-running setup finds the existing app registrations by a
  tag and updates them rather than creating duplicates.

## Who has to sign in

The admin approving the device code needs a role that can create apps and
grant application permissions to Microsoft Graph: **Global Administrator**, or
**Privileged Role Administrator** together with **Application
Administrator**. The delegated scopes requested are:

| Scope                          | Why                                                  |
|--------------------------------|------------------------------------------------------|
| `Application.ReadWrite.All`    | Create/update the app registrations and certificates |
| `AppRoleAssignment.ReadWrite.All` | Grant (admin-consent) application permissions, assign you the Admin role |
| `DelegatedPermissionGrant.ReadWrite.All` | Consent the sign-in app's `openid profile email User.Read` for all users |
| `User.Read`                    | Show who signed in, for the audit log, and their email for alerts |
| `Organization.Read.All`        | Organization name, domains and licences, to suggest modules |
| `User.ReadBasic.All`           | Find people by name or email to give them a role      |

The optional Exchange Online sign-in (for the notifications mailbox) uses
the Exchange Online PowerShell public client and the admin's Exchange admin
rights, which a Global Administrator already has.

## Which client starts the device code flow

A device code flow needs a public client application ID before our own apps
exist. Default: the Microsoft first-party **Microsoft Graph Command Line
Tools** public client, which is what Microsoft Graph PowerShell uses and is
already trusted in most tenants. The client ID is a setting, so an admin can
point it at their own public client registration instead.

## Fallbacks

- **Device code flow blocked.** Many tenants block device code flow with
  Conditional Access (Microsoft recommends this). The wizard detects the
  error and offers: (a) temporarily exclude the admin from that policy, or
  (b) **manual setup**: a step-by-step guide (with the exact permission list
  for the chosen modules) to create the app in the Entra portal, then upload
  or generate a certificate in the wizard.
- **Exchange mailbox scoping** (RBAC for Applications) needs Exchange Online
  PowerShell and cannot be done through Graph. It is optional; the docs give
  the commands for admins who want to limit which mailboxes the app can read.
