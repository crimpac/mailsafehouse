/**
 * Restore: the dialog that starts one from Browse, and how a restore run
 * reads in the run details.
 *
 * Where the messages go is always asked (no default): back into their
 * original folders, or into a new folder that keeps the folder structure.
 */
import { type FormEvent, useEffect, useId, useState } from "react";
import { Dialog } from "../components/Dialog";
import { Field, FormError } from "../components/Field";
import { refreshTasks } from "../components/Tasks";
import { useToast } from "../components/Toasts";
import { list, locale, t } from "../i18n";
import {
  ApiError,
  api,
  type BrowseObject,
  type JobRun,
  type RestorePreview,
  type RestoreRequest,
  type RestoreScope,
} from "../lib/api";
import { formatBytes } from "../lib/download";
import { Link } from "../lib/router";
import { AreaPicker } from "./AreaPicker";

const numFmt = new Intl.NumberFormat(locale());
const num = (v: number | null | undefined) => numFmt.format(v ?? 0);
const when = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" });

/** "Restored 2026-12-03 14:05": sorts by date in any language. */
function defaultFolder(): string {
  const stamp = new Intl.DateTimeFormat("sv-SE", { dateStyle: "short", timeStyle: "short" }).format(
    new Date(),
  );
  return t("restore.folderDefault", "Restored {date}", { date: stamp });
}

/** What is being restored, in words. */
export interface RestoreWhat {
  scope: RestoreScope;
  /** e.g. "3 selected messages" or "Everything in Inbox/Projects". */
  summary: string;
}

export function RestoreDialog({
  object,
  what,
  onClose,
  onStarted,
}: {
  object: BrowseObject;
  what: RestoreWhat | null;
  onClose: () => void;
  onStarted: () => void;
}) {
  const toast = useToast();
  const id = useId();
  const [preview, setPreview] = useState<RestorePreview | null>(null);
  const [into, setInto] = useState<"same" | "other">("same");
  const [target, setTarget] = useState<BrowseObject | null>(null);
  const [destination, setDestination] = useState<RestoreRequest["destination"] | null>(null);
  const [folder, setFolder] = useState(defaultFolder);
  const [notify, setNotify] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // A fresh form each time it opens.
  useEffect(() => {
    if (!what) return;
    setPreview(null);
    setInto("same");
    setTarget(null);
    setDestination(null);
    setFolder(defaultFolder());
    setNotify(true);
    setError(null);
    let stale = false;
    api
      .post<RestorePreview>("/restores/preview", what.scope)
      .then((p) => !stale && setPreview(p))
      .catch((err) => !stale && setError(err instanceof ApiError ? err.message : String(err)));
    return () => {
      stale = true;
    };
  }, [what]);

  // OneDrive files, or (the default) a mailbox's items.
  const drive = object.module_id === "onedrive";
  const other = into === "other";
  const otherTarget = other && target && target.id !== object.id ? target : null;
  const targetName = otherTarget?.display_name ?? object.display_name;
  const nothing = preview !== null && preview.items === preview.without_copy;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!what) return;
    if (other && !target) {
      setError(
        drive
          ? t("restore.drive.error.target", "Choose the OneDrive to restore into.")
          : t("restore.error.target", "Choose the mailbox to restore into."),
      );
      return;
    }
    if (!destination) {
      setError(
        drive
          ? t("restore.drive.error.destination", "Choose where in the OneDrive to put them.")
          : t("restore.error.destination", "Choose where in the mailbox to put them."),
      );
      return;
    }
    if (destination === "folder" && !folder.trim()) {
      setError(t("restore.error.folder", "Name the folder to restore into."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const body: RestoreRequest = {
        ...what.scope,
        target_object_id: otherTarget?.id ?? null,
        destination,
        folder_name: destination === "folder" ? folder.trim() : "",
        notify,
      };
      await api.post<JobRun>("/restores", body);
      refreshTasks();
      toast(
        t("restore.started", "Restore into {mailbox} started. The bell at the top shows its progress.", {
          mailbox: targetName,
        }),
      );
      onStarted();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("restore.failedToStart", "Could not start the restore."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={!!what} title={t("restore.title", "Restore")} onClose={onClose} wide>
      {what && (
        <form className="stack restore-form" onSubmit={submit}>
          <div>
            <p>
              <strong>{what.summary}</strong>
            </p>
            <p className="muted" aria-live="polite">
              {preview === null
                ? t("restore.counting", "Counting…")
                : t(
                    "restore.preview",
                    "{n, plural, one {# item} other {# items}} in {folders, plural, one {# folder} other {# folders}}, {size}",
                    { n: preview.items, folders: preview.folders, size: formatBytes(preview.bytes) },
                  )}
            </p>
          </div>
          {!!preview?.without_copy && (
            <p className="notice warn">
              {t(
                "restore.withoutCopy",
                "{n, plural, one {# item was} other {# items were}} backed up before restore copies were kept, so {n, plural, one {it} other {they}} can't be restored yet. The rest can.",
                { n: preview.without_copy },
              )}
            </p>
          )}

          <fieldset className="scope">
            <legend>{t("restore.into", "Restore into")}</legend>
            <span className="radio">
              <input
                type="radio"
                id={`${id}-same`}
                name={`${id}-into`}
                checked={into === "same"}
                onChange={() => setInto("same")}
              />
              <label htmlFor={`${id}-same`}>
                {t("restore.into.same", "{mailbox}, where they came from", { mailbox: object.display_name })}
              </label>
            </span>
            <span className="radio">
              <input
                type="radio"
                id={`${id}-other`}
                name={`${id}-into`}
                checked={other}
                onChange={() => setInto("other")}
              />
              <label htmlFor={`${id}-other`}>
                {drive
                  ? t("restore.drive.into.other", "Another user’s OneDrive")
                  : t("restore.into.other", "Another mailbox")}
              </label>
            </span>
            {other &&
              (target ? (
                <p className="restore-target">
                  <strong data-source="server">{target.display_name}</strong>{" "}
                  <button type="button" className="button secondary small" onClick={() => setTarget(null)}>
                    {t("browse.changeArea", "Change…")}
                  </button>
                </p>
              ) : (
                <div className="restore-picker">
                  <AreaPicker
                    current={null}
                    moduleId={object.module_id}
                    onChoose={setTarget}
                    label={
                      drive
                        ? t("restore.drive.find", "Find the OneDrive")
                        : t("restore.findMailbox", "Find the mailbox")
                    }
                  />
                </div>
              ))}
          </fieldset>

          <fieldset className="scope">
            <legend>{t("restore.where", "Put them")}</legend>
            <span className="radio">
              <input
                type="radio"
                id={`${id}-original`}
                name={`${id}-dest`}
                checked={destination === "original"}
                onChange={() => setDestination("original")}
                aria-describedby={`${id}-original-hint`}
              />
              <label htmlFor={`${id}-original`}>{t("restore.original", "In their original folders")}</label>
            </span>
            <p className="hint" id={`${id}-original-hint`}>
              {otherTarget
                ? t(
                    "restore.original.hintOther",
                    "The same folders in {mailbox}; folders that don't exist are created.",
                    { mailbox: otherTarget.display_name },
                  )
                : drive
                  ? t(
                      "restore.drive.original.hint",
                      "Folders that no longer exist are created. Files still in their folder, unchanged, are skipped, so nothing is doubled. A file edited since, or whose name is taken, comes back beside it with a number added (“report 1.pdf”).",
                    )
                  : t(
                      "restore.original.hint",
                      "Folders that no longer exist are created. Items still in their folder, unchanged, are skipped, so nothing is doubled. An event, contact or task edited since comes back as a copy beside it.",
                    )}
            </p>
            <span className="radio">
              <input
                type="radio"
                id={`${id}-folder`}
                name={`${id}-dest`}
                checked={destination === "folder"}
                onChange={() => setDestination("folder")}
                aria-describedby={`${id}-folder-hint`}
              />
              <label htmlFor={`${id}-folder`}>{t("restore.folder", "In a new folder")}</label>
            </span>
            <p className="hint" id={`${id}-folder-hint`}>
              {drive
                ? t(
                    "restore.drive.folder.hint",
                    "Files go in a new folder at the top of the OneDrive, keeping their folders. Everything is restored, even files still in place.",
                  )
                : t(
                    "restore.folder.hint",
                    "Mail goes in a new folder at the top of the mailbox, calendar events in a new calendar, contacts in a new contacts folder and tasks in a new task list, keeping their folders. Everything is restored, even items still in place.",
                  )}
            </p>
            {destination === "folder" && (
              <Field
                label={t("restore.folderName", "Folder name")}
                value={folder}
                maxLength={200}
                onChange={(e) => setFolder(e.target.value)}
                required
              />
            )}
          </fieldset>

          <div>
            <span className="checkbox">
              <input
                type="checkbox"
                id={`${id}-notify`}
                checked={notify}
                onChange={(e) => setNotify(e.target.checked)}
                aria-describedby={`${id}-notify-hint`}
              />
              <label htmlFor={`${id}-notify`}>{t("restore.notify", "Notify when it finishes")}</label>
            </span>
            <p className="hint" id={`${id}-notify-hint`}>
              {t(
                "restore.notify.hint",
                "Emails the notification recipients, even if they only get warnings and errors.",
              )}
            </p>
          </div>
          <p className="hint">
            {t(
              "restore.fidelity",
              "Items come back as they were: read or unread, flags, dates and attachments. Restored meetings send no invitations.",
            )}
          </p>
          <FormError message={error} />
          <div className="actions">
            <button type="button" className="button secondary" onClick={onClose}>
              {t("common.cancel", "Cancel")}
            </button>
            <button type="submit" className="button primary" disabled={busy || preview === null || nothing}>
              {t("restore.start", "Start restore")}
            </button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

/** One line for the runs table: what a restore did. */
export function restoreChanges(run: JobRun): string {
  const st = run.stats;
  if (run.status === "queued" || run.status === "running")
    return t("restore.toDo", "{n, plural, one {# item} other {# items}}", { n: st.items ?? 0 });
  const parts = [
    st.restored ? t("restore.restored", "{n, number} restored", { n: st.restored }) : "",
    st.skipped ? t("restore.skipped", "{n, number} already there", { n: st.skipped }) : "",
    st.failed ? t("restore.failed", "{n, number} failed", { n: st.failed }) : "",
  ].filter(Boolean);
  return parts.length ? list(parts) : t("restore.none", "Nothing restored");
}

/** The details of a restore run. */
export function RestoreFacts({ run }: { run: JobRun }) {
  const st = run.stats;
  const req = st.request;
  if (!req) return null;
  const done = run.status !== "queued" && run.status !== "running";
  return (
    <div className="stack-sm">
      <dl className="facts">
        <dt>{t("restore.from", "From")}</dt>
        <dd data-source="server">
          <Link to={`/browse?object=${req.object_id}`}>{st.source}</Link>
        </dd>
        <dt>{t("restore.into", "Restore into")}</dt>
        <dd data-source="server">{st.target}</dd>
        <dt>{t("restore.asOf", "As of")}</dt>
        <dd>{req.at ? when.format(new Date(req.at)) : "—"}</dd>
        <dt>{t("restore.where", "Put them")}</dt>
        <dd>
          {req.destination === "folder"
            ? t("restore.inFolder", "In the new folder “{folder}”", { folder: req.folder_name ?? "" })
            : t("restore.original", "In their original folders")}
        </dd>
        <dt>{t("restore.messages", "Items")}</dt>
        <dd>{done ? restoreChanges(run) : num(st.items)}</dd>
        {!!st.folders_created?.length && (
          <>
            <dt>{t("restore.foldersCreated", "Folders created")}</dt>
            <dd data-source="server">{list(st.folders_created)}</dd>
          </>
        )}
      </dl>
      {!!st.errors?.length && (
        <div className="notice warn">
          <p>{t("restore.errors", "Not restored:")}</p>
          <ul data-source="server">
            {st.errors.map((e, i) => (
              <li key={i}>{e}</li>
            ))}
          </ul>
          {(st.failed ?? 0) > st.errors.length && (
            <p className="muted">
              {t("restore.moreErrors", "…and {n} more.", { n: num((st.failed ?? 0) - st.errors.length) })}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
