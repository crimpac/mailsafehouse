import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Dialog } from "../components/Dialog";
import { Field, FormError } from "../components/Field";
import { useToast } from "../components/Toasts";
import { api, ApiError, type CreatedRepository, type RepositoryInfo } from "../lib/api";
import { downloadText, formatBytes, generatePassphrase } from "../lib/download";
import { PageHeader } from "./Shell";
import { locale, t, tx } from "../i18n";

const dateFmt = new Intl.DateTimeFormat(locale(), { dateStyle: "medium" });

export interface Defaults {
  root: string;
  min_passphrase: number;
}

/** The form that creates or connects a repository; ``embedded`` drops its card and heading (for the setup wizard). */
export function AddRepository({
  defaults,
  first,
  onAdded,
  embedded = false,
}: {
  defaults: Defaults;
  first: boolean;
  onAdded: (r: CreatedRepository) => void;
  embedded?: boolean;
}) {
  const [mode, setMode] = useState<"create" | "connect">("create");
  const [name, setName] = useState(first ? t("storage.defaultName", "Primary") : "");
  const [location, setLocation] = useState(first ? "primary" : "");
  const [passphrase, setPassphrase] = useState("");
  const [confirm, setConfirm] = useState("");
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const confirmRef = useRef<HTMLInputElement>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onAdded(await api.post<CreatedRepository>("/repositories", { mode, name, location, passphrase }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("storage.setupFailed", "Could not set up the repository."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className={embedded ? "stack-sm" : "card stack-sm"} onSubmit={submit} aria-labelledby={embedded ? undefined : "add-repo"}>
      {!embedded && (
        <h2 id="add-repo">{first ? t("overview.check.storage", "Set up backup storage") : t("storage.add", "Add a repository")}</h2>
      )}
      <fieldset>
        <legend>{t("storage.mode", "What do you want to do?")}</legend>
        <span className="radio">
          <input type="radio" id="mode-create" name="mode" checked={mode === "create"} onChange={() => setMode("create")} />
          <label htmlFor="mode-create">{t("storage.mode.create", "Create a new repository")}</label>
        </span>
        <span className="radio">
          <input type="radio" id="mode-connect" name="mode" checked={mode === "connect"} onChange={() => setMode("connect")} />
          <label htmlFor="mode-connect">{t("storage.mode.connect", "Connect an existing repository (new server or disaster recovery)")}</label>
        </span>
      </fieldset>
      <div className="grid-2">
        <Field label={t("common.name", "Name")} required maxLength={128} error={t("common.nameRequired", "Enter a name.")} value={name} onChange={(e) => setName(e.target.value)} />
        <Field
          label={t("storage.folder", "Folder")}
          hint={tx(
            "storage.folder.hint",
            "Inside the backup volume <code>{root}</code>. Mount other disks or network shares below it.",
            { root: defaults.root, code: (c) => <code>{c}</code> },
          )}
          spellCheck={false}
          autoComplete="off"
          value={location}
          onChange={(e) => setLocation(e.target.value)}
        />
      </div>
      <Field
        label={t("storage.passphrase", "Repository passphrase")}
        hint={
          mode === "create"
            ? tx(
                "storage.passphrase.hint",
                "At least {min} characters. It encrypts every backup. <strong>If it is lost, the backups cannot be read</strong>: you will get a recovery kit to keep offline.",
                { min: defaults.min_passphrase, strong: (c) => <strong>{c}</strong> },
              )
            : t("storage.passphrase.connectHint", "The passphrase from the repository’s recovery kit.")
        }
        type={shown ? "text" : "password"}
        autoComplete={mode === "create" ? "new-password" : "current-password"}
        spellCheck={false}
        required
        minLength={mode === "create" ? defaults.min_passphrase : 1}
        error={t("storage.passphrase.error", "Use at least {min} characters.", { min: defaults.min_passphrase })}
        value={passphrase}
        onChange={(e) => {
          setPassphrase(e.target.value);
          confirmRef.current?.setCustomValidity("");
        }}
      />
      <div className="row">
        {mode === "create" && (
          <button
            type="button"
            className="button secondary small"
            onClick={() => {
              const p = generatePassphrase();
              setPassphrase(p);
              setConfirm(p);
              setShown(true);
            }}
          >
            {t("storage.generate", "Generate a strong passphrase")}
          </button>
        )}
        <button type="button" className="button secondary small" aria-pressed={shown} onClick={() => setShown(!shown)}>
          {shown ? t("storage.hide", "Hide passphrase") : t("storage.show", "Show passphrase")}
        </button>
      </div>
      {mode === "create" && (
        <Field
          ref={confirmRef}
          label={t("storage.confirm", "Confirm passphrase")}
          type={shown ? "text" : "password"}
          autoComplete="new-password"
          spellCheck={false}
          required
          error={t("storage.confirm.error", "The passphrases do not match.")}
          value={confirm}
          onChange={(e) => {
            setConfirm(e.target.value);
            e.target.setCustomValidity(e.target.value === passphrase ? "" : "mismatch");
          }}
        />
      )}
      <FormError message={error} />
      <div className="actions">
        <button type="submit" className="button primary" disabled={busy}>
          {busy ? t("common.working", "Working…") : mode === "create" ? t("storage.create", "Create repository") : t("storage.connect", "Connect repository")}
        </button>
      </div>
    </form>
  );
}

export function KitDialog({ repo, onClose }: { repo: CreatedRepository | null; onClose: () => void }) {
  const [downloaded, setDownloaded] = useState(false);
  const [stored, setStored] = useState(false);
  useEffect(() => {
    setDownloaded(false);
    setStored(false);
  }, [repo]);
  return (
    <Dialog open={!!repo} title={t("storage.kit.title", "Save the recovery kit")} onClose={onClose} closedBy="none">
      {repo && (
        <form method="dialog" className="stack-sm" onSubmit={(e) => !stored && e.preventDefault()}>
          <p>
            {tx(
              "storage.kit.body",
              "The recovery kit holds the passphrase of <strong>{name}</strong>. Without it, nobody can read these backups if this server is lost. Keep it offline, away from Microsoft 365: a password manager that does not depend on it, or printed in a safe.",
              { name: repo.name, strong: (c) => <strong>{c}</strong> },
            )}
          </p>
          <p>
            <button
              type="button"
              className="button primary"
              onClick={() => {
                downloadText(`recovery-kit-${repo.repo_id}.txt`, repo.recovery_kit);
                setDownloaded(true);
              }}
            >
              {t("storage.kit.download", "Download recovery kit")}
            </button>
          </p>
          <span className="checkbox">
            <input id="kit-stored" type="checkbox" required checked={stored} onChange={(e) => setStored(e.target.checked)} />
            <label htmlFor="kit-stored">{t("storage.kit.stored", "I have stored the recovery kit somewhere safe")}</label>
          </span>
          <div className="actions">
            <button type="submit" className="button secondary" disabled={!downloaded}>
              {t("common.done", "Done")}
            </button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

export function StoragePage() {
  const toast = useToast();
  const [repos, setRepos] = useState<RepositoryInfo[] | null>(null);
  const [defaults, setDefaults] = useState<Defaults | null>(null);
  const [created, setCreated] = useState<CreatedRepository | null>(null);
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => {
    api.get<RepositoryInfo[]>("/repositories").then(setRepos, () => setRepos([]));
  }, []);
  useEffect(() => {
    load();
    api.get<Defaults>("/repositories/defaults").then(setDefaults);
  }, [load]);

  const downloadKit = async (r: RepositoryInfo) => {
    const res = await fetch(`/api/v1/repositories/${r.id}/recovery-kit`, { credentials: "same-origin" });
    if (!res.ok) {
      toast(t("storage.kit.downloadFailed", "Could not download the recovery kit."), "error");
      return;
    }
    downloadText(`recovery-kit-${r.repo_id}.txt`, await res.text());
  };

  const closeKit = useCallback(() => {
    setCreated(null);
    load();
  }, [load]);

  return (
    <>
      <PageHeader title={t("nav.storage", "Backup storage")}>
        {t("storage.intro", "Backups are stored in encrypted, deduplicated repositories. Each backup job writes to one.")}
      </PageHeader>

      {repos && repos.length > 0 && (
        <section className="card" aria-labelledby="repos-heading">
          <div className="card-head">
            <h2 id="repos-heading">{t("storage.repositories", "Repositories")}</h2>
            {!adding && (
              <button type="button" className="button secondary" onClick={() => setAdding(true)}>
                {t("storage.addButton", "Add repository")}
              </button>
            )}
          </div>
          <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="repos-heading">
            <table className="row-cards">
              <thead>
                <tr>
                  <th scope="col">{t("common.name", "Name")}</th>
                  <th scope="col">{t("storage.location", "Location")}</th>
                  <th scope="col">{t("storage.stored", "Stored")}</th>
                  <th scope="col">{t("storage.created", "Created")}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t("common.actions", "Actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {repos.map((r) => (
                  <tr key={r.id}>
                    <th scope="row">{r.name}</th>
                    <td data-label={t("storage.location", "Location")}>
                      <code>{r.location}</code>
                    </td>
                    <td data-label={t("storage.stored", "Stored")}>
                      {r.error ? (
                        <span className="badge danger">{r.error}</span>
                      ) : (
                        <>
                          {formatBytes(r.stored_bytes ?? 0)}
                          {!!r.raw_bytes && (
                            <span className="muted block">{t("storage.raw", "{size} before compression", { size: formatBytes(r.raw_bytes) })}</span>
                          )}
                        </>
                      )}
                    </td>
                    <td data-label={t("storage.created", "Created")}>{dateFmt.format(new Date(r.created_at))}</td>
                    <td className="row-actions">
                      <button type="button" className="button secondary small" onClick={() => downloadKit(r)}>
                        {t("storage.kitButton", "Recovery kit")}
                        <span className="visually-hidden"> {r.name}</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {defaults && repos && (repos.length === 0 || adding) && (
        <AddRepository
          defaults={defaults}
          first={repos.length === 0}
          onAdded={(r) => {
            setAdding(false);
            setCreated(r);
          }}
        />
      )}
      <KitDialog repo={created} onClose={closeKit} />
    </>
  );
}
