import { useCallback, useEffect, useState } from "react";
import { Dialog } from "../components/Dialog";
import { useToast } from "../components/Toasts";
import {
  api,
  ApiError,
  type BrowseItem,
  type BrowseObject,
  type Change,
  type ItemPage,
  type ItemColumn,
  type ItemType,
  type ItemVersion,
  type MailView,
  type ModuleInfo,
  type ObjectPage,
  type RestoreScope,
  type Snapshot,
} from "../lib/api";
import { downloadText, formatBytes, saveBlob } from "../lib/download";
import { type DiffLine, diffJson } from "../lib/jsondiff";
import { Link, navigate, useSearchParams } from "../lib/router";
import { PageHeader } from "./Shell";
import { locale, t, tx } from "../i18n";
import { cellText, columnLabel } from "../lib/columns";
import { useApp, hasRole } from "../lib/app";
import { AreaPicker, objectDetail, useDebounced } from "./AreaPicker";
import { RestoreDialog, type RestoreWhat } from "./RestoreParts";
import { FolderTree, type PointInTime, PointInTimePicker, pointInTime, SortHeader } from "./BrowseParts";

const when = new Intl.DateTimeFormat(locale(), {
  dateStyle: "medium",
  timeStyle: "short",
});
/** A date from a server or a mail header; text that isn't a date is shown as it is. */
const fmt = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : when.format(d);
};
// Backup runs can be minutes apart: show seconds where runs are picked.
const precise = new Intl.DateTimeFormat(locale(), {
  dateStyle: "medium",
  timeStyle: "medium",
});
const fmtRun = (iso: string) => precise.format(new Date(iso));
const PAGE = 200;

async function fetchContent(versionId: number): Promise<string> {
  const res = await fetch(`/api/v1/browse/versions/${versionId}/content`, {
    credentials: "same-origin",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.text();
}

function pretty(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

/** A metadata value: booleans as a check or a cross, the rest as text. */
function MetaCell({ value, column }: { value: unknown; column: ItemColumn }) {
  if (column.format === "bool" && typeof value === "boolean") {
    const label = value ? t("common.yes", "Yes") : t("common.no", "No");
    return (
      <span className={`bool ${value ? "yes" : "no"}`} role="img" aria-label={label} title={label}>
        {value ? "✓" : "✗"}
      </span>
    );
  }
  return <>{cellText(value, column.format)}</>;
}

function DiffTable({ lines }: { lines: DiffLine[] }) {
  if (!lines.length) return <p className="muted">{t("browse.diff.none", "No differences.")}</p>;
  return (
    <div
      className="table-wrap"
      tabIndex={0}
      role="region"
      aria-label={t("browse.diff", "Differences")}
    >
      <table className="diff">
        <thead>
          <tr>
            <th scope="col">{t("browse.diff.property", "Property")}</th>
            <th scope="col">{t("browse.diff.before", "Before")}</th>
            <th scope="col">{t("browse.diff.after", "After")}</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((l) => (
            <tr key={l.path} className={`diff-${l.kind}`}>
              <th scope="row">
                <code>{l.path}</code>
              </th>
              <td>
                {l.before !== undefined ? (
                  <code className="diff-before">{l.before}</code>
                ) : (
                  <span className="muted">{t("browse.diff.notSet", "(not set)")}</span>
                )}
              </td>
              <td>
                {l.after !== undefined ? (
                  <code className="diff-after">{l.after}</code>
                ) : (
                  <span className="muted">{t("browse.diff.notSet", "(not set)")}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A backed-up email: headers, text body and attachments (converted on the server). */
function EmailView({ versionId }: { versionId: number }) {
  const [mail, setMail] = useState<MailView | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setMail(null);
    setError(null);
    let stale = false; // a slower answer for the previous message must not replace this one
    api.get<MailView>(`/browse/versions/${versionId}/message`).then(
      (m) => !stale && setMail(m),
      (e: Error) => !stale && setError(e.message),
    );
    return () => {
      stale = true;
    };
  }, [versionId]);
  if (error) return <p className="notice warn">{error}</p>;
  if (!mail) return <p className="muted">{t("common.loading", "Loading…")}</p>;
  const none = t("browse.mail.none", "(none)");
  return (
    <div className="stack-sm">
      <dl className="facts">
        <dt>{t("browse.mail.from", "From")}</dt>
        <dd>{mail.sender || none}</dd>
        <dt>{t("browse.mail.to", "To")}</dt>
        <dd>{mail.to || none}</dd>
        {mail.cc && (
          <>
            <dt>{t("browse.mail.cc", "Cc")}</dt>
            <dd>{mail.cc}</dd>
          </>
        )}
        <dt>{t("browse.mail.date", "Date")}</dt>
        <dd>{mail.date ? fmt(mail.date) : none}</dd>
        {mail.attachments.length > 0 && (
          <>
            <dt>{t("browse.mail.attachments", "Attachments")}</dt>
            <dd>
              <ul className="plain-list">
                {mail.attachments.map((a, n) => (
                  <li key={n}>
                    {a.filename}{" "}
                    <span className="muted">({formatBytes(a.size)})</span>
                  </li>
                ))}
              </ul>
            </dd>
          </>
        )}
      </dl>
      {mail.body_was_html && (
        <p className="hint">
          {t("browse.mail.html", "Shown as plain text. Download the .eml file to see the original formatting.")}
        </p>
      )}
      <pre className="mail-body" tabIndex={0} aria-label={t("browse.mail.body", "Message text")}>
        {mail.body || t("browse.mail.noText", "(no text)")}
      </pre>
      {mail.truncated && (
        <p className="hint">
          {t("browse.mail.truncated", "The text is cut short here; the .eml file has all of it.")}
        </p>
      )}
    </div>
  );
}

/** Formats items can be downloaded in, in button order; "eml" and "zip" are ZIP archives of one file per item. */
const EXPORT_FORMATS = ["ics", "vcf", "eml", "zip"] as const;
type ExportFormat = (typeof EXPORT_FORMATS)[number];
/** Formats of one item's download in its dialog (a message has its own .eml link). */
const ITEM_FORMATS: readonly ExportFormat[] = ["ics", "vcf"];

/** Download items: .ics (events, tasks), .vcf (contacts) or a ZIP of .eml files; a failure is shown as a toast. */
function useExportDownload() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (scope: RestoreScope, format: ExportFormat) => {
    setBusy(true);
    try {
      const { blob, filename } = await api.download("/browse/export", { ...scope, format });
      saveBlob(filename, blob);
    } catch (err) {
      toast(
        err instanceof ApiError ? err.message : t("browse.exportFailed", "Could not create the download."),
        "error",
      );
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

/** One item: its versions, content and a comparison between two versions. */
function ItemDialog({
  objectId,
  item,
  initialVersion,
  compareTo,
  typeLabel,
  typeOf,
  onClose,
}: {
  objectId: number | null;
  item: { item_id: number; name: string; item_type: string } | null;
  initialVersion: number | null;
  compareTo: number | null;
  typeLabel: (id: string) => string;
  typeOf: (id: string) => ItemType | undefined;
  onClose: () => void;
}) {
  const info = item ? typeOf(item.item_type) : undefined;
  const isMail = info?.media_type === "message/rfc822";
  // A file (e.g. from OneDrive): stored as it is, downloaded under its own name.
  const isFile = !!info && !isMail && info.media_type !== "application/json";
  const opaque = isMail || isFile;
  const exporter = useExportDownload();
  const toast = useToast();
  const [versions, setVersions] = useState<ItemVersion[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [other, setOther] = useState<number | null>(null);
  const [text, setText] = useState<string | null>(null);
  const [diff, setDiff] = useState<DiffLine[] | null>(null);

  useEffect(() => {
    setVersions([]);
    setText(null);
    setDiff(null);
    if (!item) return;
    api
      .get<ItemVersion[]>(`/browse/items/${item.item_id}/versions`)
      .then((vs) => {
        setVersions(vs);
        const start =
          initialVersion ?? vs.find((v) => !v.deleted)?.version_id ?? null;
        setSelected(start);
        setOther(compareTo);
      });
  }, [item, initialVersion, compareTo]);

  const current = versions.find((v) => v.version_id === selected);

  useEffect(() => {
    setText(null);
    if (opaque || !selected || !current || current.deleted) return;
    fetchContent(selected).then(
      (body) => setText(pretty(body)),
      () => toast(t("browse.readFailed", "Could not read this version."), "error"),
    );
  }, [selected, current, toast, opaque]);

  useEffect(() => {
    setDiff(null);
    if (opaque || !selected || !other || !current || current.deleted) return;
    Promise.all([fetchContent(other), fetchContent(selected)]).then(
      ([a, b]) => setDiff(diffJson(JSON.parse(a), JSON.parse(b))),
      () => toast(t("browse.compareFailed", "Could not compare these versions."), "error"),
    );
  }, [selected, other, current, toast, opaque]);

  const choices = versions.filter((v) => !v.deleted);
  return (
    <Dialog
      open={!!item}
      title={item ? `${item.name}` : ""}
      onClose={onClose}
      closedBy="any"
      wide
    >
      {item && (
        <div className="stack-sm">
          <p className="muted">{typeLabel(item.item_type)}</p>
          <div className={opaque ? undefined : "grid-2"}>
            <div className="field">
              <label htmlFor="ver">{t("browse.version", "Version")}</label>
              <select
                id="ver"
                value={selected ?? ""}
                onChange={(e) => setSelected(Number(e.target.value))}
              >
                {versions.map((v) => (
                  <option key={v.version_id} value={v.version_id}>
                    {v.deleted
                      ? t("browse.version.deleted", "{time} (deleted)", { time: fmtRun(v.valid_from) })
                      : v.valid_to
                        ? fmtRun(v.valid_from)
                        : t("browse.version.current", "{time} (current)", { time: fmtRun(v.valid_from) })}
                  </option>
                ))}
              </select>
            </div>
            {!opaque && (
              <div className="field">
                <label htmlFor="cmp">{t("browse.compare", "Compare with")}</label>
                <select
                  id="cmp"
                  value={other ?? ""}
                  onChange={(e) =>
                    setOther(e.target.value ? Number(e.target.value) : null)
                  }
                >
                  <option value="">{t("browse.compare.none", "Don’t compare")}</option>
                  {choices
                    .filter((v) => v.version_id !== selected)
                    .map((v) => (
                      <option key={v.version_id} value={v.version_id}>
                        {fmtRun(v.valid_from)}
                      </option>
                    ))}
                </select>
              </div>
            )}
          </div>
          {current?.deleted ? (
            <p className="notice warn">
              {t("browse.deletedHere", "This was deleted from the tenant at this point. Choose an earlier version to see it.")}
            </p>
          ) : isMail && selected ? (
            <EmailView versionId={selected} />
          ) : isFile ? (
            current && (
              <p>
                {t("browse.fileVersion", "{name} · {size}", {
                  name: current.name,
                  size: formatBytes(current.size),
                })}
              </p>
            )
          ) : other ? (
            diff === null ? (
              <p className="muted">{t("browse.comparing", "Comparing…")}</p>
            ) : (
              <DiffTable lines={diff} />
            )
          ) : text === null ? (
            <p className="muted">{t("common.loading", "Loading…")}</p>
          ) : (
            <pre className="json" tabIndex={0} aria-label={t("browse.content", "Backed-up content")}>
              {text}
            </pre>
          )}
          <div className="actions">
            {isFile && selected && current && !current.deleted && (
              <a
                className="button secondary"
                href={`/api/v1/browse/versions/${selected}/content`}
                download={current.name.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_") || "file"}
              >
                {t("browse.downloadFile.original", "Download file")}
              </a>
            )}
            {isMail && selected && !current?.deleted && (
              <a
                className="button secondary"
                href={`/api/v1/browse/versions/${selected}/content`}
                download={`${item.name.replace(/[^\w.-]+/g, "_").slice(0, 80) || "message"}.${info?.extension ?? "eml"}`}
              >
                {t("browse.downloadEml", "Download .eml")}
              </a>
            )}
            {objectId !== null &&
              current &&
              !current.deleted &&
              !other &&
              ITEM_FORMATS.filter((f) => info?.exports?.includes(f)).map((format) => (
                <button
                  key={format}
                  type="button"
                  className="button secondary"
                  disabled={exporter.busy}
                  onClick={() =>
                    exporter.run({ object_id: objectId, item_ids: [item.item_id], at: current.valid_from }, format)
                  }
                >
                  {t("browse.downloadFile", "Download .{format}", { format })}
                </button>
              ))}
            {text && !other && (
              <button
                type="button"
                className="button secondary"
                onClick={() =>
                  downloadText(
                    `${item.name.replace(/[^\w.-]+/g, "_")}.json`,
                    text,
                  )
                }
              >
                {t("browse.downloadJson", "Download JSON")}
              </button>
            )}
            <button
              type="button"
              className="button secondary"
              onClick={onClose}
            >
              {t("common.close", "Close")}
            </button>
          </div>
        </div>
      )}
    </Dialog>
  );
}

export function BrowsePage() {
  const params = useSearchParams();
  const objectId = Number(params.get("object")) || null;
  const { session } = useApp();
  const [object, setObject] = useState<BrowseObject | null>(null);
  const [restorable, setRestorable] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [restoring, setRestoring] = useState<RestoreWhat | null>(null);
  const [empty, setEmpty] = useState(false);
  const [picking, setPicking] = useState(false);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [types, setTypes] = useState<Map<string, ItemType>>(new Map());
  const [when, setWhen] = useState<PointInTime>({ choice: "", custom: "" });
  const at = pointInTime(when);
  const [sortChoice, setSortChoice] = useState<string | null>(null);
  const [mode, setMode] = useState<"items" | "changes">("items");
  const [since, setSince] = useState("");
  const [query, setQuery] = useState("");
  const [folder, setFolder] = useState<string | null>(null);
  const [showDeleted, setShowDeleted] = useState(false);
  const [page, setPage] = useState<ItemPage | null>(null);
  const [limit, setLimit] = useState(PAGE);
  const [changes, setChanges] = useState<Change[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [open, setOpen] = useState<{
    item: BrowseItem | Change;
    version: number | null;
    compare: number | null;
  } | null>(null);

  useEffect(() => {
    api.get<Snapshot[]>("/browse/snapshots").then((s) => {
      setSnapshots(s);
      if (s[1]) setSince(s[1].at);
    });
    api
      .get<ModuleInfo[]>("/modules")
      .then((ms) => {
        setTypes(
          new Map(
            ms.flatMap((m) =>
              m.item_types.map((it) => [`${m.id}:${it.id}`, it] as const),
            ),
          ),
        );
        setRestorable(new Set(ms.filter((m) => m.restore).map((m) => m.id)));
      });
  }, []);

  useEffect(() => {
    if (!objectId) return;
    let stale = false;
    api.get<BrowseObject>(`/browse/objects/${objectId}`).then(
      (o) => !stale && setObject(o),
      () => !stale && setObject(null),
    );
    return () => {
      stale = true;
    };
  }, [objectId]);
  const typeOf = useCallback(
    (id: string) => types.get(`${object?.module_id}:${id}`),
    [types, object],
  );
  const typeLabel = useCallback(
    (id: string) => typeOf(id)?.label ?? id,
    [typeOf],
  );

  // Open the first area with items when none is chosen.
  useEffect(() => {
    if (objectId) return;
    api.get<ObjectPage>("/browse/objects?backed_up=true&limit=1").then((r) => {
      const first = r.objects[0];
      if (first) navigate(`/browse?object=${first.id}`, { replace: true });
      else setEmpty(true);
    });
  }, [objectId]);

  const q = useDebounced(query.trim());

  useEffect(() => {
    setFolder(null);
    setQuery("");
    setSortChoice(null);
    setLimit(PAGE);
  }, [objectId]);

  // A selection belongs to what is shown: start again when that changes.
  useEffect(() => setSelected(new Set()), [objectId, at, q, folder, showDeleted]);

  // Newest first, by each item's own date (mail: received, events: start…).
  const sort = sortChoice ?? "-date";
  const isMailbox = [...types].some(
    ([key, type]) => key.startsWith(`${object?.module_id}:`) && type.media_type === "message/rfc822",
  );
  const changeSort = (s: string) => {
    setSortChoice(s);
    setLimit(PAGE);
  };

  useEffect(() => {
    if (!objectId || mode !== "items") return;
    const p = new URLSearchParams({ limit: String(limit), sort });
    if (at) p.set("at", at);
    if (q) p.set("q", q);
    if (folder !== null) p.set("path", folder);
    if (showDeleted) p.set("include_deleted", "true");
    let stale = false;
    setLoadError(null);
    api.get<ItemPage>(`/browse/objects/${objectId}/items?${p}`).then(
      (r) => !stale && setPage(r),
      (e: Error) => !stale && setLoadError(e.message),
    );
    return () => {
      stale = true;
    };
  }, [objectId, at, q, folder, showDeleted, limit, mode, sort]);

  useEffect(() => {
    if (!objectId || mode !== "changes" || !since) return;
    setChanges(null);
    setLoadError(null);
    const p = new URLSearchParams({ since });
    if (at) p.set("until", at);
    let stale = false;
    api.get<Change[]>(`/browse/objects/${objectId}/changes?${p}`).then(
      (r) => !stale && setChanges(r),
      (e: Error) => !stale && setLoadError(e.message),
    );
    return () => {
      stale = true;
    };
  }, [objectId, mode, since, at]);

  const exporter = useExportDownload(); // before the early return: hooks run on every render

  if (empty) {
    return (
      <>
        <PageHeader title={t("nav.browse", "Browse backups")} />
        <p className="card">
          {tx("browse.empty", "Nothing has been backed up yet. <link>Run a backup job</link> first.", {
            link: (c) => <Link to="/jobs">{c}</Link>,
          })}
        </p>
      </>
    );
  }

  // One column per metadata field of the types on this page; Type only when they differ.
  const pageTypes = [...new Set(page?.items.map((i) => i.item_type) ?? [])];
  const metaColumns: ItemColumn[] = [];
  for (const type of pageTypes)
    for (const c of typeOf(type)?.columns ?? [])
      if (!metaColumns.some((m) => m.key === c.key)) metaColumns.push(c);
  const showType = pageTypes.length > 1;
  // Files (e.g. OneDrive) always show their folders, even if there is one;
  // elsewhere a single path (an Entra category, say) would say nothing.
  const files = pageTypes.some((p) => {
    const media = typeOf(p)?.media_type;
    return !!media && media !== "application/json" && media !== "message/rfc822";
  });
  const paths = page ? Object.keys(page.paths) : [];
  const hasFolders = paths.length > 1 || (files && paths.some((p) => p !== ""));
  const showFolder = hasFolders && folder === null;
  const allMail = pageTypes.length > 0 && pageTypes.every((p) => typeOf(p)?.media_type === "message/rfc822");
  // A folder, a search or a selection with items that download as a file
  // (events and tasks: .ics, contacts: .vcf, messages: a ZIP of .eml files).
  const exportFormats =
    !!page && page.total > 0 && (folder !== null || !!q || selected.size > 0)
      ? EXPORT_FORMATS.filter((f) => pageTypes.some((p) => typeOf(p)?.exports?.includes(f)))
      : [];
  const olderSnapshots = snapshots.filter((s) => !at || s.at < at);

  // Restore: picked messages, or everything shown (this folder, this search).
  const canRestore =
    !!object && restorable.has(object.module_id) && hasRole(session, "operator", "restore_operator");
  const shownIds = page?.items.map((i) => i.item_id) ?? [];
  const shownSelected = shownIds.filter((id) => selected.has(id)).length;
  const toggle = (id: number, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  const toggleShown = (on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      for (const id of shownIds) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  const restoreWhat = (): RestoreWhat | null => {
    if (!object) return null;
    const base = { object_id: object.id, at: at || null };
    const asOf = (what: string) =>
      t("restore.what.asOf", "{what}, as of {time}", {
        what,
        time: at ? fmt(at) : t("restore.latest", "the latest backup"),
      });
    if (selected.size)
      return {
        scope: { ...base, item_ids: [...selected] },
        summary: asOf(
          t("restore.what.selected", "{n, plural, one {# selected item} other {# selected items}}", {
            n: selected.size,
          }),
        ),
      };
    const where = folder === null ? null : folder || t("browse.folders.top", "(top)");
    let what =
      where !== null && q
        ? t("restore.what.folderSearch", "Items in {folder} matching “{q}”", { folder: where, q })
        : where !== null
          ? t("restore.what.folder", "Everything in {folder}", { folder: where })
          : q
            ? t("restore.what.search", "Items matching “{q}”", { q })
            : object?.module_id === "onedrive"
              ? t("restore.what.allDrive", "The whole OneDrive")
              : t("restore.what.all", "The whole mailbox");
    if (showDeleted)
      what = t("restore.what.withDeleted", "{what}, including deleted items", { what });
    return {
      scope: { ...base, path: folder, subfolders: false, q, include_deleted: showDeleted },
      summary: asOf(what),
    };
  };

  return (
    <>
      <PageHeader title={t("nav.browse", "Browse backups")}>
        {t("browse.intro", "Everything that was backed up, as it was at the end of any backup run.")}
      </PageHeader>
      <div className="browse">
        {/* When Browse is narrow the picker opens in a dialog, so the content stays on top. */}
        <Dialog
          open={picking}
          title={t("browse.findArea", "Find a mailbox or area")}
          onClose={() => setPicking(false)}
        >
          {picking && <AreaPicker
              current={objectId}
              onPicked={() => setPicking(false)}
              label={t("common.search", "Search")}
              autoFocus
            />}
        </Dialog>
        <nav className="card browse-areas" aria-label={t("browse.areas", "Backed-up areas")}>
          <AreaPicker current={objectId} />
        </nav>

        <section
          className="card stack-sm browse-main"
          aria-labelledby="area-heading"
        >
          <div className="card-head">
            <div className="area-title">
              <h2 id="area-heading">
                <span data-source="server">{object?.display_name ?? "…"}</span>
                {object && objectDetail(object) && objectDetail(object) !== object.display_name && (
                  <span className="muted area-detail" data-source="server">
                    {objectDetail(object)}
                  </span>
                )}
              </h2>
              <button
                type="button"
                className="button secondary small browse-area-select"
                aria-describedby="area-heading"
                onClick={() => setPicking(true)}
              >
                {t("browse.changeArea", "Change…")}
              </button>
            </div>
            <div className="segmented" role="group" aria-label={t("browse.view", "View")}>
              <button
                type="button"
                aria-pressed={mode === "items"}
                onClick={() => setMode("items")}
              >
                {t("browse.items", "Items")}
              </button>
              <button
                type="button"
                aria-pressed={mode === "changes"}
                disabled={snapshots.length < 2}
                title={
                  snapshots.length < 2
                    ? t("browse.changes.needsTwo", "Needs at least two backup runs")
                    : undefined
                }
                onClick={() => setMode("changes")}
              >
                {t("browse.changes", "Changes")}
              </button>
            </div>
          </div>

          <div className="browse-controls">
            <PointInTimePicker
              label={mode === "changes" ? t("browse.upTo", "Up to") : t("browse.asOf", "As of")}
              value={when}
              snapshots={snapshots}
              onChange={(v) => {
                setWhen(v);
                setLimit(PAGE);
              }}
            />
            {mode === "changes" ? (
              <div className="field">
                <label htmlFor="since">{t("browse.since", "Since")}</label>
                <select
                  id="since"
                  value={since}
                  onChange={(e) => setSince(e.target.value)}
                >
                  {olderSnapshots.map((s) => (
                    <option key={s.run_id} value={s.at}>
                      {fmtRun(s.at)}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div className="field">
                <label htmlFor="q">
                  {isMailbox
                    ? t("browse.searchMail", "Search subjects and senders")
                    : t("common.search", "Search")}
                </label>
                <input
                  id="q"
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  autoComplete="off"
                />
              </div>
            )}
          </div>

          {loadError && (
            <p className="notice warn" role="alert">
              {loadError}
            </p>
          )}
          {mode === "items" && page && (
            <>
              <div className={hasFolders ? "browse-items with-folders" : "browse-items"}>
              {hasFolders && (
                <FolderTree
                  paths={page.paths}
                  current={folder}
                  onSelect={(p) => {
                    setFolder(p);
                    setLimit(PAGE);
                  }}
                />
              )}
              <div className="stack-sm browse-list">
              <span className="checkbox">
                <input
                  id="deleted"
                  type="checkbox"
                  checked={showDeleted}
                  onChange={(e) => setShowDeleted(e.target.checked)}
                />
                <label htmlFor="deleted">{t("browse.includeDeleted", "Include deleted items")}</label>
              </span>
              <div className="browse-actions">
                <p className="muted" role="status">
                  {t("browse.count", "{n, plural, one {# item} other {# items}}", { n: page.total })}
                  {selected.size > 0 &&
                    ` · ${t("browse.selected", "{n, number} selected", { n: selected.size })}`}
                </p>
                {(canRestore || exportFormats.length > 0) && page.total > 0 && (
                  <div className="actions">
                    {exportFormats.map((format) => (
                      <button
                        key={format}
                        type="button"
                        className="button secondary small"
                        disabled={exporter.busy}
                        onClick={() => {
                          const what = restoreWhat();
                          if (what) void exporter.run(what.scope, format);
                        }}
                      >
                        {format === "zip"
                          ? selected.size
                            ? t("browse.downloadSelectedZip", "Download selected as ZIP")
                            : t("browse.downloadShownZip", "Download as ZIP")
                          : format === "eml"
                          ? selected.size
                            ? t("browse.downloadSelectedEml", "Download selected as .eml files (ZIP)")
                            : t("browse.downloadShownEml", "Download as .eml files (ZIP)")
                          : selected.size
                            ? t("browse.downloadSelectedAs", "Download selected as .{format}", { format })
                            : t("browse.downloadShownAs", "Download as .{format}", { format })}
                      </button>
                    ))}
                    {selected.size > 0 && (
                      <button type="button" className="button secondary small" onClick={() => setSelected(new Set())}>
                        {t("browse.clearSelection", "Clear selection")}
                      </button>
                    )}
                    {canRestore && (
                      <button
                        type="button"
                        className="button primary small"
                        onClick={() => setRestoring(restoreWhat())}
                      >
                        {selected.size
                          ? t("browse.restoreSelected", "Restore selected…")
                          : folder !== null || q
                            ? t("browse.restoreShown", "Restore these {n, number}…", { n: page.total })
                            : object?.module_id === "onedrive"
                              ? t("browse.restoreAllDrive", "Restore OneDrive…")
                              : t("browse.restoreAll", "Restore mailbox…")}
                      </button>
                    )}
                  </div>
                )}
              </div>
              {page.items.length > 0 && (
                <div
                  className="table-wrap"
                  tabIndex={0}
                  role="region"
                  aria-labelledby="area-heading"
                >
                  <table className="items">
                    <thead>
                      <tr>
                        {canRestore && (
                          <th scope="col" className="select-cell">
                            <input
                              type="checkbox"
                              aria-label={t("browse.selectShown", "Select all shown")}
                              checked={shownSelected > 0 && shownSelected === shownIds.length}
                              ref={(el) => {
                                if (el) el.indeterminate = shownSelected > 0 && shownSelected < shownIds.length;
                              }}
                              onChange={(e) => toggleShown(e.target.checked)}
                            />
                          </th>
                        )}
                        <SortHeader
                          label={allMail ? t("browse.col.subject", "Subject") : t("common.name", "Name")}
                          sortKey="name"
                          sort={sort}
                          onSort={changeSort}
                        />
                        {showFolder && <th scope="col">{t("browse.col.folder", "Folder")}</th>}
                        {showType && <th scope="col">{t("browse.col.type", "Type")}</th>}
                        {metaColumns.map((c) => (
                          <SortHeader
                            key={c.key}
                            label={columnLabel(c)}
                            sortKey={c.key}
                            sort={sort}
                            newestFirst={c.format === "datetime"}
                            onSort={changeSort}
                          />
                        ))}
                        <th scope="col">{t("browse.col.backedUp", "Backed up")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((i) => (
                        <tr key={i.item_id} className={selected.has(i.item_id) ? "selected" : undefined}>
                          {canRestore && (
                            <td className="select-cell">
                              <input
                                type="checkbox"
                                aria-label={t("browse.select", "Select “{name}”", { name: i.name })}
                                checked={selected.has(i.item_id)}
                                onChange={(e) => toggle(i.item_id, e.target.checked)}
                              />
                            </td>
                          )}
                          <th scope="row">
                            <button
                              type="button"
                              className="link-button"
                              onClick={() =>
                                setOpen({
                                  item: i,
                                  version: i.version_id,
                                  compare: null,
                                })
                              }
                            >
                              {i.name}
                            </button>
                            {i.deleted && (
                              <span className="badge danger">{t("browse.deleted", "Deleted")}</span>
                            )}
                          </th>
                          {showFolder && <td>{i.path || t("browse.folders.top", "(top)")}</td>}
                          {showType && <td>{typeLabel(i.item_type)}</td>}
                          {metaColumns.map((c) => (
                            <td key={c.key} className={c.format === "datetime" ? "nowrap" : undefined}>
                              {typeOf(i.item_type)?.columns.some((x) => x.key === c.key) && (
                                <MetaCell value={i.metadata[c.key]} column={c} />
                              )}
                            </td>
                          ))}
                          <td className="nowrap">{fmt(i.valid_from)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {page.items.length < page.total && (
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setLimit(limit + PAGE)}
                >
                  {t("browse.more", "Show more")}
                </button>
              )}
              </div>
              </div>
            </>
          )}

          {mode === "changes" &&
            (changes === null ? (
              !loadError && <p className="muted">{t("common.loading", "Loading…")}</p>
            ) : changes.length === 0 ? (
              <p className="muted">{t("browse.changes.none", "No changes in this period.")}</p>
            ) : (
              <div
                className="table-wrap"
                tabIndex={0}
                role="region"
                aria-labelledby="area-heading"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">{t("common.name", "Name")}</th>
                      <th scope="col">{t("browse.col.change", "Change")}</th>
                      <th scope="col">{t("browse.col.type", "Type")}</th>
                      <th scope="col">{t("browse.col.seen", "Seen")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {changes.map((c) => (
                      <tr key={c.item_id}>
                        <th scope="row">
                          <button
                            type="button"
                            className="link-button"
                            onClick={() =>
                              setOpen({
                                item: c,
                                version:
                                  c.change === "deleted"
                                    ? c.previous_version_id
                                    : c.version_id,
                                compare:
                                  c.change === "changed"
                                    ? c.previous_version_id
                                    : null,
                              })
                            }
                          >
                            {c.name}
                          </button>
                        </th>
                        <td>
                          <span
                            className={`badge ${c.change === "new" ? "ok" : c.change === "deleted" ? "danger" : "warn"}`}
                          >
                            {c.change === "new"
                              ? t("browse.change.added", "Added")
                              : c.change === "deleted"
                                ? t("browse.deleted", "Deleted")
                                : t("browse.change.changed", "Changed")}
                          </span>
                        </td>
                        <td>{typeLabel(c.item_type)}</td>
                        <td className="nowrap">{fmt(c.at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
        </section>
      </div>
      {object && (
        <RestoreDialog
          object={object}
          what={restoring}
          onClose={() => setRestoring(null)}
          onStarted={() => {
            setRestoring(null);
            setSelected(new Set());
          }}
        />
      )}
      <ItemDialog
        objectId={object?.id ?? null}
        item={open?.item ?? null}
        initialVersion={open?.version ?? null}
        compareTo={open?.compare ?? null}
        typeLabel={typeLabel}
        typeOf={typeOf}
        onClose={() => setOpen(null)}
      />
    </>
  );
}
