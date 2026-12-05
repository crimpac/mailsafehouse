import { type FormEvent, useEffect, useState } from "react";
import { Field, FormError } from "../components/Field";
import { Switch } from "../components/Switch";
import { useToast } from "../components/Toasts";
import { api, ApiError, type EntraConfig, type LocalAuthSettings } from "../lib/api";
import { PageHeader } from "./Shell";
import { list, t, tx } from "../i18n";

function EntraForm() {
  const toast = useToast();
  const [cfg, setCfg] = useState<EntraConfig | null>(null);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    api.get<EntraConfig>("/auth/entra/config").then(setCfg);
  }, []);
  if (!cfg) return <p className="muted">{t("common.loading", "Loading…")}</p>;
  const set = <K extends keyof EntraConfig>(k: K, v: EntraConfig[K]) => setCfg({ ...cfg, [k]: v });

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await api.put<EntraConfig>("/auth/entra/config", {
        enabled: cfg.enabled,
        tenant_id: cfg.tenant_id.trim(),
        client_id: cfg.client_id.trim(),
        credential: cfg.credential,
        client_secret: secret || null,
      });
      setCfg(saved);
      setSecret("");
      toast(t("signIn.entra.saved", "Microsoft sign-in settings saved."));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.saveFailed", "Could not save."));
    } finally {
      setBusy(false);
    }
  };

  const guid = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";

  return (
    <form className="card stack" onSubmit={save} aria-labelledby="entra-heading">
      <div className="card-head">
        <h2 id="entra-heading">{t("signIn.entra.title", "Microsoft sign-in (Entra ID)")}</h2>
        <Switch
          label={t("signIn.entra.allow", "Allow Microsoft sign-in")}
          checked={cfg.enabled}
          onChange={(e) => set("enabled", e.target.checked)}
        />
      </div>
      <p className="hint">
        {tx(
          "signIn.entra.hint",
          "The setup wizard fills this in when it creates the sign-in app. To configure it by hand, register an app in Entra with this redirect URI (platform “Web”), add the app roles {roles}, and assign people to them.",
          {
            roles: list(
              ["S365B.Admin", "S365B.Operator", "S365B.RestoreOperator", "S365B.Auditor"],
            ),
          },
        )}
      </p>
      <div className="field">
        <span className="label" id="redirect-label">
          {t("signIn.entra.redirectUri", "Redirect URI")}
        </span>
        <span className="copy-row">
          <code aria-labelledby="redirect-label">{cfg.redirect_uri}</code>
          <button
            type="button"
            className="button secondary small"
            onClick={async () => {
              await navigator.clipboard.writeText(cfg.redirect_uri);
              setCopied(true);
            }}
          >
            {copied ? t("common.copied", "Copied") : t("common.copy", "Copy")}
          </button>
        </span>
      </div>
      <div className="grid-2">
        <Field
          label={t("signIn.entra.tenantId", "Tenant ID")}
          required={cfg.enabled}
          pattern={guid}
          spellCheck={false}
          autoComplete="off"
          error={t("signIn.entra.tenantId.error", "Enter the tenant ID, a GUID like 00000000-0000-0000-0000-000000000000.")}
          value={cfg.tenant_id}
          onChange={(e) => set("tenant_id", e.target.value)}
        />
        <Field
          label={t("signIn.entra.clientId", "Application (client) ID")}
          required={cfg.enabled}
          pattern={guid}
          spellCheck={false}
          autoComplete="off"
          error={t("signIn.entra.clientId.error", "Enter the application ID, a GUID.")}
          value={cfg.client_id}
          onChange={(e) => set("client_id", e.target.value)}
        />
      </div>
      <fieldset>
        <legend>{t("signIn.entra.credential", "Credential")}</legend>
        <span className="radio">
          <input
            type="radio"
            id="cred-cert"
            name="credential"
            checked={cfg.credential === "certificate"}
            onChange={() => set("credential", "certificate")}
          />
          <label htmlFor="cred-cert">
            {t("signIn.entra.certificate", "Certificate held by this server (created by the setup wizard)")}
          </label>
        </span>
        <span className="radio">
          <input
            type="radio"
            id="cred-secret"
            name="credential"
            checked={cfg.credential === "secret"}
            onChange={() => set("credential", "secret")}
          />
          <label htmlFor="cred-secret">{t("signIn.entra.secret", "Client secret")}</label>
        </span>
      </fieldset>
      {cfg.credential === "secret" && (
        <Field
          label={t("signIn.entra.secret", "Client secret")}
          hint={
            cfg.client_secret_set
              ? t("signIn.entra.secret.stored", "A secret is stored. Enter a new one only to replace it.")
              : t("signIn.entra.secret.hint", "Stored encrypted; never shown again.")
          }
          type="password"
          autoComplete="off"
          required={!cfg.client_secret_set}
          error={t("signIn.entra.secret.error", "Enter the client secret.")}
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      )}
      <FormError message={error} />
      <div className="actions">
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? t("common.saving", "Saving…") : t("common.save", "Save")}
        </button>
      </div>
    </form>
  );
}

function BreakGlassForm() {
  const toast = useToast();
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .get<LocalAuthSettings>("/auth/local/settings")
      .then((s) => setText(s.allowed_networks.join("\n")));
  }, []);
  if (text === null) return null;

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await api.put<LocalAuthSettings>("/auth/local/settings", {
        allowed_networks: text.split(/[\s,]+/).filter(Boolean),
      });
      setText(saved.allowed_networks.join("\n"));
      toast(t("signIn.networks.saved", "Break-glass networks saved."));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.saveFailed", "Could not save."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card stack" onSubmit={save} aria-labelledby="bg-net-heading">
      <h2 id="bg-net-heading">{t("signIn.networks.title", "Break-glass sign-in networks")}</h2>
      <div className="field">
        <label htmlFor="networks">{t("signIn.networks.label", "Allowed networks")}</label>
        <span className="hint" id="networks-hint">
          {tx(
            "signIn.networks.hint",
            "One address or CIDR range per line, for example <code>192.168.1.0/24</code>. Leave empty to allow break-glass sign-in from anywhere.",
            { code: (c) => <code>{c}</code> },
          )}
        </span>
        <textarea
          id="networks"
          aria-describedby="networks-hint"
          rows={4}
          spellCheck={false}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </div>
      <FormError message={error} />
      <div className="actions">
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? t("common.saving", "Saving…") : t("common.save", "Save")}
        </button>
      </div>
    </form>
  );
}

export function SignInSettingsPage() {
  return (
    <>
      <PageHeader title={t("nav.signIn", "Sign-in")}>
        {t("signIn.intro", "Microsoft sign-in for everyday use; break-glass accounts for when Microsoft 365 is down.")}
      </PageHeader>
      <EntraForm />
      <BreakGlassForm />
    </>
  );
}
