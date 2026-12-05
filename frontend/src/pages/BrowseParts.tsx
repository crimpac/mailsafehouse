import { useId } from "react";
import { locale, t } from "../i18n";
import type { Snapshot } from "../lib/api";

const numFmt = new Intl.NumberFormat(locale());
const runFmt = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "medium" });

/* ---- folder tree --------------------------------------------------------- */

interface FolderNode {
  name: string;
  path: string;
  /** Items in this folder itself (not its subfolders). */
  count: number;
  children: FolderNode[];
}

// Standard mail folders first, in Outlook's order; the rest alphabetically.
const WELL_KNOWN = ["Inbox", "Drafts", "Sent Items", "Deleted Items", "Archive", "Junk Email", "Outbox"];

function sortNodes(nodes: FolderNode[]): FolderNode[] {
  const rank = (n: FolderNode) => {
    const i = WELL_KNOWN.indexOf(n.name);
    return i < 0 ? WELL_KNOWN.length : i;
  };
  nodes.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name, locale()));
  for (const n of nodes) sortNodes(n.children);
  return nodes;
}

/** Build a tree from folder paths ("Inbox/Projects") and their item counts. */
export function folderTree(paths: Record<string, number>): FolderNode[] {
  const roots: FolderNode[] = [];
  const byPath = new Map<string, FolderNode>();
  const node = (path: string): FolderNode => {
    const found = byPath.get(path);
    if (found) return found;
    const cut = path.lastIndexOf("/");
    const made: FolderNode = { name: path.slice(cut + 1), path, count: 0, children: [] };
    byPath.set(path, made);
    (cut < 0 ? roots : node(path.slice(0, cut)).children).push(made);
    return made;
  };
  for (const [path, n] of Object.entries(paths)) node(path).count += n;
  return sortNodes(roots);
}

/** Folders of a mailbox (or any object with paths), with "All folders" on top. */
export function FolderTree({
  paths,
  current,
  onSelect,
}: {
  paths: Record<string, number>;
  current: string | null;
  onSelect: (path: string | null) => void;
}) {
  const total = Object.values(paths).reduce((a, b) => a + b, 0);
  const item = (n: FolderNode) => (
    <li key={n.path}>
      <button type="button" aria-current={current === n.path ? "true" : undefined} onClick={() => onSelect(n.path)}>
        {/* Folder names come from the mailbox, in its own language. */}
        <span>{n.name || t("browse.folders.top", "(top)")}</span>
        {n.count > 0 && <span className="count">{numFmt.format(n.count)}</span>}
      </button>
      {n.children.length > 0 && <ul>{n.children.map(item)}</ul>}
    </li>
  );
  return (
    <nav className="folder-tree" aria-label={t("browse.folders", "Folders")}>
      <ul>
        <li>
          <button type="button" aria-current={current === null ? "true" : undefined} onClick={() => onSelect(null)}>
            <span>{t("browse.folders.allFolders", "All folders")}</span>
            <span className="count">{numFmt.format(total)}</span>
          </button>
        </li>
        {folderTree(paths).map(item)}
      </ul>
    </nav>
  );
}

/* ---- sortable column header ---------------------------------------------- */

/**
 * A column header that sorts the list. `sort` is a key, with a leading "-"
 * for descending. Dates start newest first; other columns A to Z.
 */
export function SortHeader({
  label,
  sortKey,
  sort,
  newestFirst = false,
  onSort,
}: {
  label: string;
  sortKey: string;
  sort: string;
  newestFirst?: boolean;
  onSort: (sort: string) => void;
}) {
  // "date" sorts by each item's own date: shown on the date columns.
  const key = newestFirst && sort.replace(/^-/, "") === "date" ? "date" : sortKey;
  const active = sort.replace(/^-/, "") === key;
  const desc = sort.startsWith("-");
  const next = active ? (desc ? key : `-${key}`) : newestFirst ? `-${key}` : key;
  return (
    <th scope="col" aria-sort={active ? (desc ? "descending" : "ascending") : undefined}>
      <button type="button" className="sort-button" onClick={() => onSort(next)}>
        {label}
        <span className="sort-arrow" aria-hidden="true">
          {active ? (desc ? "↓" : "↑") : "↕"}
        </span>
      </button>
    </th>
  );
}

/* ---- point in time ------------------------------------------------------- */

export interface PointInTime {
  /** "" (latest), a snapshot time, or "custom". */
  choice: string;
  /** The `datetime-local` value when choice is "custom". */
  custom: string;
}

/** The instant to browse at ("" for the latest backup). */
export function pointInTime(p: PointInTime): string {
  if (p.choice !== "custom") return p.choice;
  const d = new Date(p.custom);
  return p.custom && !Number.isNaN(d.getTime()) ? d.toISOString() : "";
}

/**
 * Choose what to browse: the latest backup, one backup run, or any date and
 * time (shown as the last backup made before it).
 */
export function PointInTimePicker({
  label,
  value,
  snapshots,
  onChange,
}: {
  label: string;
  value: PointInTime;
  snapshots: Snapshot[];
  onChange: (v: PointInTime) => void;
}) {
  const id = useId();
  const at = pointInTime(value);
  // Snapshots arrive newest first.
  const shown = at ? snapshots.find((s) => new Date(s.at) <= new Date(at)) : snapshots[0];
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value.choice} onChange={(e) => onChange({ ...value, choice: e.target.value })}>
        <option value="">{t("browse.latest", "Latest backup")}</option>
        <option value="custom">{t("browse.pickTime", "Choose a date and time…")}</option>
        {snapshots.map((s) => (
          <option key={s.run_id} value={s.at}>
            {runFmt.format(new Date(s.at))}
          </option>
        ))}
      </select>
      {value.choice === "custom" && (
        <input
          type="datetime-local"
          aria-label={t("browse.pickTime.input", "Date and time")}
          value={value.custom}
          onChange={(e) => onChange({ ...value, custom: e.target.value })}
        />
      )}
      <span className="hint" role="status">
        {shown
          ? t("browse.showing", "Showing the backup of {time}.", { time: runFmt.format(new Date(shown.at)) })
          : value.choice === "custom" && !value.custom
            ? t("browse.pickTime.hint", "Enter a date and time.")
            : t("browse.noBackupBefore", "No backup was made before this time.")}
      </span>
    </div>
  );
}
