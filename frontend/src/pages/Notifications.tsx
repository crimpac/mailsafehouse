import { type FormEvent, useEffect, useState } from "react";
import { Field, FormError } from "../components/Field";
import { Switch } from "../components/Switch";
import { useToast } from "../components/Toasts";
import { api, ApiError, type NotificationConfig, type NotificationSettingsView } from "../lib/api";
import { Link } from "../lib/router";
import { PageHeader } from "./Shell";
import { t, tx } from "../i18n";

type Form = NotificationConfig & { recipientsText: string; smtp_password: string | null };

function toForm(v: NotificationSettingsView): Form {
  const { has_smtp_password: _h, suggested_sender, notifications_app: _a, exchange_script: _s, ...cfg } = v;
  return {
    ...cfg,
    graph_sender: cfg.graph_sender || suggested_sender,
    recipientsText: cfg.recipients.join("\n"),
    smtp_password: null,
  };
}

function TestButton({ method, disabled }: { method: "graph" | "smtp"; disabled: boolean }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className="button secondary small"
      disabled={disabled || busy}
      onClick={async () => {
        setBusy(true);
        try {
          await api.post("/settings/notifications/test", { method });
          toast(t("notify.test.sent", "Test email sent. Check the recipients’ inboxes."));
        } catch (err) {
          toast(err instanceof ApiError ? err.message : t("notify.test.failed", "The test email could not be sent."), "error");
        } finally {
          setBusy(false);
        }
      }}
    >
      {busy ? t("notify.test.sending", "Sending…") : t("notify.test", "Send test email")}
    </button>
  );
}

export function NotificationsPage() {
  const toast = useToast();
  const [view, setView] = useState<NotificationSettingsView | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    api.get<NotificationSettingsView>("/settings/notifications").then((v) => {
      setView(v);
      setForm(toForm(v));
    });
  }, []);

  if (!view || !form) return <PageHeader title={t("nav.notifications", "Notifications")} />;

  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm({ ...form, [key]: value });
    setDirty(true);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const { recipientsText, ...rest } = form;
    try {
      const saved = await api.put<NotificationSettingsView>("/settings/notifications", {
        ...rest,
        recipients: recipientsText.split(/[\s,;]+/).filter(Boolean),
      });
      setView(saved);
      setForm(toForm(saved));
      setDirty(false);
      toast(t("notify.saved", "Notification settings saved."));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.saveFailed", "Could not save."));
    } finally {
      setBusy(false);
    }
  };

  const uses = (m: "graph" | "smtp") => form.method === m || form.fallback === m;
  const testHint = dirty ? t("notify.test.saveFirst", "Save first, then test.") : undefined;

  return (
    <>
      <PageHeader title={t("nav.notifications", "Notifications")}>
        {tx(
          "notify.intro",
          "Email about failed backups, warnings and security-relevant changes. Every alert is also listed under <link>Alerts</link>, whether or not it was emailed.",
          { link: (c) => <Link to="/alerts">{c}</Link> },
        )}
      </PageHeader>

      <form className="stack-sm" onSubmit={submit}>
        <section className="card stack-sm" aria-labelledby="who">
          <h2 id="who">{t("notify.who", "Who gets email")}</h2>
          <Switch
            label={t("notify.enabled", "Send email notifications")} checked={form.enabled} onChange={(e) => set("enabled", e.target.checked)} />
          <div className="field">
            <label htmlFor="recipients">{t("notify.recipients", "Recipients")}</label>
            <span id="recipients-hint" className="hint">
              {t(
                "notify.recipients.hint",
                "One address per line: the backup admins. Use an address outside Microsoft 365 too, if you can, so alerts still arrive when Microsoft 365 is down.",
              )}
            </span>
            <textarea
              id="recipients"
              rows={3}
              aria-describedby="recipients-hint"
              spellCheck={false}
              value={form.recipientsText}
              onChange={(e) => set("recipientsText", e.target.value)}
            />
          </div>
          <div className="grid-2">
            <div className="field">
              <label htmlFor="sev">{t("notify.severity", "Email alerts of at least")}</label>
              <select id="sev" value={form.min_severity} onChange={(e) => set("min_severity", e.target.value as Form["min_severity"])}>
                <option value="error">{t("notify.severity.error", "Errors only (failed backups)")}</option>
                <option value="warning">{t("notify.severity.warning", "Warnings and errors (recommended)")}</option>
                <option value="info">{t("notify.severity.info", "Everything, including successful backups")}</option>
              </select>
            </div>
            <Field
              label={t("notify.throttle", "Hours before repeating the same alert")}
              hint={t("notify.throttle.hint", "A job that keeps failing is emailed again after this many hours.")}
              type="number"
              min={0}
              max={168}
              value={form.throttle_hours}
              onChange={(e) => set("throttle_hours", Number(e.target.value))}
            />
          </div>
        </section>

        <section className="card stack-sm" aria-labelledby="how">
          <h2 id="how">{t("notify.how", "How email is sent")}</h2>
          <fieldset>
            <legend className="label">{t("notify.method", "Send with")}</legend>
            <span className="radio">
              <input type="radio" id="m-graph" name="method" checked={form.method === "graph"} onChange={() => set("method", "graph")} />
              <label htmlFor="m-graph">
                {t("notify.method.graph", "Microsoft 365 (Graph), from a shared mailbox (recommended)")}
              </label>
            </span>
            <span className="radio">
              <input type="radio" id="m-smtp" name="method" checked={form.method === "smtp"} onChange={() => set("method", "smtp")} />
              <label htmlFor="m-smtp">{t("notify.method.smtp", "An SMTP relay or mail service")}</label>
            </span>
          </fieldset>
          <div className="field">
            <label htmlFor="fallback">{t("notify.fallback", "If that fails, try")}</label>
            <select id="fallback" value={form.fallback} onChange={(e) => set("fallback", e.target.value as Form["fallback"])}>
              <option value="none">{t("notify.fallback.none", "Nothing")}</option>
              {form.method !== "smtp" && <option value="smtp">SMTP</option>}
              {form.method !== "graph" && <option value="graph">{t("notify.graph", "Microsoft 365 (Graph)")}</option>}
            </select>
          </div>
        </section>

        {uses("graph") && (
          <section className="card stack-sm" aria-labelledby="graph">
            <div className="card-head">
              <h2 id="graph">{t("notify.graph.title", "Microsoft 365 sending")}</h2>
              <TestButton method="graph" disabled={dirty} />
            </div>
            {testHint && <p className="hint">{testHint}</p>}
            <Field
              label={t("notify.graph.sender", "Send as")}
              hint={t(
                "notify.graph.sender.hint",
                "A shared mailbox (needs no licence). The commands below create it if it does not exist.",
              )}
              type="email"
              autoComplete="off"
              spellCheck={false}
              value={form.graph_sender}
              onChange={(e) => set("graph_sender", e.target.value)}
            />
            {!view.notifications_app ? (
              <p className="notice warn">
                {tx(
                  "notify.graph.noApp",
                  "The Notifications app does not exist yet. Open <link>Microsoft 365 tenant</link> and click <em>Update permissions and renew certificates</em>, then come back here.",
                  { link: (c) => <Link to="/setup/tenant">{c}</Link>, em: (c) => <em>{c}</em> },
                )}
              </p>
            ) : (
              <details open={!dirty}>
                <summary>{t("notify.graph.exchange", "One-time Exchange step: allow the app to send as this mailbox only")}</summary>
                <div className="stack-sm details-body">
                  <p>
                    {tx(
                      "notify.graph.exchange.body",
                      "The Notifications app has no permission in Entra. Sending is allowed in Exchange, scoped to the one mailbox, so the app cannot send as anyone else. Microsoft has no Graph API for this yet, so an Exchange administrator runs these commands once (safe to run again). It can take up to two hours before sending works; then use <em>Send test email</em>.",
                      { em: (c) => <em>{c}</em> },
                    )}
                  </p>
                  {dirty && (
                    <p className="hint">{t("notify.graph.exchange.dirty", "Save to update the commands with the mailbox above.")}</p>
                  )}
                  <pre className="json" tabIndex={0} aria-label={t("notify.graph.exchange.commands", "Exchange Online PowerShell commands")}>
                    {view.exchange_script}
                  </pre>
                  <p>
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={async () => {
                        await navigator.clipboard.writeText(view.exchange_script);
                        setCopied(true);
                      }}
                    >
                      {copied ? t("common.copied", "Copied") : t("notify.graph.exchange.copy", "Copy commands")}
                    </button>
                  </p>
                </div>
              </details>
            )}
          </section>
        )}

        {uses("smtp") && (
          <section className="card stack-sm" aria-labelledby="smtp">
            <div className="card-head">
              <h2 id="smtp">SMTP</h2>
              <TestButton method="smtp" disabled={dirty} />
            </div>
            {testHint && <p className="hint">{testHint}</p>}
            <p className="hint">
              {t(
                "notify.smtp.hint",
                "For a relay or mail service (Postfix, SendGrid, Amazon SES, …). Not for Exchange Online SMTP AUTH, which Microsoft is retiring.",
              )}
            </p>
            <div className="grid-2">
              <Field label={t("notify.smtp.server", "Server")} autoComplete="off" spellCheck={false} value={form.smtp_host} onChange={(e) => set("smtp_host", e.target.value)} />
              <Field label={t("notify.smtp.port", "Port")} type="number" min={1} max={65535} value={form.smtp_port} onChange={(e) => set("smtp_port", Number(e.target.value))} />
              <div className="field">
                <label htmlFor="sec">{t("notify.smtp.security", "Security")}</label>
                <select id="sec" value={form.smtp_security} onChange={(e) => set("smtp_security", e.target.value as Form["smtp_security"])}>
                  <option value="starttls">{t("notify.smtp.starttls", "STARTTLS (usually port 587)")}</option>
                  <option value="tls">{t("notify.smtp.tls", "TLS (usually port 465)")}</option>
                  <option value="none">{t("notify.smtp.none", "None: trusted internal relay only")}</option>
                </select>
              </div>
              <Field label={t("notify.smtp.from", "From address")} type="email" autoComplete="off" value={form.smtp_from} onChange={(e) => set("smtp_from", e.target.value)} />
              <Field
                label={t("common.username", "Username")}
                hint={t("notify.smtp.username.hint", "Leave empty if the relay needs no sign-in.")} autoComplete="off" value={form.smtp_username} onChange={(e) => set("smtp_username", e.target.value)} />
              <Field
                label={t("common.password", "Password")}
                hint={
                  view.has_smtp_password
                    ? t("notify.smtp.password.stored", "Stored encrypted. Leave empty to keep it.")
                    : t("notify.smtp.password.hint", "Stored encrypted.")
                }
                type="password"
                autoComplete="new-password"
                value={form.smtp_password ?? ""}
                onChange={(e) => set("smtp_password", e.target.value || null)}
              />
            </div>
          </section>
        )}

        <FormError message={error} />
        <div className="actions">
          <button type="submit" className="button primary" disabled={busy || !dirty}>
            {busy ? t("common.saving", "Saving…") : t("common.save", "Save")}
          </button>
        </div>
      </form>
    </>
  );
}
