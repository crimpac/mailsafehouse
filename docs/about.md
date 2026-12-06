# License and open-source software

## Mail Safehouse

Mail Safehouse is free and open-source software, © 2026 Crimson Pacific
Networks, licensed under the
[Apache License, Version 2.0](https://www.apache.org/licenses/LICENSE-2.0).
You may use, change and share it under its terms. It comes with no warranty.

- License text: [LICENSE](https://github.com/crimpac/mailsafehouse/blob/main/LICENSE)
- Notice: [NOTICE](https://github.com/crimpac/mailsafehouse/blob/main/NOTICE)
- Source code: [github.com/crimpac/mailsafehouse](https://github.com/crimpac/mailsafehouse)

The web app shows the same information under **About** in the sidebar. That
page lists the exact versions your installation runs, and links to the full
license text of every web app package.

## Open-source software in Mail Safehouse

Mail Safehouse is built on the open-source projects below. Thank you to their
authors. Each is used under its own license, linked from its name.

```{include} _generated/third-party.md
```

## Installed by the installer

When Docker is missing, {doc}`guide/install` installs it from Docker's own
repository (apt on Ubuntu, dnf on RHEL and its relatives) or, where Docker has
no packages for an Ubuntu release yet, from Ubuntu's. Either way it is
open-source software:

| Name | License |
|---|---|
| [Docker Engine](https://docs.docker.com/engine/) (Moby) | Apache-2.0 |
| [Docker Compose](https://github.com/docker/compose) | Apache-2.0 |
| [Docker Buildx](https://github.com/docker/buildx) | Apache-2.0 |
| [containerd](https://containerd.io/) | Apache-2.0 |

Docker Desktop and the commercial Docker editions are not open source and are
not installed. If one is already present, the installer uses it as it is, under
its own terms.

## This documentation site

These pages are built with:

| Name | License |
|---|---|
| [Sphinx](https://www.sphinx-doc.org/) | BSD-2-Clause |
| [MyST-Parser](https://github.com/executablebooks/MyST-Parser) | MIT |
| [Furo](https://github.com/pradyunsg/furo) (theme) | MIT |
| [sphinx-design](https://github.com/executablebooks/sphinx-design) | MIT |
| [sphinx-copybutton](https://github.com/executablebooks/sphinx-copybutton) | MIT |
| [sphinxcontrib-mermaid](https://github.com/mgaitan/sphinxcontrib-mermaid) and [Mermaid](https://mermaid.js.org/) | BSD-2-Clause, MIT |
| [sphinx-autoapi](https://github.com/readthedocs/sphinx-autoapi) | MIT |

## Trademarks

Microsoft 365, Exchange Online, OneDrive and Entra ID are trademarks of the
Microsoft group of companies. Docker is a trademark of Docker, Inc. Mail
Safehouse is not affiliated with or endorsed by either.
