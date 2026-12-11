import { type FormEvent, useEffect, useState } from "react";
import { CodeField, Field, FormError } from "../components/Field";
import { Logo } from "../components/Logo";
import { api, ApiError, setCsrfToken, type SessionInfo, type SignInOptions } from "../lib/api";
import { useApp } from "../lib/app";
import { navigate, useSearchParams } from "../lib/router";
import { pageTitle } from "../lib/theme";
import { t } from "../i18n";
import { LanguageSelect } from "./Shell";

/** How the server says a right authenticator code was already used. */
const CODE_USED = "already used";

/** Break-glass sign-in: password plus authenticator or recovery code. */
function LocalSignIn() {
  const { setSession } = useApp();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const s = await api.post<SessionInfo>("/auth/local/login", {
        username,
        password,
        code: code.trim(),
      });
      setCsrfToken(s.csrf_token);
      setSession(s);
      navigate("/", { replace: true });
    } catch (err) {
      setError(
        !(err instanceof ApiError)
          ? t("login.failed", "Sign-in failed.")
          : err.message.includes(CODE_USED)
            ? t("login.codeUsed", "This code was already used. Wait for the next one in your authenticator app.")
            : err.message,
      );
      setBusy(false);
    }
  };

  return (
    <form className="stack-sm" onSubmit={submit} aria-label={t("login.breakGlassForm", "Break-glass sign-in")}>
      <Field
        label={t("common.username", "Username")}
        name="username"
        autoComplete="username"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        required
        value={username}
        onChange={(e) => setUsername(e.target.value)}
      />
      <Field
        label={t("common.password", "Password")}
        type="password"
        name="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      {useRecovery ? (
        <Field
          key="recovery"
          label={t("login.recoveryCode", "Recovery code")}
          hint={t("login.recoveryCode.hint", "Format: xxxxxx-xxxxxx. Each code works once.")}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          required
          pattern="[A-Za-z0-9]{6}-?[A-Za-z0-9]{6}"
          error={t("login.recoveryCode.error", "Enter a recovery code in the format xxxxxx-xxxxxx.")}
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      ) : (
        <CodeField
          key="totp"
          label={t("login.totp", "Authenticator code")}
          required
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      )}
      <button
        type="button"
        className="link-button"
        onClick={() => {
          setUseRecovery(!useRecovery);
          setCode("");
        }}
      >
        {useRecovery ? t("login.useTotp", "Use an authenticator code instead") : t("login.useRecovery", "Use a recovery code instead")}
      </button>
      <FormError message={error} />
      <button type="submit" className="button primary block" disabled={busy}>
        {busy ? t("login.signingIn", "Signing in…") : t("login.signIn", "Sign in")}
      </button>
    </form>
  );
}

export function LoginPage({ options }: { options: SignInOptions }) {
  const { branding } = useApp();
  const params = useSearchParams();
  const entraError = params.get("error");

  useEffect(() => {
    document.title = pageTitle(t("login.signIn", "Sign in"), branding.product_name);
  }, [branding.product_name]);

  return (
    <main className="auth-page">
      <div className="auth-card">
        <header className="auth-head">
          <Logo branding={branding} className="auth-logo" />
          <h1>
            {branding.logo_url
              ? t("login.titleTo", "Sign in to {product}", { product: branding.product_name })
              : t("login.signIn", "Sign in")}
          </h1>
          {branding.tagline && <p className="muted">{branding.tagline}</p>}
        </header>

        {branding.login_message && <p className="notice">{branding.login_message}</p>}
        {entraError && (
          <p className="form-error" role="alert">
            {entraError}
          </p>
        )}

        {options.entra_enabled ? (
          <>
            <a className="button primary block ms-button" href="/api/v1/auth/entra/login">
              <svg aria-hidden="true" viewBox="0 0 21 21" width="18" height="18">
                <path fill="#f25022" d="M0 0h10v10H0z" />
                <path fill="#7fba00" d="M11 0h10v10H11z" />
                <path fill="#00a4ef" d="M0 11h10v10H0z" />
                <path fill="#ffb900" d="M11 11h10v10H11z" />
              </svg>
              {t("login.microsoft", "Sign in with Microsoft")}
            </a>
            <details className="breakglass">
              <summary>{t("login.emergency", "Emergency sign-in (break-glass account)")}</summary>
              <p className="hint">
                {t("login.emergency.hint", "For when Microsoft 365 sign-in is unavailable. Every use is logged and alerted.")}
              </p>
              <LocalSignIn />
            </details>
          </>
        ) : (
          <>
            <p className="hint">
              {t("login.noEntra", "Microsoft sign-in is not set up yet. Sign in with a break-glass account.")}
            </p>
            <LocalSignIn />
          </>
        )}

        {(branding.support_email || branding.support_url) && (
          <footer className="auth-foot muted">
            {t("login.help", "Need help?")}{" "}
            {branding.support_url && <a href={branding.support_url}>{t("login.support", "Support")}</a>}
            {branding.support_email && branding.support_url && " · "}
            {branding.support_email && (
              <a href={`mailto:${branding.support_email}`}>{branding.support_email}</a>
            )}
          </footer>
        )}
        <div className="auth-lang">
          <LanguageSelect />
        </div>
      </div>
    </main>
  );
}
