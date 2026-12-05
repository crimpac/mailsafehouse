import { type FormEvent, useState } from "react";
import { api, ApiError, type Enrolment, type SessionInfo } from "../lib/api";
import { CodeField, Field, FormError } from "./Field";
import { Qr } from "./Qr";
import { downloadText } from "../lib/download";
import { t, tx } from "../i18n";

interface Props {
  enrolment: Enrolment;
  /** Password, if the person enrolling just typed it; otherwise asked for. */
  password?: string;
  /** Also sign in as this account (first-run setup); the session goes to `onDone`. */
  signIn?: boolean;
  onDone: (session: SessionInfo | null) => void;
}

/**
 * Authenticator enrolment for a break-glass account: QR code, manual key,
 * recovery codes (shown once) and a code to prove the authenticator works.
 */
export function EnrolmentPanel({ enrolment, password, signIn = false, onDone }: Props) {
  const [code, setCode] = useState("");
  const [pw, setPw] = useState("");
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const download = () => {
    const text = [
      t("enrol.file.title", "Recovery codes for {username}", { username: enrolment.username }),
      t("enrol.file.created", "Created {date}", { date: new Date().toISOString() }),
      t("enrol.file.note", "Each code works once, instead of an authenticator code."),
      "",
      ...enrolment.recovery_codes,
      "",
    ].join("\n");
    downloadText(`recovery-codes-${enrolment.username}.txt`, text);
  };

  const copyKey = async () => {
    await navigator.clipboard.writeText(enrolment.totp_secret);
    setCopied(true);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const session = await api.post<SessionInfo | null>("/auth/local/confirm", {
        username: enrolment.username,
        password: password ?? pw,
        code: code.trim(),
        sign_in: signIn,
      });
      onDone(session);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("enrol.confirmFailed", "Could not confirm the code."));
      setBusy(false);
    }
  };

  return (
    <form className="stack" onSubmit={submit}>
      <section className="enrol-grid" aria-labelledby="enrol-app">
        <div>
          <h2 id="enrol-app">{t("enrol.step1", "1. Add to your authenticator app")}</h2>
          <p>
            {tx(
              "enrol.step1.body",
              "Scan this with any authenticator app (Microsoft Authenticator, 1Password, Bitwarden, …). Prefer one that does <strong>not</strong> depend on Microsoft 365 sign-in.",
              { strong: (c) => <strong>{c}</strong> },
            )}
          </p>
          <details>
            <summary>{t("enrol.manualKey", "Can’t scan? Enter the key manually")}</summary>
            <p className="mono-block">
              <code>{enrolment.totp_secret.replace(/(.{4})/g, "$1 ").trim()}</code>
            </p>
            <button type="button" className="button secondary small" onClick={copyKey}>
              {copied ? t("common.copied", "Copied") : t("enrol.copyKey", "Copy key")}
            </button>
          </details>
        </div>
        <Qr text={enrolment.totp_uri} label={t("enrol.qrLabel", "Authenticator QR code for {username}", { username: enrolment.username })} />
      </section>

      <section aria-labelledby="enrol-codes">
        <h2 id="enrol-codes">{t("enrol.step2", "2. Store the recovery codes")}</h2>
        <p>
          {t(
            "enrol.step2.body",
            "Each code signs in once if the authenticator is lost. They are shown only now. Keep them offline, away from Microsoft 365.",
          )}
        </p>
        <ol className="codes">
          {enrolment.recovery_codes.map((c) => (
            <li key={c}>
              <code>{c}</code>
            </li>
          ))}
        </ol>
        <p className="row">
          <button type="button" className="button secondary small" onClick={download}>
            {t("enrol.downloadCodes", "Download as text file")}
          </button>
        </p>
        <span className="checkbox">
          <input
            id="codes-saved"
            type="checkbox"
            required
            checked={saved}
            onChange={(e) => setSaved(e.target.checked)}
          />
          <label htmlFor="codes-saved">{t("enrol.codesSaved", "I have stored the recovery codes somewhere safe")}</label>
        </span>
      </section>

      <section aria-labelledby="enrol-confirm" className="stack-sm">
        <h2 id="enrol-confirm">{t("enrol.step3", "3. Confirm")}</h2>
        {password === undefined && (
          <Field
            label={t("common.password", "Password")}
            type="password"
            autoComplete="current-password"
            required
            value={pw}
            onChange={(e) => setPw(e.target.value)}
          />
        )}
        <CodeField
          label={t("enrol.code", "Code from the authenticator")}
          required
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
        <FormError message={error} />
        <div className="actions">
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? t("enrol.checking", "Checking…") : t("enrol.activate", "Activate account")}
          </button>
        </div>
      </section>
    </form>
  );
}
