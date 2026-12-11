import { useCallback, useEffect, useState } from "react";
import { useToast } from "../components/Toasts";
import { api, ApiError, type ConnectState, permissionDrift, type SetupStep, type TenantSetup } from "../lib/api";
import { Link } from "../lib/router";
import { PageHeader } from "./Shell";
import { list, locale, t, tx } from "../i18n";

const dateFmt = new Intl.DateTimeFormat(locale(), { dateStyle: "medium" });
const timeFmt = new Intl.DateTimeFormat(locale(), { timeStyle: "short" });

const STEP_ICON: Record<SetupStep["status"], string> = {
  pending: "",
  running: "…",
  done: "✓",
  failed: "!",
  skipped: "–",
};
const STEP_TEXT: Record<SetupStep["status"], string> = {
  pending: t("tenant.step.pending", "Not started"),
  running: t("tenant.step.running", "In progress"),
  done: t("tenant.step.done", "Done"),
  failed: t("tenant.step.failed", "Failed"),
  skipped: t("tenant.step.skipped", "Skipped"),
};

export function Steps({ steps }: { steps: SetupStep[] }) {
  return (
    <ol className="progress-steps">
      {steps.map((s) => (
        <li key={s.key} className={`step-${s.status}`}>
          <span className="step-icon" aria-hidden="true">
            {STEP_ICON[s.status]}
          </span>
          <div>
            <span>{s.label}</span>
            <span className="visually-hidden"> ({STEP_TEXT[s.status]})</span>
            {s.detail && <p className="hint">{s.detail}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}

function Plan({ data }: { data: TenantSetup }) {
  return (
    <details>
      <summary>{t("tenant.plan", "What will be created, and with which permissions")}</summary>
      <div className="table-wrap" tabIndex={0} role="region" aria-label={t("tenant.plan.table", "Planned app registrations")}>
        <table>
          <thead>
            <tr>
              <th scope="col">{t("tenant.app", "App registration")}</th>
              <th scope="col">{t("tenant.plan.permissions", "Microsoft Graph permissions")}</th>
            </tr>
          </thead>
          <tbody>
            {data.plan.map((p) => (
              <tr key={p.purpose}>
                <th scope="row">{p.display_name}</th>
                <td>
                  {list([
                    ...p.permissions.map((x) => t("tenant.plan.application", "{permission} (application)", { permission: x })),
                    ...p.delegated_scopes.map((x) => t("tenant.plan.delegated", "{permission} (delegated)", { permission: x })),
                  ]) || t("tenant.plan.none", "None yet: enable modules first, then run this again")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">
        {t(
          "tenant.plan.hint",
          "Permissions are granted for the enabled modules only. Enabling a module later asks you to run this step again.",
        )}
      </p>
    </details>
  );
}

/** The device code to enter at Microsoft's sign-in page, while waiting for it. */
export function DeviceCodePanel({ state }: { state: ConnectState }) {
  const [copied, setCopied] = useState(false);
  return (
    <>
      <ol className="instructions">
        <li>
          {tx("tenant.code.open", "Open <link>{url}</link> (on any device).", {
            url: state.verification_uri.replace(/^https:\/\//, ""),
            link: (c) => (
              <a href={state.verification_uri} target="_blank" rel="noreferrer noopener">
                {c}
              </a>
            ),
          })}
        </li>
        <li>
          {t("tenant.code.enter", "Enter this code:")}
          <span className="copy-row user-code-row">
            <code className="user-code">{state.user_code}</code>
            <button
              type="button"
              className="button secondary small"
              onClick={async () => {
                await navigator.clipboard.writeText(state.user_code);
                setCopied(true);
              }}
            >
              {copied ? t("common.copied", "Copied") : t("tenant.code.copy", "Copy code")}
            </button>
          </span>
        </li>
        <li>{t("tenant.code.accept", "Sign in and accept the requested permissions.")}</li>
      </ol>
      <p role="status" className="waiting">
        <span className="spinner" aria-hidden="true" /> {t("tenant.code.waiting", "Waiting for you to sign in…")}
        {state.expires_at &&
          ` ${t("tenant.code.expires", "The code works until {time}.", { time: timeFmt.format(new Date(state.expires_at)) })}`}
      </p>
    </>
  );
}

export function ConnectTenantPage() {
  const toast = useToast();
  const [data, setData] = useState<TenantSetup | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = data?.state.status;

  useEffect(() => {
    api.get<TenantSetup>("/setup/tenant").then(setData);
  }, []);

  // Poll while waiting for the sign-in or while provisioning runs.
  useEffect(() => {
    if (status !== "waiting" && status !== "provisioning") return;
    const delay = status === "waiting" ? Math.max(3, data?.state.interval ?? 5) * 1000 : 2000;
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.post<TenantSetup>("/setup/tenant/poll");
        setData(next);
        if (next.state.status === "done") toast(next.state.message || t("tenant.connected.toast", "Tenant connected."));
      } catch (err) {
        setError(err instanceof ApiError ? err.message : t("tenant.lostContact", "Lost contact with the server."));
      }
    }, delay);
    return () => window.clearTimeout(timer);
  }, [data, status, toast]);

  const start = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      setData(await api.post<TenantSetup>("/setup/tenant/connect"));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("tenant.startFailed", "Could not start the sign-in."));
    } finally {
      setBusy(false);
    }
  }, []);

  const cancel = async () => setData(await api.post<TenantSetup>("/setup/tenant/cancel"));

  if (!data) return <PageHeader title={t("nav.tenant", "Microsoft 365 tenant")} />;
  const { state, tenant } = data;
  const drift = permissionDrift(data);

  return (
    <>
      <PageHeader title={t("nav.tenant", "Microsoft 365 tenant")}>
        {t(
          "tenant.intro",
          "Connects this server to your tenant with one sign-in by a tenant administrator. The app registrations are created for you; no Entra portal work is needed.",
        )}
      </PageHeader>

      {state.mode === "wizard" && (state.status === "waiting" || state.status === "signed_in") && (
        <div className="notice" role="status">
          {tx("tenant.wizardOpen", "The setup wizard is signed in and waiting for your choices. <link>Continue in the wizard</link>.", {
            link: (c) => <Link to="/setup/wizard">{c}</Link>,
          })}
        </div>
      )}

      {tenant && state.status !== "waiting" && state.status !== "signed_in" && state.status !== "provisioning" && (
        <section className="card" aria-labelledby="tenant-heading">
          <div className="card-head">
            <h2 id="tenant-heading">
              {t("tenant.connectedTo", "Connected to {tenant}", {
                tenant: tenant.display_name || tenant.default_domain,
              })}
            </h2>
            {drift.length ? (
              <span className="badge warn">{t("tenant.drift.badge", "Permissions out of date")}</span>
            ) : (
              <span className="badge ok">{t("tenant.connected", "Connected")}</span>
            )}
          </div>
          {drift.length > 0 && (
            <div className="notice warn" role="status">
              {tx(
                "tenant.drift.body",
                "<strong>The enabled modules need different permissions.</strong> Run <em>Update permissions</em> below and sign in as a Global Administrator to apply:",
                { strong: (c) => <strong>{c}</strong>, em: (c) => <em>{c}</em> },
              )}
              <ul>
                {drift.map((d) => (
                  <li key={d.app}>
                    {t("tenant.drift.item", "{app}: {changes}", {
                      app: d.app,
                      changes: list([
                        ...d.missing.map((p) => t("tenant.drift.add", "add {permission}", { permission: p })),
                        ...d.extra.map((p) => t("tenant.drift.remove", "remove {permission}", { permission: p })),
                      ]),
                    })}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <dl className="facts">
            <dt>{t("tenant.domain", "Domain")}</dt>
            <dd>{tenant.default_domain}</dd>
            <dt>{t("signIn.entra.tenantId", "Tenant ID")}</dt>
            <dd>
              <code>{tenant.tenant_id}</code>
            </dd>
          </dl>
          <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="tenant-heading">
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("tenant.app", "App registration")}</th>
                  <th scope="col">{t("tenant.appId", "Application ID")}</th>
                  <th scope="col">{t("tenant.certExpires", "Certificate expires")}</th>
                  <th scope="col">{t("tenant.permissions", "Graph permissions")}</th>
                </tr>
              </thead>
              <tbody>
                {tenant.apps.map((a) => (
                  <tr key={a.purpose}>
                    <th scope="row">{a.display_name}</th>
                    <td>
                      <code>{a.client_id}</code>
                    </td>
                    <td>{dateFmt.format(new Date(a.cert_not_after))}</td>
                    <td>{list(a.permissions) || t("common.none", "None")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {(state.status === "idle" || state.status === "failed" || state.status === "done") && (
        <section className="card stack-sm" aria-labelledby="connect-heading">
          <h2 id="connect-heading">
            {tenant
              ? t("tenant.update.title", "Update permissions and renew certificates")
              : t("tenant.connect.title", "Connect your tenant")}
          </h2>
          {state.status === "failed" && (
            <div role="alert" className="form-error">
              {state.message}
            </div>
          )}
          {state.status === "failed" && state.steps.some((s) => s.status !== "pending") && (
            <Steps steps={state.steps} />
          )}
          <p>
            {tx(
              "tenant.connect.body",
              "You will get a code to enter at Microsoft’s sign-in page, on this or any other device. Sign in as a <strong>Global Administrator</strong> (or a Privileged Role Administrator who is also an Application Administrator) and accept the permissions shown: {scopes}. They are used once, for this setup, and not kept.",
              { strong: (c) => <strong>{c}</strong>, scopes: list(data.admin_scopes) },
            )}
          </p>
          <Plan data={data} />
          <p className="hint">
            {t(
              "tenant.connect.ca",
              "If your tenant blocks device code sign-in with Conditional Access, exclude the admin from that policy for a few minutes.",
            )}
          </p>
          {error && (
            <div role="alert" className="form-error">
              {error}
            </div>
          )}
          <div className="actions">
            <button type="button" className="button primary" onClick={start} disabled={busy}>
              {busy
                ? t("tenant.starting", "Starting…")
                : tenant
                  ? t("tenant.runAgain", "Run again")
                  : t("tenant.connect", "Connect tenant")}
            </button>
          </div>
        </section>
      )}

      {state.status === "waiting" && state.mode !== "wizard" && (
        <section className="card stack-sm" aria-labelledby="code-heading">
          <h2 id="code-heading">{t("tenant.code.title", "Sign in as a tenant administrator")}</h2>
          <DeviceCodePanel state={state} />
          <div className="actions">
            <button type="button" className="button secondary" onClick={cancel}>
              {t("common.cancel", "Cancel")}
            </button>
          </div>
        </section>
      )}

      {(state.status === "provisioning" || (state.status === "done" && state.steps.length > 0)) && (
        <section className="card stack-sm" aria-labelledby="progress-heading">
          <h2 id="progress-heading">
            {state.status === "done"
              ? t("tenant.progress.done", "Setup complete")
              : t("tenant.progress.title", "Setting up your tenant")}
          </h2>
          {state.admin_upn && (
            <p className="muted">{t("tenant.progress.admin", "Signed in as {user}", { user: state.admin_upn })}</p>
          )}
          <Steps steps={state.steps} />
          <p role="status">
            {state.status === "done"
              ? state.message
              : t("tenant.progress.hint", "This takes about a minute. You can leave this page; it carries on.")}
          </p>
          {state.status === "done" && (
            <p>
              {tx(
                "tenant.progress.next",
                "Microsoft sign-in for this web UI is now on, and you have the Admin role. Assign others in Entra under <em>Enterprise applications → {app} → Users and groups</em>. Settings are under <link>Sign-in</link>.",
                {
                  app: tenant?.apps.find((a) => a.purpose === "signin")?.display_name ?? "Mail Safehouse – Sign-in",
                  em: (c) => <em>{c}</em>,
                  link: (c) => <Link to="/settings/sign-in">{c}</Link>,
                },
              )}
            </p>
          )}
        </section>
      )}
    </>
  );
}
