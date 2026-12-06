# Mail Safehouse

Self-hosted backup for Microsoft 365: mail, calendars, contacts, tasks,
OneDrive and Entra ID, kept on storage you control. A simple replacement
for hosted Microsoft 365 backup services, for small organizations.

> **Beta.** Tested against a real tenant, but not yet released. Test it on a
> server you can rebuild, and keep your current backup until you have
> restored from Mail Safehouse yourself.

**Documentation:** <https://mailsafehouse.com> (beta)

## Install

On a server running **Ubuntu 26.04 LTS** (24.04 also works), or **RHEL, Rocky
Linux, AlmaLinux or Oracle Linux 9 or 10**:

```bash
curl -fsSL https://mailsafehouse.com/install.sh | bash
```

The installer checks the server, **shows what it will install and asks
before changing anything**, then:

- installs Docker Engine and the Compose plugin if they are missing (an
  existing Docker, including a commercial edition, is used as it is; one
  that is too old is reported, not replaced);
- checks that **port 8443** is free and asks for another if it is taken;
- installs Mail Safehouse in **`/opt/mailsafehouse`**, builds it and
  starts it;
- prints the web address and a one-time setup token.

Then open the address, enter the token, and follow
[first steps](docs/guide/first-steps.md). **Back up
`/opt/mailsafehouse/deploy/secrets/master_key`** off the server.

Good to know:

- **A dedicated server is recommended**: it holds a copy of your whole
  tenant. It can run alongside other containers.
- Needs 2 CPU cores, 4 GB of memory and disk space for your backups.
- Options: `--port`, `--hostname`, `--dir`, `--dry-run` (check and show the
  plan only), `--yes`. Pass them as
  `curl -fsSL …/install.sh | bash -s -- --dry-run`.
- Run the same command again to **upgrade**; settings and backups are kept.
- Other distributions: [install by hand](docs/guide/install.md#install-by-hand).

> **Security:** run it on a LAN or behind a VPN, never exposed to the
> internet. Securing network access to the server (firewalls, no port
> forwarding) is the responsibility of whoever installs it; see
> [network access](docs/planning/deployment.md#network-access-your-responsibility).

## What works today

- **Exchange Online mail**: incremental backup of every mailbox, browse and
  search by point in time, restore of messages, folders or whole mailboxes
  into the original or another mailbox. Calendars, contacts and tasks too;
  events and tasks also download as `.ics` files, contacts as `.vcf`, and
  mail as `.eml` (one message) or a ZIP of `.eml` files.
- **OneDrive for Business**: incremental backup of each user's files, with
  every download checked against Microsoft's content hash; restore of files
  or folders to their original place (keeping their dates) or another
  user's drive; files download one at a time or as a ZIP. Empty folders and
  sharing permissions are not backed up yet.
- **Entra ID**: backup of the directory's configuration (users, groups,
  roles, Conditional Access, apps, policies) with alerts when privileged
  settings change.
- **Storage**: encrypted, deduplicated, compressed repositories on local disk
  or NFS/SMB mounts; point-in-time retention.
- **Operations**: scheduled jobs with live progress, email alerts, audit log,
  Microsoft sign-in plus a local break-glass account, setup wizard that
  registers the Entra apps. UI in English, with Spanish and French in beta.
- Runs in containers on one server, installed with one command.

## Planned

- SharePoint and Teams modules; OneDrive sharing permissions and earlier
  file versions.
- S3-compatible storage with Object Lock.
- Rebuilding the catalog from a repository alone (today, back up the
  database too: see [storage](docs/planning/storage.md)).

## License

Copyright 2026 Crimson Pacific Networks. Licensed under the Apache License
2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE). The open-source software
it is built on is listed, with licenses and links, on the app's About page
and at [mailsafehouse.com/about.html](https://mailsafehouse.com/about.html).

## Building the documentation

```bash
python3 -m venv .venv-docs
. .venv-docs/bin/activate
pip install -r docs/requirements.txt
sphinx-build -W -b html docs docs/_build/html
# or live reload while writing:
sphinx-autobuild docs docs/_build/html
```
