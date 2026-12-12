import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useToast } from "../components/Toasts";
import {
  type AlertMethod,
  api,
  ApiError,
  type BackupJob,
  type CreatedRepository,
  type ModuleInfo,
  type RepositoryInfo,
  type SystemInfo,
  type Person,
  type Role,
  type TenantSetup,
  type WizardChoices,
  type WizardView,
} from "../lib/api";
import { ROLE_LABELS } from "../lib/app";
import { mmss, reached, toAnnounce } from "../lib/countdown";
import { toCron } from "../lib/schedule";
import { Field, FormError } from "../components/Field";
import { AddRepository, type Defaults, KitDialog } from "./Storage";
import { Link } from "../lib/router";
import { DeviceCodePanel, Steps } from "./ConnectTenant";
import { PageHeader } from "./Shell";
import { list, t, tx } from "../i18n";

type Screen = "connect" | "modules" | "alerts" | "people" | "review" | "storage" | "job" | "finished";
/** The steps on the progress bar; "finished" comes after them all. */
const SCREENS: Screen[] = ["connect", "modules", "alerts", "people", "review", "storage", "job"];
const SCREEN_LABELS: Record<Screen, string> = {
  connect: t("wizard.step.connect", "Connect"),
  modules: t("wizard.step.modules", "What to back up"),
  alerts: t("wizard.step.alerts", "Alerts"),
  people: t("wizard.step.people", "Who signs in"),
  review: t("wizard.step.review", "Review and apply"),
  storage: t("wizard.step.storage", "Storage"),
  job: t("wizard.step.job", "First backup"),
  finished: t("wizard.step.finished", "Done"),
};
const ROLES: Role[] = ["admin", "operator", "restore_operator", "auditor"];
/** Apply refuses with less than this left (as the server does). */
const APPLY_MIN_LEFT_MS = 3 * 60_000;

/** Time left in the sign-in session, by the server's clock. */
function useTimeLeft(expiresAt: string | null, offsetMs: number): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!expiresAt) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [expiresAt]);
  return expiresAt ? Math.max(0, new Date(expiresAt).getTime() - (now + offsetMs)) : null;
}

/** "Finish these steps within 29:41", announced to screen readers only at thresholds. */
function SessionTimer({ left, onEnd }: { left: number; onEnd: () => void }) {
  const [announcement, setAnnouncement] = useState("");
  // Thresholds already passed when the page opened are not announced.
  const announced = useRef(new Set(reached(left)));
  const ended = useRef(false);
  useEffect(() => {
    const m = toAnnounce(left, announced.current);
    if (m !== null) {
      for (const r of reached(left)) announced.current.add(r);
      setAnnouncement(
        t("wizard.timer.announce", "{n, plural, one {# minute} other {# minutes}} left to finish setup.", { n: m }),
      );
    }
    if (left === 0 && !ended.current) {
      ended.current = true;
      onEnd();
    }
  }, [left, onEnd]);
  const low = left < 5 * 60_000;
  return (
    <div className={`session-timer${low ? " low" : ""}`}>
      <span>
        {tx("wizard.timer", "Finish these steps within <strong>{time}</strong>", {
          time: mmss(left),
          strong: (c) => <strong className="tabular">{c}</strong>,
        })}
      </span>
      <span className="hint">
        {t("wizard.timer.hint", "The Microsoft sign-in is kept for 30 minutes at most. Your choices are saved as you go.")}
      </span>
      <span className="visually-hidden" aria-live="polite">
        {announcement}
      </span>
    </div>
  );
}

export function SetupWizardPage() {
  const toast = useToast();
  const [view, setView] = useState<WizardView | null>(null);
  const [offset, setOffset] = useState(0);
  const [draft, setDraft] = useState<WizardChoices | null>(null);
  const [screen, setScreen] = useState<Screen>("connect");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const discovered = useRef<string | null>(null);

  const accept = useCallback((v: WizardView) => {
    setView(v);
    setOffset(new Date(v.server_time).getTime() - Date.now());
    setDraft((d) => (d && d.discovery ? d : v.choices));
  }, []);
  const load = useCallback(async () => accept(await api.get<WizardView>("/setup/wizard")), [accept]);
  useEffect(() => {
    void load();
  }, [load]);

  const state = view?.state;
  const status = state?.status;
  const signedIn = status === "signed_in";
  const applied =
    !!state &&
    (status === "provisioning" ||
      ((status === "done" || status === "failed") && state.steps.some((s) => s.status !== "pending")));
  // After Apply: storage, then the first job. They need no Microsoft sign-in.
  const connected = status === "done";
  const [after, setAfter] = useState<Screen | null>(null);
  const sawApply = useRef(false);
  if (status === "provisioning") sawApply.current = true;
  const [progress, setProgress] = useState<{ repos: number; jobs: number } | null>(null);
  useEffect(() => {
    if (!connected) return;
    Promise.all([api.get<RepositoryInfo[]>("/repositories"), api.get<BackupJob[]>("/jobs")]).then(
      ([repos, jobs]) => setProgress({ repos: repos.length, jobs: jobs.length }),
      () => setProgress({ repos: 0, jobs: 0 }),
    );
  }, [connected]);
  const resume: Screen =
    sawApply.current || !progress ? "review" : !progress.repos ? "storage" : !progress.jobs ? "job" : "finished";
  const current: Screen = signedIn ? screen : connected ? (after ?? resume) : applied ? "review" : "connect";
  const left = useTimeLeft(signedIn ? (state?.session_expires_at ?? null) : null, offset);

  /** A request failed: a 409 means the session ended, so show where things stand. */
  const failed = useCallback(
    async (err: unknown, fallback: string) => {
      setError(err instanceof ApiError ? err.message : fallback);
      if (err instanceof ApiError && err.status === 409) await load();
    },
    [load],
  );

  // Poll the sign-in while waiting, and the progress while applying.
  useEffect(() => {
    if (status !== "waiting" && status !== "provisioning") return;
    const delay = status === "waiting" ? Math.max(3, state?.interval ?? 5) * 1000 : 2000;
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.post<TenantSetup>("/setup/tenant/poll");
        if (next.state.status !== status) await load();
        else setView((v) => (v ? { ...v, state: next.state } : v));
      } catch (err) {
        setError(err instanceof ApiError ? err.message : t("tenant.lostContact", "Lost contact with the server."));
      }
    }, delay);
    return () => window.clearTimeout(timer);
  }, [status, state, load]);

  // Read the tenant once per sign-in.
  const [discoverFailed, setDiscoverFailed] = useState(false);
  const discover = useCallback(async () => {
    setDiscoverFailed(false);
    setError(null);
    try {
      await api.post("/setup/wizard/discover");
      const v = await api.get<WizardView>("/setup/wizard");
      setView(v);
      setDraft((d) => ({ ...v.choices, ...(d?.discovery ? { ...d, discovery: v.choices.discovery } : {}) }));
    } catch (err) {
      setDiscoverFailed(true);
      await failed(err, t("wizard.discoverFailed", "Could not read the tenant."));
    }
  }, [failed]);
  const session = signedIn ? state?.session_expires_at : null;
  useEffect(() => {
    if (!session || discovered.current === session) return;
    discovered.current = session;
    void discover();
  }, [session, discover]);

  useEffect(() => {
    heading.current?.focus();
  }, [current]);

  const go = async (next: Screen) => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      accept(
        await api.put<WizardView>("/setup/wizard/choices", {
          modules: draft.modules,
          alert_method: draft.alert_method,
          recipients: draft.recipients.map((r) => r.trim()).filter(Boolean),
          people: draft.people,
        }),
      );
      setScreen(next);
    } catch (err) {
      await failed(err, t("wizard.saveFailed", "Could not save your choices."));
    } finally {
      setBusy(false);
    }
  };

  const signIn = async () => {
    setBusy(true);
    setError(null);
    try {
      accept(await api.post<WizardView>("/setup/wizard/sign-in"));
      setScreen("connect");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("tenant.startFailed", "Could not start the sign-in."));
    } finally {
      setBusy(false);
    }
  };

  const cancel = async () => {
    await api.post<TenantSetup>("/setup/tenant/cancel");
    await load();
  };

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      accept(await api.post<WizardView>("/setup/wizard/apply"));
    } catch (err) {
      await failed(err, t("wizard.applyFailed", "Could not start setting up the tenant."));
    } finally {
      setBusy(false);
    }
  };

  const onTimerEnd = useCallback(() => {
    toast(t("wizard.timer.ended", "The sign-in session ended. Sign in again to continue."), "error");
    void load();
  }, [load, toast]);

  if (!view || !draft || !state) return <PageHeader title={t("wizard.title", "Set up Mail Safehouse")} />;
  const org = draft.discovery?.organization || draft.discovery?.domains[0] || "";
  const index = current === "finished" ? SCREENS.length : SCREENS.indexOf(current);
  const back = index > 0 && signedIn ? (SCREENS[index - 1] ?? null) : null;

  return (
    <>
      <PageHeader title={t("wizard.title", "Set up Mail Safehouse")}>
        {t(
          "wizard.intro2",
          "Sign in to Microsoft 365 once, choose what to back up, who gets alerts and who signs in, and apply. Then set up the backup storage and the first backup job. Nothing changes in your tenant until you apply.",
        )}
      </PageHeader>

      <nav aria-label={t("setup.progress", "Progress")} className="wizard-progress">
        <ol className="steps">
          {SCREENS.map((s, i) => (
            <li
              key={s}
              className={i < index ? "done" : i === index ? "current" : undefined}
              aria-current={i === index ? "step" : undefined}
            >
              {SCREEN_LABELS[s]}
              {i < index && <span className="visually-hidden"> {t("setup.completed", "(completed)")}</span>}
            </li>
          ))}
        </ol>
      </nav>

      {signedIn && left !== null && <SessionTimer left={left} onEnd={onTimerEnd} />}

      <section className="card stack-sm wizard-card" aria-labelledby="wizard-heading">
        <h2 id="wizard-heading" ref={heading} tabIndex={-1}>
          {current === "connect" && !signedIn
            ? t("wizard.connect.title", "Connect your Microsoft 365 tenant")
            : current === "connect"
              ? t("wizard.found.title", "What we found in {org}", { org })
              : current === "review" && (applied || connected)
                ? status === "done"
                  ? t("tenant.progress.done", "Setup complete")
                  : status === "failed"
                    ? t("wizard.apply.failedTitle", "Setup did not finish")
                    : t("tenant.progress.title", "Setting up your tenant")
                : current === "storage"
                  ? t("overview.check.storage", "Set up backup storage")
                  : current === "job"
                    ? t("wizard.job.title", "Create the first backup job")
                    : current === "finished"
                      ? t("wizard.finished.title", "Mail Safehouse is set up")
                      : SCREEN_LABELS[current]}
        </h2>

        {current === "connect" && !signedIn && (
          <ConnectScreen view={view} busy={busy} onSignIn={signIn} onCancel={cancel} />
        )}
        {current === "connect" && signedIn && (
          <FoundScreen choices={draft} failed={discoverFailed} onRetry={() => void discover()} />
        )}
        {current === "modules" && <ModulesScreen draft={draft} setDraft={setDraft} />}
        {current === "alerts" && <AlertsScreen draft={draft} setDraft={setDraft} />}
        {current === "people" && <PeopleScreen draft={draft} setDraft={setDraft} onError={failed} />}
        {current === "review" && !applied && <ReviewScreen view={view} draft={draft} />}
        {current === "review" && (applied || connected) && (
          <ApplyScreen
            view={view}
            onSignIn={signIn}
            busy={busy}
            onNext={() => setAfter(progress?.repos ? "job" : "storage")}
          />
        )}
        {current === "storage" && <StorageScreen onDone={() => setAfter("job")} />}
        {current === "job" && <JobScreen onBack={() => setAfter("storage")} onDone={() => setAfter("finished")} />}
        {current === "finished" && <FinishedScreen />}

        {error && (
          <div role="alert" className="form-error">
            {error}
          </div>
        )}

        {signedIn && (
          <div className="actions">
            <button type="button" className="button secondary wizard-cancel" disabled={busy} onClick={() => void cancel()}>
              {t("wizard.cancel", "Cancel and sign out")}
            </button>
            {back && (
              <button type="button" className="button secondary" disabled={busy} onClick={() => void go(back)}>
                {t("common.back", "Back")}
              </button>
            )}
            {current !== "review" ? (
              <button
                type="button"
                className="button primary"
                disabled={busy || !draft.discovery || (current === "modules" && !draft.modules?.length)}
                onClick={() => void go(SCREENS[index + 1] ?? current)}
              >
                {t("common.next", "Next")}
              </button>
            ) : (
              <button
                type="button"
                className="button primary"
                disabled={busy || (left ?? 0) < APPLY_MIN_LEFT_MS}
                onClick={() => void apply()}
              >
                {busy ? t("wizard.applying", "Starting…") : t("wizard.apply", "Apply")}
              </button>
            )}
          </div>
        )}
      </section>
    </>
  );
}

function ConnectScreen({
  view,
  busy,
  onSignIn,
  onCancel,
}: {
  view: WizardView;
  busy: boolean;
  onSignIn: () => void;
  onCancel: () => void;
}) {
  const { state, choices } = view;
  if (state.status === "waiting") {
    return (
      <>
        <DeviceCodePanel state={state} />
        <div className="actions">
          <button type="button" className="button secondary" onClick={onCancel}>
            {t("common.cancel", "Cancel")}
          </button>
        </div>
      </>
    );
  }
  return (
    <>
      {state.message && (
        <div className={state.status === "failed" ? "form-error" : "notice warn"} role={state.status === "failed" ? "alert" : "status"}>
          {state.message}
        </div>
      )}
      <p>
        {tx(
          "wizard.connect.body",
          "You get a code to enter at Microsoft’s sign-in page, on this or any other device. Sign in as a <strong>Global Administrator</strong> and accept these permissions: {scopes}.",
          { strong: (c) => <strong>{c}</strong>, scopes: list(view.admin_scopes) },
        )}
      </p>
      <p>
        {t(
          "wizard.connect.session",
          "The wizard first only reads your tenant. Nothing is created until you click Apply at the end. The sign-in is kept for 30 minutes at most, in this server’s memory only, and dropped after Apply.",
        )}
      </p>
      {choices.discovery && (
        <p className="hint">
          {t("wizard.connect.kept", "Your earlier choices for {org} are kept.", {
            org: choices.discovery.organization || choices.discovery.domains[0] || "",
          })}
        </p>
      )}
      <p className="hint">
        {t(
          "tenant.connect.ca",
          "If your tenant blocks device code sign-in with Conditional Access, exclude the admin from that policy for a few minutes.",
        )}
      </p>
      <div className="actions">
        <button type="button" className="button primary" onClick={onSignIn} disabled={busy}>
          {busy ? t("tenant.starting", "Starting…") : t("wizard.signIn", "Sign in to Microsoft 365")}
        </button>
      </div>
    </>
  );
}

function FoundScreen({ choices, failed, onRetry }: { choices: WizardChoices; failed: boolean; onRetry: () => void }) {
  const found = choices.discovery;
  if (!found && failed) {
    return (
      <div className="actions">
        <button type="button" className="button secondary" onClick={onRetry}>
          {t("wizard.found.retry", "Try again")}
        </button>
      </div>
    );
  }
  if (!found) {
    return (
      <p role="status" className="waiting">
        <span className="spinner" aria-hidden="true" /> {t("wizard.found.reading", "Reading your tenant…")}
      </p>
    );
  }
  const workloads = (l: { exchange: boolean; files: boolean }) =>
    list([
      ...(l.exchange ? [t("wizard.found.exchange", "Exchange Online")] : []),
      ...(l.files ? [t("wizard.found.files", "SharePoint and OneDrive")] : []),
    ]) || t("common.none", "None");
  return (
    <>
      <dl className="facts">
        <dt>{t("wizard.found.org", "Organization")}</dt>
        <dd>{found.organization}</dd>
        <dt>{t("wizard.found.domains", "Domains")}</dt>
        <dd>{list(found.domains)}</dd>
        <dt>{t("wizard.found.admin", "Signed in as")}</dt>
        <dd>{found.admin_name ? `${found.admin_name} (${found.admin_upn})` : found.admin_upn}</dd>
      </dl>
      {found.licences.length > 0 ? (
        <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="licences-caption">
          <table>
            <caption id="licences-caption">{t("wizard.found.licences", "Licenses in use")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("wizard.found.sku", "License")}</th>
                <th scope="col">{t("wizard.found.seats", "Seats in use")}</th>
                <th scope="col">{t("wizard.found.includes", "Includes")}</th>
              </tr>
            </thead>
            <tbody>
              {found.licences.map((l) => (
                <tr key={l.sku}>
                  <th scope="row">
                    <code>{l.sku}</code>
                  </th>
                  <td>{l.in_use}</td>
                  <td>{workloads(l)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="muted">{t("wizard.found.noLicences", "No licenses in use were found.")}</p>
      )}
      {found.existing_apps.length > 0 && (
        <p className="notice">
          {t(
            "wizard.found.existing",
            "Mail Safehouse app registrations from an earlier install were found. They are reused, with new certificates.",
          )}
        </p>
      )}
    </>
  );
}

type DraftProps = { draft: WizardChoices; setDraft: (d: WizardChoices) => void };

function ModulesScreen({ draft, setDraft }: DraftProps) {
  const [modules, setModules] = useState<ModuleInfo[] | null>(null);
  useEffect(() => {
    api.get<ModuleInfo[]>("/modules").then(setModules);
  }, []);
  const chosen = new Set(draft.modules ?? []);
  const suggested = new Set(draft.discovery?.suggested_modules ?? []);
  if (!modules) return <p className="muted">{t("common.loading", "Loading…")}</p>;
  return (
    <fieldset>
      <legend>{t("wizard.modules.legend", "Choose what to back up. Suggestions come from your licenses.")}</legend>
      {modules.map((m) => {
        const perms = [...new Set([...m.backup_permissions, ...m.restore_permissions])].sort();
        return (
          <div key={m.id} className="wizard-option">
            <label className="checkbox">
              <input
                type="checkbox"
                checked={chosen.has(m.id)}
                onChange={(e) => {
                  const next = new Set(chosen);
                  if (e.target.checked) next.add(m.id);
                  else next.delete(m.id);
                  setDraft({ ...draft, modules: modules.map((x) => x.id).filter((id) => next.has(id)) });
                }}
              />
              <span>
                {m.display_name}
                {suggested.has(m.id) && <span className="badge ok">{t("wizard.modules.suggested", "Suggested")}</span>}
              </span>
            </label>
            <p className="hint">{m.description}</p>
            {perms.length > 0 && (
              <details className="hint">
                <summary>{t("wizard.modules.permissions", "Permissions it needs")}</summary>
                {list(perms)}
              </details>
            )}
          </div>
        );
      })}
      {!draft.modules?.length && (
        <p className="hint">{t("wizard.modules.none", "Choose at least one to continue.")}</p>
      )}
    </fieldset>
  );
}

function AlertsScreen({ draft, setDraft }: DraftProps) {
  const domain = draft.discovery?.domains[0] ?? "";
  const method = draft.alert_method ?? "mailbox";
  const options: { value: AlertMethod; label: string; hint: string }[] = [
    {
      value: "mailbox",
      label: t("wizard.alerts.mailbox", "From a shared mailbox the wizard creates (recommended)"),
      hint: t(
        "wizard.alerts.mailbox.hint",
        "Creates backup-alerts@{domain} and lets Mail Safehouse send only from it. Needs a second, short sign-in for Exchange Online while applying.",
        { domain },
      ),
    },
    {
      value: "smtp",
      label: t("wizard.alerts.smtp", "Through your own mail relay (SMTP)"),
      hint: t("wizard.alerts.smtp.hint", "Enter the relay’s details after setup, under Settings → Notifications."),
    },
    {
      value: "later",
      label: t("wizard.alerts.later", "Set this up later"),
      hint: t("wizard.alerts.later.hint", "No email for now. Failed backups still show here in the web UI."),
    },
  ];
  return (
    <>
      <fieldset>
        <legend>{t("wizard.alerts.legend", "How should alerts be sent?")}</legend>
        {options.map((o) => (
          <div key={o.value} className="wizard-option">
            <label className="radio">
              <input
                type="radio"
                name="alert-method"
                value={o.value}
                checked={method === o.value}
                onChange={() => setDraft({ ...draft, alert_method: o.value })}
              />
              {o.label}
            </label>
            <p className="hint">{o.hint}</p>
          </div>
        ))}
      </fieldset>
      {method !== "later" && (
        <div className="field">
          <label htmlFor="wizard-recipients">{t("wizard.alerts.recipients", "Who gets alerts")}</label>
          <span id="wizard-recipients-hint" className="hint">
            {t("wizard.alerts.recipients.hint", "Email addresses, one per line.")}
          </span>
          <textarea
            id="wizard-recipients"
            aria-describedby="wizard-recipients-hint"
            rows={3}
            autoComplete="off"
            spellCheck={false}
            value={draft.recipients.join("\n")}
            onChange={(e) => setDraft({ ...draft, recipients: e.target.value.split("\n") })}
          />
        </div>
      )}
    </>
  );
}

function PeopleScreen({
  draft,
  setDraft,
  onError,
}: DraftProps & { onError: (err: unknown, fallback: string) => Promise<void> }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Person[]>([]);
  const [searching, setSearching] = useState(false);
  const admin = draft.discovery;
  const taken = useMemo(
    () => new Set([...draft.people.map((p) => p.id), admin?.admin_upn.toLowerCase() ?? ""]),
    [draft.people, admin],
  );

  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) {
      setResults([]);
      return;
    }
    const timer = window.setTimeout(async () => {
      setSearching(true);
      try {
        setResults(await api.get<Person[]>(`/setup/wizard/people?q=${encodeURIComponent(q)}`));
      } catch (err) {
        await onError(err, t("wizard.people.searchFailed", "Could not search the tenant."));
      } finally {
        setSearching(false);
      }
    }, 300);
    return () => window.clearTimeout(timer);
  }, [query, onError]);

  const shown = results.filter((p) => !taken.has(p.id) && !taken.has(p.upn.toLowerCase()));
  return (
    <>
      <p>
        {t(
          "wizard.people.intro",
          "People sign in to this web UI with their Microsoft account. Each gets a role; you can change it later in Entra ID.",
        )}
      </p>
      <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="people-caption">
        <table>
          <caption id="people-caption">{t("wizard.people.caption", "People who can sign in")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("common.name", "Name")}</th>
              <th scope="col">{t("wizard.people.role", "Role")}</th>
              <th scope="col">
                <span className="visually-hidden">{t("common.actions", "Actions")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {admin && (
              <tr>
                <th scope="row">
                  {admin.admin_name || admin.admin_upn}
                  <span className="hint block">{admin.admin_upn}</span>
                </th>
                <td>{ROLE_LABELS.admin}</td>
                <td className="muted">{t("wizard.people.you", "You")}</td>
              </tr>
            )}
            {draft.people.map((p) => (
              <tr key={p.id}>
                <th scope="row">
                  {p.name}
                  <span className="hint block">{p.upn}</span>
                </th>
                <td>
                  <select
                    aria-label={t("wizard.people.roleOf", "Role of {name}", { name: p.name })}
                    value={p.role}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        people: draft.people.map((x) => (x.id === p.id ? { ...x, role: e.target.value as Role } : x)),
                      })
                    }
                  >
                    {ROLES.map((r) => (
                      <option key={r} value={r}>
                        {ROLE_LABELS[r]}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <button
                    type="button"
                    className="button secondary small"
                    onClick={() => setDraft({ ...draft, people: draft.people.filter((x) => x.id !== p.id) })}
                  >
                    {t("wizard.people.remove", "Remove")}
                    <span className="visually-hidden"> {p.name}</span>
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="field">
        <label htmlFor="wizard-search">{t("wizard.people.search", "Add people by name or email address")}</label>
        <input
          id="wizard-search"
          type="search"
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div aria-live="polite">
        {searching ? (
          <p className="muted">{t("wizard.people.searching", "Searching…")}</p>
        ) : query.trim().length >= 2 && shown.length === 0 ? (
          <p className="muted">{t("wizard.people.noMatch", "No one found.")}</p>
        ) : (
          shown.length > 0 && (
            <ul className="plain-list">
              {shown.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className="button secondary small"
                    onClick={() => {
                      setDraft({ ...draft, people: [...draft.people, { ...p, role: "operator" }] });
                      setQuery("");
                    }}
                  >
                    {t("wizard.people.add", "Add")}
                    <span className="visually-hidden"> {p.name}</span>
                  </button>{" "}
                  {p.name} <span className="hint">{p.upn}</span>
                </li>
              ))}
            </ul>
          )
        )}
      </div>
    </>
  );
}

function ReviewScreen({ view, draft }: { view: WizardView; draft: WizardChoices }) {
  const [names, setNames] = useState<Map<string, string>>(new Map());
  useEffect(() => {
    api.get<ModuleInfo[]>("/modules").then((ms) => setNames(new Map(ms.map((m) => [m.id, m.display_name]))));
  }, []);
  const org = draft.discovery?.organization || draft.discovery?.domains[0] || "";
  const method = draft.alert_method ?? "mailbox";
  const how =
    method === "mailbox"
      ? t("wizard.review.viaMailbox", "From backup-alerts@{domain}", { domain: draft.discovery?.domains[0] ?? "" })
      : t("wizard.review.viaSmtp", "Through your mail relay");
  const recipients = draft.recipients.filter((r) => r.trim());
  const alerts =
    method === "later"
      ? t("wizard.review.alertsLater", "Later")
      : recipients.length
        ? t("wizard.review.alertsTo", "{how}, to {recipients}", { how, recipients: list(recipients) })
        : t("wizard.review.alertsNobody", "{how}, to nobody yet", { how });
  return (
    <>
      <dl className="facts">
        <dt>{t("wizard.found.org", "Organization")}</dt>
        <dd>{org}</dd>
        <dt>{SCREEN_LABELS.modules}</dt>
        <dd>{list((draft.modules ?? []).map((m) => names.get(m) ?? m)) || t("common.none", "None")}</dd>
        <dt>{SCREEN_LABELS.alerts}</dt>
        <dd>{alerts}</dd>
        <dt>{SCREEN_LABELS.people}</dt>
        <dd>
          {list([
            t("wizard.review.you", "You ({role})", { role: ROLE_LABELS.admin }),
            ...draft.people.map((p) => t("wizard.review.person", "{name} ({role})", { name: p.name, role: ROLE_LABELS[p.role] })),
          ])}
        </dd>
      </dl>
      <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="plan-caption">
        <table>
          <caption id="plan-caption">{t("wizard.review.creates", "Apply creates or updates these in {org}", { org })}</caption>
          <thead>
            <tr>
              <th scope="col">{t("tenant.app", "App registration")}</th>
              <th scope="col">{t("wizard.review.allowed", "Allowed to")}</th>
            </tr>
          </thead>
          <tbody>
            {view.plan.map((p) => (
              <tr key={p.purpose}>
                <th scope="row">{p.display_name}</th>
                <td>
                  {list([
                    ...p.permissions.map((x) => t("tenant.plan.application", "{permission} (application)", { permission: x })),
                    ...p.delegated_scopes.map((x) => t("tenant.plan.delegated", "{permission} (delegated)", { permission: x })),
                  ]) || t("common.none", "None")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">
        {t(
          "wizard.review.hint",
          "Applying takes about a minute and needs at least 3 minutes left on the timer. Once started, it finishes even if the time runs out.",
        )}
      </p>
    </>
  );
}

function ApplyScreen({
  view,
  onSignIn,
  busy,
  onNext,
}: {
  view: WizardView;
  onSignIn: () => void;
  busy: boolean;
  onNext: () => void;
}) {
  const { state } = view;
  return (
    <>
      {state.admin_upn && (
        <p className="muted">{t("tenant.progress.admin", "Signed in as {user}", { user: state.admin_upn })}</p>
      )}
      <Steps steps={state.steps} />
      {state.status === "provisioning" && (
        <p role="status">{t("tenant.progress.hint", "This takes about a minute. You can leave this page; it carries on.")}</p>
      )}
      {state.status === "failed" && (
        <>
          <div role="alert" className="form-error">
            {state.message}
          </div>
          <p>{t("wizard.apply.again", "Sign in again to retry. Your choices are kept, and anything already created is reused.")}</p>
          <div className="actions">
            <button type="button" className="button primary" onClick={onSignIn} disabled={busy}>
              {t("wizard.signIn", "Sign in to Microsoft 365")}
            </button>
          </div>
        </>
      )}
      {state.status === "done" && (
        <>
          <p role="status">{state.message}</p>
          <p>
            {t(
              "wizard.done.next2",
              "Next: the encrypted repository your backups go into, then the first backup job. The Microsoft sign-in is no longer needed, so there is no time limit.",
            )}
          </p>
          <div className="actions">
            <button type="button" className="button primary" onClick={onNext}>
              {t("common.next", "Next")}
            </button>
          </div>
        </>
      )}
    </>
  );
}

function StorageScreen({ onDone }: { onDone: () => void }) {
  const [repos, setRepos] = useState<RepositoryInfo[] | null>(null);
  const [defaults, setDefaults] = useState<Defaults | null>(null);
  const [created, setCreated] = useState<CreatedRepository | null>(null);
  useEffect(() => {
    api.get<RepositoryInfo[]>("/repositories").then(setRepos, () => setRepos([]));
    api.get<Defaults>("/repositories/defaults").then(setDefaults);
  }, []);
  if (!repos || !defaults) return <p className="muted">{t("common.loading", "Loading…")}</p>;
  if (repos.length > 0 && !created) {
    return (
      <>
        <p>
          {t("wizard.storage.exists", "Backups go to the repository {name}. You can add more under Backup storage.", {
            name: repos[0]?.name ?? "",
          })}
        </p>
        <div className="actions">
          <button type="button" className="button primary" onClick={onDone}>
            {t("common.next", "Next")}
          </button>
        </div>
      </>
    );
  }
  return (
    <>
      <p>
        {t(
          "wizard.storage.intro",
          "Backups are stored encrypted and deduplicated in a repository on this server. Choose its passphrase carefully: you get a recovery kit with it to keep offline.",
        )}
      </p>
      <AddRepository defaults={defaults} first embedded onAdded={setCreated} />
      <KitDialog repo={created} onClose={onDone} />
    </>
  );
}

function JobScreen({ onBack, onDone }: { onBack: () => void; onDone: () => void }) {
  const toast = useToast();
  const [repos, setRepos] = useState<RepositoryInfo[] | null>(null);
  const [modules, setModules] = useState<ModuleInfo[] | null>(null);
  const [tz, setTz] = useState("");
  const [name, setName] = useState(t("jobs.defaultName", "Nightly backup"));
  const [time, setTime] = useState("22:00");
  const [repo, setRepo] = useState(0);
  const [runNow, setRunNow] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.get<RepositoryInfo[]>("/repositories").then((r) => {
      setRepos(r);
      setRepo(r[0]?.id ?? 0);
    });
    api.get<ModuleInfo[]>("/modules").then((m) => setModules(m.filter((x) => x.enabled)));
    api.get<SystemInfo>("/system").then(
      (s) => setTz(s.timezone || "UTC"),
      () => setTz("UTC"),
    );
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!modules?.length) return;
    setBusy(true);
    setError(null);
    try {
      const job = await api.post<BackupJob>("/jobs", {
        name,
        enabled: true,
        schedule: toCron({ kind: "daily", time, hours: 1, cron: "" }),
        repository_id: repo,
        modules: modules.map((m) => m.id),
        selection: {},
      });
      if (runNow) {
        await api.post(`/jobs/${job.id}/run`);
        toast(t("wizard.job.started", "The first backup has started."), "success");
      }
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("wizard.job.failed", "Could not create the backup job."));
    } finally {
      setBusy(false);
    }
  };

  if (!repos || !modules || !tz) return <p className="muted">{t("common.loading", "Loading…")}</p>;
  if (!repos.length) {
    return (
      <div className="actions">
        <button type="button" className="button secondary" onClick={onBack}>
          {t("common.back", "Back")}
        </button>
      </div>
    );
  }
  return (
    <form className="stack-sm" onSubmit={submit}>
      {modules.length ? (
        <p>
          {t(
            "wizard.job.intro2",
            "Backs up everything in {modules}, every day at the time below, in the server’s time zone ({tz}). Change what is included later under Jobs.",
            { modules: list(modules.map((m) => m.display_name)), tz },
          )}
        </p>
      ) : (
        <div className="notice warn" role="status">
          {tx("wizard.job.noModules", "No module is turned on. Turn one on under <link>Modules</link> first.", {
            link: (c) => <Link to="/modules">{c}</Link>,
          })}
        </div>
      )}
      <div className="grid-2">
        <Field
          label={t("common.name", "Name")}
          required
          maxLength={128}
          error={t("common.nameRequired", "Enter a name.")}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <Field
          label={t("wizard.job.time", "Every day at")}
          type="time"
          required
          value={time}
          onChange={(e) => setTime(e.target.value)}
        />
      </div>
      {repos.length > 1 && (
        <div className="field">
          <label htmlFor="wizard-repo">{t("wizard.job.repo", "Repository")}</label>
          <select id="wizard-repo" value={repo} onChange={(e) => setRepo(Number(e.target.value))}>
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        </div>
      )}
      <span className="checkbox">
        <input id="wizard-run-now" type="checkbox" checked={runNow} onChange={(e) => setRunNow(e.target.checked)} />
        <label htmlFor="wizard-run-now">{t("wizard.job.runNow", "Run the first backup now")}</label>
      </span>
      <FormError message={error} />
      <div className="actions">
        <button type="submit" className="button primary" disabled={busy || !modules.length}>
          {busy ? t("common.working", "Working…") : t("wizard.job.create", "Create backup job")}
        </button>
      </div>
    </form>
  );
}

function FinishedScreen() {
  return (
    <>
      <p>
        {t(
          "wizard.finished.body",
          "Your tenant is connected and backups are scheduled. The first full backup can take a while; later ones copy only what changed.",
        )}
      </p>
      <ul className="plain-list stack-sm">
        <li>
          <Link to="/jobs">{t("wizard.finished.jobs", "Follow the backup under Jobs")}</Link>
        </li>
        <li>
          <Link to="/">{t("wizard.finished.overview", "See what is left to do on the Overview, such as a second break-glass admin")}</Link>
        </li>
      </ul>
    </>
  );
}
