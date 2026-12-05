/**
 * The tasks indicator in the header: a bell with a count of running and
 * waiting tasks (backups, restores, retention…), opening a panel with their
 * progress and the last few that finished.
 *
 * The panel is a native `popover` (light dismiss, Escape, focus return come
 * with it). It is polled every few seconds while something runs, rarely
 * otherwise, and not at all while the tab is hidden.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { locale, t } from "../i18n";
import { type JobRun, api } from "../lib/api";
import { Link } from "../lib/router";
import { progressHeadline, waitingText } from "../pages/JobParts";

const ACTIVE_POLL = 4000;
const IDLE_POLL = 30000;
const RECENT = 5;
const REFRESH_EVENT = "tasks:refresh";

/** Ask the indicator to check now, e.g. right after a run was started. */
export function refreshTasks(): void {
  window.dispatchEvent(new Event(REFRESH_EVENT));
}

const isActive = (r: JobRun) => r.status === "running" || r.status === "queued";

/** A run's name for people: its job, or what kind of task it is. */
export function runTitle(r: JobRun): string {
  switch (r.kind) {
    case "backup":
      return r.job_name ?? t("tasks.deletedJob", "Backup (job deleted)");
    case "restore":
      return r.stats.target
        ? t("tasks.restoreInto", "Restore into {mailbox}", { mailbox: r.stats.target })
        : t("tasks.restore", "Restore");
    case "export":
      return t("tasks.export", "Export");
    case "retention":
      return t("run.retentionLabel", "Retention: {repository}", {
        repository: String((r.stats as Record<string, unknown>).repository ?? ""),
      });
    case "check":
      return t("tasks.check", "Repository check");
    default:
      return r.kind;
  }
}

const when = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" });

function statusText(r: JobRun): string {
  switch (r.status) {
    case "success":
      return t("tasks.status.success", "Succeeded");
    case "warning":
      return t("tasks.status.warning", "Finished with warnings");
    case "failed":
      return t("tasks.status.failed", "Failed");
    case "cancelled":
      return t("tasks.status.cancelled", "Stopped");
    default:
      return "";
  }
}

function BellIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
      <path
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M6 8a6 6 0 1 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0"
      />
    </svg>
  );
}

function ActiveTask({ run }: { run: JobRun }) {
  const p = run.progress;
  const waiting = waitingText(p, run.status, run.stop_requested);
  return (
    <li className="task">
      <Link to={`/jobs?run=${run.id}`} className="task-title">
        {runTitle(run)}
      </Link>
      <span className="muted task-line">{waiting ?? progressHeadline(p)}</span>
      {run.status === "running" && (
        <progress
          max={100}
          {...(p.percent != null ? { value: p.percent } : {})}
          aria-label={
            p.percent != null
              ? t("progress.percent", "{p, number, percent} done", { p: p.percent / 100 })
              : t("tenant.step.running", "In progress")
          }
        />
      )}
    </li>
  );
}

function RecentTask({ run }: { run: JobRun }) {
  const at = run.finished_at ?? run.queued_at;
  return (
    <li className="task">
      <Link to={`/jobs?run=${run.id}`} className="task-title">
        {runTitle(run)}
      </Link>
      <span className="muted task-line">
        <span className={`status-dot ${run.status}`} aria-hidden="true" />
        {statusText(run)} · <time dateTime={at}>{when.format(new Date(at))}</time>
      </span>
    </li>
  );
}

/** Header button and panel listing running and recent tasks. */
export function TasksIndicator() {
  const panelId = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [runs, setRuns] = useState<JobRun[] | null>(null);

  const load = useCallback(async () => {
    if (document.hidden) return;
    setRuns(await api.get<JobRun[]>(`/runs?limit=${RECENT + 10}`));
  }, []);

  const active = (runs ?? []).filter(isActive);
  const recent = (runs ?? []).filter((r) => !isActive(r)).slice(0, RECENT);
  const busy = active.length > 0;

  useEffect(() => {
    load().catch(() => {});
    const id = setInterval(() => load().catch(() => {}), busy ? ACTIVE_POLL : IDLE_POLL);
    const now = () => load().catch(() => {});
    window.addEventListener(REFRESH_EVENT, now);
    document.addEventListener("visibilitychange", now);
    return () => {
      clearInterval(id);
      window.removeEventListener(REFRESH_EVENT, now);
      document.removeEventListener("visibilitychange", now);
    };
  }, [busy, load]);

  // Place the panel under the button (works with the popover polyfill too),
  // and refresh when it opens.
  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    const onToggle = (e: Event) => {
      if ((e as ToggleEvent).newState !== "open") return;
      const b = buttonRef.current?.getBoundingClientRect();
      if (b) {
        // Under the button, right-aligned with it, but never off screen.
        const vw = document.documentElement.clientWidth;
        const right = Math.min(Math.max(8, vw - b.right), vw - panel.offsetWidth - 8);
        panel.style.top = `${b.bottom + 8}px`;
        panel.style.right = `${Math.max(8, right)}px`;
      }
      load().catch(() => {});
    };
    panel.addEventListener("toggle", onToggle);
    return () => panel.removeEventListener("toggle", onToggle);
  }, [load]);

  const label = busy
    ? t("tasks.buttonBusy", "Tasks: {n, plural, one {# running} other {# running}}", { n: active.length })
    : t("tasks.button", "Tasks");

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className={`tasks-button${busy ? " busy" : ""}`}
        aria-label={label}
        title={label}
        {...({ popovertarget: panelId } as object)}
      >
        <BellIcon />
        {busy && (
          <span className="tasks-count" aria-hidden="true">
            {active.length}
          </span>
        )}
      </button>
      <div
        ref={panelRef}
        id={panelId}
        className="tasks-panel"
        role="dialog"
        aria-label={t("tasks.title", "Tasks")}
        {...({ popover: "auto" } as object)}
        // Following a link closes the panel.
        onClick={(e) => {
          if ((e.target as Element).closest("a")) panelRef.current?.hidePopover?.();
        }}
      >
        <h2>{t("tasks.running", "Running")}</h2>
        {active.length ? (
          <ul>
            {active.map((r) => (
              <ActiveTask key={r.id} run={r} />
            ))}
          </ul>
        ) : (
          <p className="muted">{t("tasks.none", "Nothing is running.")}</p>
        )}
        {recent.length > 0 && (
          <>
            <h2>{t("tasks.recent", "Recently finished")}</h2>
            <ul>
              {recent.map((r) => (
                <RecentTask key={r.id} run={r} />
              ))}
            </ul>
          </>
        )}
        <p className="tasks-more">
          <Link to="/jobs">{t("tasks.all", "All backup jobs and runs")}</Link>
        </p>
      </div>
    </>
  );
}
