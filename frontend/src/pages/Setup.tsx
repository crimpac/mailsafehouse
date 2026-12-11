import { type FormEvent, useEffect, useRef, useState } from "react";
import { EnrolmentPanel } from "../components/Enrolment";
import { Field, FormError } from "../components/Field";
import { Logo } from "../components/Logo";
import { api, ApiError, setCsrfToken, type Enrolment, type SessionInfo } from "../lib/api";
import { useApp } from "../lib/app";
import { Link, navigate } from "../lib/router";
import { pageTitle } from "../lib/theme";
import { t, tx } from "../i18n";
import { LanguageSelect } from "./Shell";

const STEPS = [
  t("setup.step.admin", "Administrator"),
  t("setup.step.authenticator", "Authenticator"),
  t("setup.step.done", "Done"),
];
const HEADINGS = [
  t("setup.heading.admin", "Create the break-glass administrator"),
  t("setup.heading.authenticator", "Set up the authenticator"),
  t("setup.heading.done", "All set"),
];

/**
 * First run: create the first break-glass admin with the setup token from
 * the server log, then enrol an authenticator.
 */
/** The Credential Management API's password credential (Chrome, Edge). */
declare const PasswordCredential:
  | (new (data: { id: string; password: string; name?: string }) => Credential)
  | undefined;

/**
 * Ask the browser's own password manager to save the new account. The form is
 * replaced by the next step without a page load, which password managers do
 * not always notice; where the browser offers this API, it shows its usual
 * "save password" prompt. Elsewhere nothing happens.
 */
function offerToSave(username: string, password: string, displayName: string): void {
  if (typeof PasswordCredential === "undefined" || !navigator.credentials) return;
  const credential = new PasswordCredential({ id: username, password, name: displayName || username });
  navigator.credentials.store(credential).catch(() => undefined);
}

export function SetupPage({ onComplete }: { onComplete: () => void }) {
  const { branding, setSession } = useApp();
  const [session, setNewSession] = useState<SessionInfo | null>(null);
  const [step, setStep] = useState(0);
  const [token, setToken] = useState("");
  const [username, setUsername] = useState("breakglass");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [enrolment, setEnrolment] = useState<Enrolment | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const confirmRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    document.title = pageTitle(t("setup.title", "First-time setup"), branding.product_name);
  }, [branding.product_name]);
  useEffect(() => {
    if (step > 0) heading.current?.focus();
  }, [step]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const enrol = await api.post<Enrolment>("/auth/bootstrap", {
        setup_token: token.trim(),
        username,
        password,
        display_name: displayName,
      });
      offerToSave(username, password, displayName);
      setEnrolment(enrol);
      setStep(1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("setup.failed", "Setup failed."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-page">
      <div className="auth-card wide">
        <header className="auth-head">
          <Logo branding={branding} className="auth-logo" />
          <p className="eyebrow">{t("setup.title", "First-time setup")}</p>
          <h1 ref={heading} tabIndex={-1}>
            {HEADINGS[step]}
          </h1>
        </header>
        <nav aria-label={t("setup.progress", "Progress")}>
          <ol className="steps">
            {STEPS.map((label, i) => (
              <li
                key={label}
                className={i < step ? "done" : i === step ? "current" : undefined}
                aria-current={i === step ? "step" : undefined}
              >
                {label}
                {i < step && <span className="visually-hidden"> {t("setup.completed", "(completed)")}</span>}
              </li>
            ))}
          </ol>
        </nav>

        {step === 0 && (
          <form className="stack-sm" onSubmit={submit}>
            <p>
              {t(
                "setup.intro",
                "This account is for emergencies, when Microsoft 365 sign-in is unavailable. Day-to-day sign-in with Microsoft is set up afterwards.",
              )}
            </p>
            <Field
              label={t("setup.token", "Setup token")}
              hint={tx("setup.token.hint", "Printed in the server log: <code>docker compose logs api | grep setup_token</code>", {
                code: (c) => <code>{c}</code>,
              })}
              name="setup-token"
              autoComplete="off"
              spellCheck={false}
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
            <Field
              label={t("common.displayName", "Display name")}
              name="name"
              autoComplete="name"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
            <Field
              label={t("common.username", "Username")}
              hint={t("setup.username.hint", "3–64 characters: letters, digits, dot, dash, underscore.")}
              name="username"
              autoComplete="username"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              required
              minLength={3}
              maxLength={64}
              pattern="[A-Za-z0-9._\-]+"
              error={t("setup.username.error", "Use 3–64 letters, digits, dots, dashes or underscores.")}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
            <Field
              label={t("common.password", "Password")}
              hint={t("setup.password.hint", "At least 14 characters. A passphrase of several words works well.")}
              type="password"
              name="new-password"
              autoComplete="new-password"
              required
              minLength={14}
              maxLength={256}
              error={t("setup.password.error", "Use at least 14 characters.")}
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                confirmRef.current?.setCustomValidity("");
              }}
            />
            <Field
              ref={confirmRef}
              label={t("setup.confirm", "Confirm password")}
              type="password"
              name="confirm-password"
              autoComplete="new-password"
              required
              error={t("setup.confirm.error", "The passwords do not match.")}
              value={confirm}
              onChange={(e) => {
                setConfirm(e.target.value);
                e.target.setCustomValidity(e.target.value === password ? "" : "mismatch");
              }}
            />
            <FormError message={error} />
            <div className="actions">
              <button type="submit" className="button primary" disabled={busy}>
                {busy ? t("setup.creating", "Creating…") : t("common.continue", "Continue")}
              </button>
            </div>
          </form>
        )}

        {step === 1 && enrolment && (
          <EnrolmentPanel
            enrolment={enrolment}
            password={password}
            signIn
            onDone={(s) => {
              setNewSession(s);
              setStep(2);
            }}
          />
        )}

        {step === 2 && session && (
          <div className="stack-sm">
            <p>
              {tx(
                "setup.done.wizard",
                "The break-glass account <strong>{username}</strong> is active, and you are signed in with it. Next, the setup wizard connects your Microsoft 365 tenant, then sets up alerts, sign-in, backup storage and the first backup.",
                { username: session.username, strong: (c) => <strong>{c}</strong> },
              )}
            </p>
            <p>
              <button
                type="button"
                className="button primary"
                onClick={() => {
                  setCsrfToken(session.csrf_token);
                  navigate("/setup/wizard", { replace: true });
                  setSession(session);
                }}
              >
                {t("setup.done.start", "Start the setup wizard")}
              </button>
            </p>
          </div>
        )}

        {step === 2 && !session && (
          <div className="stack-sm">
            <p>
              {tx(
                "setup.done.body",
                "The break-glass account <strong>{username}</strong> is active. Sign in with it to connect your Microsoft 365 tenant and set up Microsoft sign-in.",
                { username: enrolment?.username, strong: (c) => <strong>{c}</strong> },
              )}
            </p>
            <p>
              <Link to="/login" className="button primary" onClick={onComplete}>
                {t("setup.goSignIn", "Go to sign-in")}
              </Link>
            </p>
          </div>
        )}
        <div className="auth-lang">
          <LanguageSelect />
        </div>
      </div>
    </main>
  );
}
