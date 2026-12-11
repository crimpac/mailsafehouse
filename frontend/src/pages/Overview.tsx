import { useEffect, useState } from "react";
import { api, type ModuleInfo, type SystemInfo, type User } from "../lib/api";
import { hasRole, useApp } from "../lib/app";
import { Link } from "../lib/router";
import { PageHeader } from "./Shell";
import { list, t } from "../i18n";

interface Check {
  done: boolean;
  label: string;
  to?: string;
  detail: string;
}

export function OverviewPage() {
  const { session } = useApp();
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [entra, setEntra] = useState<boolean | null>(null);
  const [localAdmins, setLocalAdmins] = useState<number | null>(null);
  const [repoCount, setRepoCount] = useState<number | null>(null);
  const [moduleCount, setModuleCount] = useState<number | null>(null);
  const [jobCount, setJobCount] = useState<number | null>(null);
  const [emailOn, setEmailOn] = useState(false);
  const admin = hasRole(session);

  useEffect(() => {
    api.get<SystemInfo>("/system").then(setInfo, () => undefined);
    api.get<{ entra_enabled: boolean }>("/auth/options").then((o) => setEntra(o.entra_enabled));
    if (admin) api.get<unknown[]>("/repositories").then((r) => setRepoCount(r.length));
    if (admin) api.get<ModuleInfo[]>("/modules").then((m) => setModuleCount(m.filter((x) => x.enabled).length));
    if (admin) api.get<unknown[]>("/jobs").then((j) => setJobCount(j.length));
    if (admin)
      api
        .get<{ enabled: boolean; recipients: string[] }>("/settings/notifications")
        .then((n) => setEmailOn(n.enabled && n.recipients.length > 0));
    if (admin)
      api
        .get<User[]>("/users")
        .then((us) =>
          setLocalAdmins(us.filter((u) => u.source === "local" && u.totp_confirmed && !u.disabled).length),
        );
  }, [admin]);

  const checks: Check[] = [
    {
      done: !!info?.tenant_connected,
      label: t("overview.check.tenant", "Connect your Microsoft 365 tenant"),
      to: "/setup/wizard",
      detail: t("overview.check.tenant.detail", "One admin sign-in; the app registrations are created for you."),
    },
    {
      done: (repoCount ?? 0) > 0,
      label: t("overview.check.storage", "Set up backup storage"),
      to: "/settings/storage",
      detail: t("overview.check.storage.detail", "An encrypted repository, and its recovery kit kept offline."),
    },
    {
      done: !!entra,
      label: t("overview.check.signIn", "Turn on Microsoft sign-in"),
      to: "/settings/sign-in",
      detail: t("overview.check.signIn.detail", "Day-to-day sign-in with Entra ID and app roles."),
    },
    {
      done: (localAdmins ?? 0) >= 2,
      label: t("overview.check.breakGlass", "Create a second break-glass admin"),
      to: "/users",
      detail: t("overview.check.breakGlass.detail", "Two emergency accounts, held by different people."),
    },
    {
      done: (moduleCount ?? 0) > 0,
      label: t("overview.check.modules", "Choose what to back up"),
      to: "/modules",
      detail: t("overview.check.modules.detail", "Enable the modules you need."),
    },
    {
      done: emailOn,
      label: t("overview.check.email", "Turn on email alerts"),
      to: "/settings/notifications",
      detail: t("overview.check.email.detail", "Hear about failed backups and security-relevant changes."),
    },
    {
      done: (jobCount ?? 0) > 0,
      label: t("overview.check.job", "Create a backup job"),
      to: "/jobs",
      detail: t("overview.check.job.detail", "When to back up, and into which repository."),
    },
  ];

  return (
    <>
      <PageHeader title={t("nav.overview", "Overview")} />
      {admin && (
        <section className="card" aria-labelledby="getting-started">
          <h2 id="getting-started">{t("overview.gettingStarted", "Getting started")}</h2>
          <ul className="checklist">
            {checks.map((c) => (
              <li key={c.label} className={c.done ? "done" : undefined}>
                <span aria-hidden="true" className="check-icon">
                  {c.done ? "✓" : ""}
                </span>
                <div>
                  {c.to && !c.done ? <Link to={c.to}>{c.label}</Link> : <span>{c.label}</span>}
                  {c.done && <span className="visually-hidden"> {t("overview.done", "(done)")}</span>}
                  <p className="hint">{c.detail}</p>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="card" aria-labelledby="system">
        <h2 id="system">{t("overview.system", "System")}</h2>
        {info ? (
          <dl className="facts">
            <dt>{t("overview.version", "Version")}</dt>
            <dd>{info.version}</dd>
            <dt>{t("overview.tenant", "Tenant")}</dt>
            <dd>{info.tenant_connected ? t("overview.connected", "Connected") : t("overview.notConnected", "Not connected")}</dd>
            <dt>{t("overview.modulesInstalled", "Modules installed")}</dt>
            <dd>{info.module_names.length ? list(info.module_names) : t("common.none", "None")}</dd>
          </dl>
        ) : (
          <p className="muted">{t("common.loading", "Loading…")}</p>
        )}
      </section>
    </>
  );
}
