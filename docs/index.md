# Mail Safehouse

Self-hosted backup for Microsoft 365: mail, calendars, contacts, tasks,
OneDrive and Entra ID, kept on storage you control. It runs as a few Docker
containers on one Linux server, on your own network.

:::{admonition} Beta documentation
:class: warning
Mail Safehouse and these pages are in beta. Test it on a server you can
rebuild, and keep your current backup running until you have restored from
Mail Safehouse yourself. Found a problem?
[Open an issue](https://github.com/crimpac/mailsafehouse/issues).
:::

**Start here:** {doc}`guide/install`, one command on Ubuntu 26.04 or
RHEL, Rocky Linux, AlmaLinux and Oracle Linux 9 or 10:

```bash
curl -fsSL https://mailsafehouse.com/install.sh | bash
```

```{toctree}
:caption: User guide
:maxdepth: 2

guide/install
guide/first-steps
guide/people
guide/backup-restore
guide/maintenance
about
```

```{toctree}
:caption: Design (planning documents)
:maxdepth: 2

planning/overview
planning/architecture
planning/setup
planning/authentication
planning/branding
planning/ui
planning/notifications
planning/modules
planning/storage
planning/security
planning/deployment
planning/documentation
planning/roadmap
```

```{toctree}
:caption: Development
:maxdepth: 1

development
```

```{toctree}
:caption: Decisions
:maxdepth: 1

adr/index
```
