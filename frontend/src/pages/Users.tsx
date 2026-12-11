import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Dialog } from "../components/Dialog";
import { EnrolmentPanel } from "../components/Enrolment";
import { Field, FormError } from "../components/Field";
import { useToast } from "../components/Toasts";
import { api, ApiError, type Enrolment, type TenantSetup, type User } from "../lib/api";
import { docs, entraAppUsers } from "../lib/links";
import { ROLE_LABELS, useApp } from "../lib/app";
import { PageHeader } from "./Shell";
import { locale, t, tx } from "../i18n";

const fmt = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" });
const when = (iso: string | null) => (iso ? fmt.format(new Date(iso)) : t("users.never", "Never"));

type Mode =
  | { kind: "create" }
  | { kind: "reset"; user: User }
  | { kind: "enrol"; enrolment: Enrolment; password?: string }
  | { kind: "disable"; user: User }
  | null;

function CreateForm({ onCreated }: { onCreated: (e: Enrolment, password: string) => void }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const enrol = await api.post<Enrolment>("/users/local", {
        username,
        display_name: displayName,
        password,
      });
      onCreated(enrol, password);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("users.createFailed", "Could not create the account."));
      setBusy(false);
    }
  };

  return (
    <form className="stack-sm" onSubmit={submit}>
      <p>
        {t(
          "users.create.intro",
          "Create this with the person who will hold the account: they need to scan the QR code with their authenticator on the next step.",
        )}
      </p>
      <Field
        label={t("common.username", "Username")}
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        required
        minLength={3}
        pattern="[A-Za-z0-9._\-]+"
        error={t("setup.username.error", "Use 3–64 letters, digits, dots, dashes or underscores.")}
        value={username}
        onChange={(e) => setUsername(e.target.value)}
        autoFocus
      />
      <Field
        label={t("common.displayName", "Display name")}
        value={displayName}
        onChange={(e) => setDisplayName(e.target.value)}
      />
      <Field
        label={t("common.password", "Password")}
        hint={t("users.password.hint", "At least 14 characters.")}
        type="password"
        autoComplete="new-password"
        required
        minLength={14}
        error={t("setup.password.error", "Use at least 14 characters.")}
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      <FormError message={error} />
      <div className="actions">
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? t("setup.creating", "Creating…") : t("users.createEnrol", "Create and enrol")}
        </button>
      </div>
    </form>
  );
}

function ResetForm({ user, onReset }: { user: User; onReset: (e: Enrolment, pw?: string) => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const enrol = await api.post<Enrolment>(`/users/${user.id}/reset`, {
        password: password || null,
      });
      onReset(enrol, password || undefined);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("users.resetFailed", "Could not reset the account."));
      setBusy(false);
    }
  };
  return (
    <form className="stack-sm" onSubmit={submit}>
      <p>
        {tx(
          "users.reset.intro",
          "This replaces the authenticator and recovery codes of <strong>{username}</strong> and signs them out. The account cannot sign in until the new authenticator is confirmed.",
          { username: user.username, strong: (c) => <strong>{c}</strong> },
        )}
      </p>
      <Field
        label={t("users.newPassword", "New password (optional)")}
        hint={t("users.newPassword.hint", "Leave empty to keep the current password. At least 14 characters.")}
        type="password"
        autoComplete="new-password"
        minLength={14}
        error={t("setup.password.error", "Use at least 14 characters.")}
        value={password}
        onChange={(e) => setPassword(e.target.value)}
      />
      <FormError message={error} />
      <div className="actions">
        <button type="submit" className="button danger" disabled={busy}>
          {busy ? t("users.resetting", "Resetting…") : t("users.resetAuth", "Reset authenticator")}
        </button>
      </div>
    </form>
  );
}

export function UsersPage() {
  const { session } = useApp();
  const toast = useToast();
  const [users, setUsers] = useState<User[] | null>(null);
  const [mode, setMode] = useState<Mode>(null);
  const close = useCallback(() => setMode(null), []);

  const load = useCallback(() => {
    api.get<User[]>("/users").then(setUsers, () => setUsers([]));
  }, []);
  useEffect(load, [load]);

  // Where Microsoft users get their roles: the Sign-in app's "Users and groups" in Entra.
  const [signinApp, setSigninApp] = useState<string | null>(null);
  useEffect(() => {
    api.get<TenantSetup>("/setup/tenant").then(
      (d) => {
        const app = d.tenant?.apps.find((a) => a.purpose === "signin");
        setSigninApp(app?.sp_object_id ? entraAppUsers(app.sp_object_id, app.client_id) : null);
      },
      () => setSigninApp(null),
    );
  }, []);

  const setDisabled = async (u: User, disabled: boolean) => {
    try {
      await api.patch(`/users/${u.id}`, { disabled });
      setMode(null);
      toast(disabled ? t("users.disabledToast", "{name} disabled.", { name: u.username }) : t("users.enabledToast", "{name} enabled.", { name: u.username }));
      load();
    } catch (err) {
      setMode(null);
      toast(err instanceof ApiError ? err.message : t("users.changeFailed", "Could not change the user."), "error");
    }
  };

  const local = users?.filter((u) => u.source === "local") ?? [];
  const entra = users?.filter((u) => u.source === "entra") ?? [];

  return (
    <>
      <PageHeader title={t("nav.users", "Users")}>
        {t(
          "users.intro",
          "Microsoft users and their roles are managed in Entra ID (app role assignments on the sign-in app); they appear here after their first sign-in. Break-glass accounts are managed here.",
        )}
      </PageHeader>

      <section className="card" aria-labelledby="bg-heading">
        <div className="card-head">
          <h2 id="bg-heading">{t("users.breakGlass", "Break-glass accounts")}</h2>
          <button type="button" className="button primary" onClick={() => setMode({ kind: "create" })}>
            {t("users.new", "New break-glass admin")}
          </button>
        </div>
        <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="bg-heading">
          <table className="row-cards">
            <thead>
              <tr>
                <th scope="col">{t("users.user", "User")}</th>
                <th scope="col">{t("users.status", "Status")}</th>
                <th scope="col">{t("users.recoveryCodes", "Recovery codes")}</th>
                <th scope="col">{t("users.lastSignIn", "Last sign-in")}</th>
                <th scope="col">
                  <span className="visually-hidden">{t("common.actions", "Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {local.map((u) => (
                <tr key={u.id}>
                  <th scope="row">
                    {u.display_name || u.username}
                    {u.display_name && <span className="muted block">{u.username}</span>}
                  </th>
                  <td data-label={t("users.status", "Status")}>
                    {u.disabled ? (
                      <span className="badge warn">{t("users.badge.disabled", "Disabled")}</span>
                    ) : !u.totp_confirmed ? (
                      <span className="badge warn">{t("users.badge.awaiting", "Awaiting authenticator")}</span>
                    ) : u.locked_until && new Date(u.locked_until) > new Date() ? (
                      <span className="badge danger">{t("users.badge.locked", "Locked")}</span>
                    ) : (
                      <span className="badge ok">{t("users.badge.active", "Active")}</span>
                    )}
                  </td>
                  <td data-label={t("users.recoveryCodes", "Recovery codes")}>{t("users.codesLeft", "{n} left", { n: u.recovery_codes_left })}</td>
                  <td data-label={t("users.lastSignIn", "Last sign-in")}>{when(u.last_login_at)}</td>
                  <td className="row-actions">
                    <button
                      type="button"
                      className="button secondary small"
                      onClick={() => setMode({ kind: "reset", user: u })}
                    >
                      {t("users.reset", "Reset")}
                      <span className="visually-hidden"> {u.display_name || u.username}</span>
                    </button>
                    {u.disabled ? (
                      <button type="button" className="button secondary small" onClick={() => setDisabled(u, false)}>
                        {t("users.enable", "Enable")}
                        <span className="visually-hidden"> {u.display_name || u.username}</span>
                      </button>
                    ) : (
                      u.username !== session?.username && (
                        <button
                          type="button"
                          className="button secondary small"
                          onClick={() => setMode({ kind: "disable", user: u })}
                        >
                          {t("users.disable", "Disable")}
                          <span className="visually-hidden"> {u.display_name || u.username}</span>
                        </button>
                      )
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card" aria-labelledby="entra-heading">
        <div className="card-head">
          <h2 id="entra-heading">{t("users.microsoft", "Microsoft users")}</h2>
          <div className="row">
            {signinApp && (
              <a className="button primary" href={signinApp} target="_blank" rel="noreferrer noopener">
                {t("users.entraLink", "Add or change people in Entra ID")}
                <span className="visually-hidden"> {t("common.newTab", "(opens in a new tab)")}</span>
              </a>
            )}
            <a className="button secondary" href={docs("guide/people.html")} target="_blank" rel="noreferrer noopener">
              {t("users.docsLink", "How people and roles work")}
              <span className="visually-hidden"> {t("common.newTab", "(opens in a new tab)")}</span>
            </a>
          </div>
        </div>
        <p className="hint">
          {t(
            "users.microsoft.hint",
            "To let someone sign in, assign them a role on the Mail Safehouse – Sign-in app in Entra ID. A role change applies at their next sign-in. Block stops someone signing in here, whatever Entra says.",
          )}
        </p>
        {entra.length === 0 ? (
          <p className="muted">{t("users.noneMicrosoft", "Nobody has signed in with Microsoft yet.")}</p>
        ) : (
          <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="entra-heading">
            <table className="row-cards">
              <thead>
                <tr>
                  <th scope="col">{t("users.user", "User")}</th>
                  <th scope="col">{t("users.role", "Role at last sign-in")}</th>
                  <th scope="col">{t("users.lastSignIn", "Last sign-in")}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t("common.actions", "Actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {entra.map((u) => (
                  <tr key={u.id}>
                    <th scope="row">
                      {u.display_name || u.username}
                      <span className="muted block">{u.username}</span>
                    </th>
                    <td data-label={t("users.role", "Role at last sign-in")}>{u.role ? ROLE_LABELS[u.role] : t("common.none", "None")}</td>
                    <td data-label={t("users.lastSignIn", "Last sign-in")}>{when(u.last_login_at)}</td>
                    <td className="row-actions">
                      {u.username !== session?.username && (
                        <button
                          type="button"
                          className="button secondary small"
                          onClick={() =>
                            u.disabled ? setDisabled(u, false) : setMode({ kind: "disable", user: u })
                          }
                        >
                          {u.disabled ? t("users.enable", "Enable") : t("users.block", "Block")}
                          <span className="visually-hidden"> {u.display_name || u.username}</span>
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Dialog open={mode?.kind === "create"} title={t("users.new", "New break-glass admin")} onClose={close}>
        <CreateForm onCreated={(enrolment, password) => setMode({ kind: "enrol", enrolment, password })} />
      </Dialog>
      <Dialog
        open={mode?.kind === "reset"}
        title={t("users.resetTitle", "Reset {name}", { name: mode?.kind === "reset" ? mode.user.username : "" })}
        onClose={close}
      >
        {mode?.kind === "reset" && (
          <ResetForm user={mode.user} onReset={(enrolment, password) => setMode({ kind: "enrol", enrolment, password })} />
        )}
      </Dialog>
      <Dialog
        open={mode?.kind === "enrol"}
        title={t("setup.heading.authenticator", "Set up the authenticator")}
        onClose={() => {
          close();
          load();
        }}
        closedBy="none"
        wide
      >
        {mode?.kind === "enrol" && (
          <EnrolmentPanel
            enrolment={mode.enrolment}
            password={mode.password}
            onDone={() => {
              setMode(null);
              toast(t("users.active", "{name} is active.", { name: mode.enrolment.username }));
              load();
            }}
          />
        )}
      </Dialog>
      <Dialog
        open={mode?.kind === "disable"}
        title={t("users.disableTitle", "Disable {name}?", { name: mode?.kind === "disable" ? mode.user.username : "" })}
        onClose={close}
      >
        {mode?.kind === "disable" && (
          <form method="dialog" className="stack-sm">
            <p>{t("users.disable.body", "They are signed out at once and cannot sign in until enabled again.")}</p>
            <div className="actions">
              <button type="submit" value="cancel" className="button secondary" autoFocus>
                {t("common.cancel", "Cancel")}
              </button>
              <button
                type="button"
                className="button danger"
                onClick={() => setDisabled(mode.user, true)}
              >
                {t("users.disable", "Disable")}
              </button>
            </div>
          </form>
        )}
      </Dialog>
    </>
  );
}
