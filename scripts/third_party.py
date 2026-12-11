"""List the open-source software in Mail Safehouse's web app, with licences.

Run it after changing the web app's dependencies (``python3
scripts/third_party.py`` from the repository root, after ``npm ci`` in
``frontend``); a frontend test fails while it is out of date. It writes:

- ``frontend/src/generated/third-party.json``: the containers the
  deployment runs and the packages of the web app's ``dependencies`` (not
  build tools), for the About page;
- ``frontend/public/third-party-licenses.txt``: the full licence text of
  each of those packages, served beside the web app;
- ``frontend/public/LICENSE.txt`` and ``NOTICE.txt``: copies of the
  project's own, which the About page shows;
- ``docs/_generated/third-party.md``: the same list for the documentation
  site, with the server's Python packages added.

The server's Python packages are listed by the server itself, from what is
installed where it runs (``mailsafehouse.core.third_party``); each carries its own
licence file in the image. For the docs, this script reads them from the
backend's development environment (``backend/.venv``), so run it with that
installed and up to date.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

# The containers the deployment runs (deploy/compose.yaml and Dockerfile).
CONTAINERS = [
    {
        "name": "Python",
        "version": "3.13",
        "license": "PSF-2.0",
        "url": "https://www.python.org/",
        "part": "container",
    },
    {
        "name": "PostgreSQL",
        "version": "17",
        "license": "PostgreSQL",
        "url": "https://www.postgresql.org/",
        "part": "container",
    },
    {
        "name": "Caddy",
        "version": "2",
        "license": "Apache-2.0",
        "url": "https://caddyserver.com/",
        "part": "container",
    },
]

LICENSE_FILE = re.compile(r"^(licen[cs]e|copying|notice)", re.IGNORECASE)


def _package_dir(name: str, base: Path) -> Path:
    """Where node resolves a package from ``base`` (nested first, then up)."""
    for folder in [base, *base.parents]:
        candidate = folder / "node_modules" / name
        if candidate.is_dir():
            return candidate
        if folder == FRONTEND:
            break
    raise FileNotFoundError(name)


def web_packages() -> tuple[list[dict[str, str]], list[str]]:
    """The packages bundled into the web app, and their licence texts.

    Returns:
        Entries, and one licence section per package.
    """
    top = json.loads((FRONTEND / "package.json").read_text())
    todo = [(n, FRONTEND) for n in top.get("dependencies", {})]
    seen: dict[str, dict[str, str]] = {}
    texts: dict[str, str] = {}
    while todo:
        name, base = todo.pop()
        folder = _package_dir(name, base)
        pkg = json.loads((folder / "package.json").read_text())
        key = f"{pkg['name']}@{pkg['version']}"
        if key in seen:
            continue
        repo = pkg.get("repository")
        url = pkg.get("homepage") or (repo.get("url") if isinstance(repo, dict) else repo) or ""
        url = re.sub(r"^git\+|\.git$", "", str(url)).replace("git://", "https://")
        if re.fullmatch(r"[\w.-]+/[\w.-]+", url):  # "owner/repo" means GitHub
            url = f"https://github.com/{url}"
        url = url.replace("http://", "https://")
        seen[key] = {
            "name": pkg["name"],
            "version": pkg["version"],
            "license": str(pkg.get("license") or "see package"),
            "url": url,
            "part": "web",
        }
        files = sorted(p for p in folder.iterdir() if p.is_file() and LICENSE_FILE.match(p.name))
        body = "\n\n".join(f.read_text(errors="replace").strip() for f in files)
        texts[key] = body or f"License: {seen[key]['license']} (no licence file in the package)"
        todo.extend((dep, folder) for dep in pkg.get("dependencies", {}))
    entries = sorted(seen.values(), key=lambda p: p["name"].lower())
    sections = [
        f"{'=' * 72}\n{key}\n{'=' * 72}\n\n{texts[key]}\n"
        for key in sorted(texts, key=str.lower)
    ]
    return entries, sections


def server_packages() -> list[dict[str, str]]:
    """The server's Python packages, as ``mailsafehouse.core.third_party`` lists them.

    Returns:
        Entries, read from ``backend/.venv``.
    """
    python = ROOT / "backend" / ".venv" / "bin" / "python"
    code = "import json; from mailsafehouse.core.third_party import server_packages as s; print(json.dumps(s()))"
    out = subprocess.run([str(python), "-c", code], check=True, capture_output=True, text=True)
    return list(json.loads(out.stdout))


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def docs_table(packages: list[dict[str, str]], versions: bool = True) -> str:
    """A Markdown table of packages: name (linked), version, licence.

    Args:
        packages: Entries as the About page has them.
        versions: Whether to show a version column.

    Returns:
        The table.
    """
    head = "| Name | Version | License |\n|---|---|---|" if versions else "| Name | License |\n|---|---|"
    rows = []
    for p in sorted(packages, key=lambda p: p["name"].lower()):
        name = f"[{_cell(p['name'])}]({p['url']})" if p["url"] else _cell(p["name"])
        cells = [name, _cell(p["version"])] if versions else [name]
        rows.append("| " + " | ".join([*cells, _cell(p["license"])]) + " |")
    return head + "\n" + "\n".join(rows) + "\n"


def docs_page(web: list[dict[str, str]], server: list[dict[str, str]]) -> str:
    """The generated part of the docs' licence page.

    Returns:
        Markdown, included by ``docs/about.md``.
    """
    return (
        "<!-- Generated by scripts/third_party.py: do not edit. -->\n\n"
        "### Containers\n\n"
        "The images the deployment runs, as named in `deploy/compose.yaml` and the `Dockerfile`.\n\n"
        + docs_table(CONTAINERS)
        + "\n### Server (Python packages)\n\n"
        "Everything the API and worker need to run. The server does not pin exact versions, "
        "so the versions in your installation may be newer; its About page shows them. "
        "Each package's license file is installed with it in the image.\n\n"
        + docs_table(server, versions=False)
        + "\n### Web app (JavaScript packages)\n\n"
        "The packages bundled into the web app, at the versions the build pins. "
        "Their full license texts are served by every installation at "
        "`/third-party-licenses.txt`.\n\n"
        + docs_table(web)
    )


def main() -> int:
    """Write the list and the licence texts.

    Returns:
        Exit status.
    """
    web, sections = web_packages()
    listing = {"packages": CONTAINERS + web}
    target = FRONTEND / "src" / "generated" / "third-party.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(listing, indent=2, ensure_ascii=False) + "\n")
    header = (
        "Mail Safehouse web app: licences of the open-source packages bundled into it.\n"
        "Generated by scripts/third_party.py.\n\n"
    )
    (FRONTEND / "public" / "third-party-licenses.txt").write_text(header + "\n".join(sections))
    for name in ("LICENSE", "NOTICE"):
        (FRONTEND / "public" / f"{name}.txt").write_text((ROOT / name).read_text())
    server = server_packages()
    page = ROOT / "docs" / "_generated" / "third-party.md"
    page.parent.mkdir(exist_ok=True)
    page.write_text(docs_page(web, server))
    print(f"{len(listing['packages'])} packages, {len(sections)} bundled licence texts, {len(server)} server packages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
