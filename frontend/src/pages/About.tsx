import { useEffect, useMemo, useState } from "react";
import thirdParty from "../generated/third-party.json";
import { api, type SystemInfo } from "../lib/api";
import { PageHeader } from "./Shell";
import { t, tx } from "../i18n";

/** The project's own name: not the organization's branding. */
const PROJECT = "Mail Safehouse";
const WEBSITE = "https://mailsafehouse.com";
const SOURCE = "https://github.com/crimpac/mailsafehouse";
const COPYRIGHT = "© 2026 Crimson Pacific Networks";
const LICENSE_URL = "https://www.apache.org/licenses/LICENSE-2.0";

export interface Package {
  name: string;
  version: string;
  license: string;
  url: string;
  part: string;
}

const PARTS: Record<string, string> = {
  server: t("about.part.server", "Server"),
  web: t("about.part.web", "Web app"),
  container: t("about.part.container", "Container"),
};
const ORDER = ["container", "server", "web"];

/** Containers first, then the server's packages, then the web app's, each by name. */
export function sortPackages(list: Package[]): Package[] {
  return [...list].sort(
    (a, b) =>
      ORDER.indexOf(a.part) - ORDER.indexOf(b.part) ||
      a.name.localeCompare(b.name, undefined, { sensitivity: "base" }),
  );
}

export function AboutPage() {
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [server, setServer] = useState<Package[]>([]);
  const [license, setLicense] = useState<string | null>(null);

  useEffect(() => {
    api.get<SystemInfo>("/system").then(setInfo, () => undefined);
    api.get<Package[]>("/system/third-party").then(setServer, () => undefined);
  }, []);

  const packages = useMemo(
    () => sortPackages([...(thirdParty.packages as Package[]), ...server]),
    [server],
  );

  const loadLicense = () => {
    if (license !== null) return;
    // An empty text means it could not be read: the page links to it instead.
    fetch("/LICENSE.txt")
      .then((r) => (r.ok ? r.text() : ""))
      .then(setLicense, () => setLicense(""));
  };

  return (
    <>
      <PageHeader title={t("about.title", "About {name}", { name: PROJECT })} />
      <section className="card stack-sm" aria-labelledby="about-project">
        <h2 id="about-project">{PROJECT}</h2>
        <p>
          {t(
            "about.tagline",
            "Self-hosted backup for Microsoft 365: mail, calendars, contacts, tasks, OneDrive and Entra ID, kept on storage you control.",
          )}
        </p>
        <dl className="facts">
          <dt>{t("about.version", "Version")}</dt>
          <dd>{info?.version ?? "…"}</dd>
          <dt>{t("about.website", "Website")}</dt>
          <dd>
            <a href={WEBSITE} target="_blank" rel="noopener noreferrer">
              mailsafehouse.com
            </a>
          </dd>
          <dt>{t("about.source", "Source code")}</dt>
          <dd>
            <a href={SOURCE} target="_blank" rel="noopener noreferrer">
              github.com/crimpac/mailsafehouse
            </a>
          </dd>
          <dt>{t("about.copyright", "Copyright")}</dt>
          <dd>{COPYRIGHT}</dd>
        </dl>
      </section>

      <section className="card stack-sm" aria-labelledby="about-license">
        <h2 id="about-license">{t("about.license", "License")}</h2>
        <p>
          {tx(
            "about.licenseLine",
            "{name} is free and open-source software, licensed under the <link>Apache License, Version 2.0</link>. You may use, change and share it under its terms; it comes with no warranty.",
            {
              name: PROJECT,
              link: (c) => (
                <a href={LICENSE_URL} target="_blank" rel="noopener noreferrer">
                  {c}
                </a>
              ),
            },
          )}
        </p>
        <details onToggle={(e) => e.currentTarget.open && loadLicense()}>
          <summary>{t("about.showLicense", "Show the license text")}</summary>
          {license === null ? (
            <p className="muted">{t("common.loading", "Loading…")}</p>
          ) : license ? (
            <pre className="license-text" tabIndex={0}>
              {license}
            </pre>
          ) : (
            <p>
              <a href={LICENSE_URL} target="_blank" rel="noopener noreferrer">
                {LICENSE_URL}
              </a>
            </p>
          )}
        </details>
      </section>

      <section className="card stack-sm" aria-labelledby="about-oss">
        <h2 id="about-oss">{t("about.thirdParty", "Open-source software")}</h2>
        <p>
          {tx(
            "about.thirdParty.intro",
            "{name} is built on the open-source projects below; thank you to their authors. The license texts of the web app's packages are in <link>third-party-licenses.txt</link>; the server's packages carry theirs in the container image.",
            {
              name: PROJECT,
              link: (c) => (
                <a href="/third-party-licenses.txt" target="_blank" rel="noopener">
                  {c}
                </a>
              ),
            },
          )}
        </p>
        <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="about-oss">
          <table>
            <caption className="visually-hidden">
              {t("about.count", "{n, plural, one {# package} other {# packages}}", {
                n: packages.length,
              })}
            </caption>
            <thead>
              <tr>
                <th scope="col">{t("about.col.name", "Name")}</th>
                <th scope="col">{t("about.col.version", "Version")}</th>
                <th scope="col">{t("about.col.license", "License")}</th>
                <th scope="col">{t("about.col.part", "Used in")}</th>
              </tr>
            </thead>
            <tbody>
              {packages.map((p) => (
                <tr key={`${p.part}:${p.name}@${p.version}`}>
                  <th scope="row">
                    {p.url ? (
                      <a href={p.url} target="_blank" rel="noopener noreferrer">
                        {p.name}
                      </a>
                    ) : (
                      p.name
                    )}
                  </th>
                  <td>{p.version}</td>
                  <td>{p.license}</td>
                  <td>{PARTS[p.part] ?? p.part}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
