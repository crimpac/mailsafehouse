import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Dialog } from "../components/Dialog";
import { Field, FormError } from "../components/Field";
import { useToast } from "../components/Toasts";
import {
  api,
  ApiError,
  type BackupJob,
  type JobInput,
  type JobRun,
  type ModuleInfo,
  type RepositoryInfo,
  type RunStatus,
  permissionDrift,
  type SystemInfo,
  type TenantSetup,
} from "../lib/api";
import { hasRole, useApp } from "../lib/app";
import { formatBytes } from "../lib/download";
import { Link, navigate, useSearchParams } from "../lib/router";
import { refreshTasks, runTitle } from "../components/Tasks";
import { RestoreFacts, restoreChanges } from "./RestoreParts";
import {
  describeCron,
  fromCron,
  type ScheduleForm,
  toCron,
} from "../lib/schedule";
import {
  RunProgressView,
  rulesFromScope,
  type Scope,
  ScopePicker,
  scopeFromRules,
  StopRunButton,
} from "./JobParts";
import { PageHeader } from "./Shell";
import { nounFor } from "../lib/nouns";
import { list, locale, t, tx } from "../i18n";

const when = new Intl.DateTimeFormat(locale(), {
  dateStyle: "medium",
  timeStyle: "short",
});
const fmt = (iso: string | null) => (iso ? when.format(new Date(iso)) : "—");

const STATUS: Record<RunStatus, [string, string]> = {
  queued: [t("run.status.queued", "Queued"), "info"],
  running: [t("run.status.running", "Running"), "info"],
  success: [t("run.status.success", "Succeeded"), "ok"],
  warning: [t("run.status.warning", "Warnings"), "warn"],
  failed: [t("run.status.failed", "Failed"), "danger"],
  cancelled: [t("run.status.cancelled", "Stopped"), "warn"],
};
const numFmt = new Intl.NumberFormat(locale());
const num = (v: number | null | undefined) => numFmt.format(v ?? 0);

function StatusBadge({ status }: { status: RunStatus }) {
  const [label, tone] = STATUS[status];
  return <span className={`badge ${tone}`}>{label}</span>;
}

function duration(run: JobRun): string {
  if (!run.started_at) return "—";
  const end = run.finished_at ? new Date(run.finished_at) : new Date();
  const s = Math.max(
    0,
    Math.round((end.getTime() - new Date(run.started_at).getTime()) / 1000),
  );
  return s < 60
    ? t("duration.seconds", "{s} s", { s })
    : t("duration.minutes", "{m} min {s} s", { m: Math.floor(s / 60), s: s % 60 });
}

function changes(run: JobRun): string {
  if (run.kind === "restore") return restoreChanges(run);
  if (run.kind === "retention") {
    const st = run.stats as Record<string, number | undefined>;
    if (run.status === "running") return "—";
    const parts = [
      st.versions_removed
        ? t("run.retention.removed", "{n, plural, one {# version removed} other {# versions removed}}", {
            n: st.versions_removed,
          })
        : "",
      st.bytes_freed ? t("run.retention.freed", "{size} freed", { size: formatBytes(st.bytes_freed) }) : "",
    ].filter(Boolean);
    return parts.length ? list(parts) : t("run.retention.nothing", "Nothing expired");
  }
  const tot = run.stats.totals;
  if (!tot) return "—";
  const parts = [
    tot.new ? t("run.changes.new", "{n, number} new", { n: tot.new }) : "",
    tot.changed ? t("run.changes.changed", "{n, number} changed", { n: tot.changed }) : "",
    tot.deleted ? t("run.changes.deleted", "{n, number} deleted", { n: tot.deleted }) : "",
  ].filter(Boolean);
  return parts.length ? list(parts) : t("run.changes.none", "No changes");
}

interface Choices {
  repos: RepositoryInfo[];
  modules: ModuleInfo[];
}

function JobForm({
  job,
  choices,
  tz,
  onSaved,
  onCancel,
}: {
  job: BackupJob | null;
  choices: Choices;
  tz: string;
  onSaved: (j: BackupJob) => void;
  onCancel: () => void;
}) {
  const turnedOff = choices.modules.filter((m) => !m.enabled && !job?.modules.includes(m.id));
  const enabledModules = choices.modules.filter(
    (m) => m.enabled || job?.modules.includes(m.id),
  );
  const [name, setName] = useState(
    job?.name ?? (choices.modules.length ? t("jobs.defaultName", "Nightly backup") : ""),
  );
  const [repo, setRepo] = useState(
    job?.repository_id ?? choices.repos[0]?.id ?? 0,
  );
  const moved = !!job && repo !== job.repository_id;
  const [mods, setMods] = useState<string[]>(
    job?.modules ?? enabledModules.map((m) => m.id),
  );
  const [enabled, setEnabled] = useState(job?.enabled ?? true);
  const [scopes, setScopes] = useState<Record<string, Scope>>(() =>
    Object.fromEntries(
      choices.modules.map((m) => [
        m.id,
        scopeFromRules(job?.selection?.[m.id]),
      ]),
    ),
  );
  const [sched, setSched] = useState<ScheduleForm>(
    fromCron(job?.schedule ?? "0 22 * * *"),
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!mods.length) {
      setError(t("jobs.form.noModules", "Choose at least one module."));
      return;
    }
    const empty = mods.find(
      (m) => scopes[m]?.mode === "only" && !scopes[m].ids.length,
    );
    if (empty) {
      const m = choices.modules.find((x) => x.id === empty);
      setError(
        t("jobs.form.emptyScope", "Choose at least one of the {objects} for {module}.", {
          objects: nounFor(empty, m?.object_noun).plural,
          module: m?.display_name ?? empty,
        }),
      );
      return;
    }
    const body: JobInput = {
      name,
      enabled,
      schedule: toCron(sched),
      repository_id: repo,
      modules: mods,
      selection: Object.fromEntries(
        mods
          .map(
            (m) =>
              [
                m,
                rulesFromScope(scopes[m] ?? { mode: "all", ids: [] }),
              ] as const,
          )
          .filter(([, r]) => Object.keys(r).length),
      ),
    };
    setBusy(true);
    setError(null);
    try {
      onSaved(
        job
          ? await api.put<BackupJob>(`/jobs/${job.id}`, body)
          : await api.post<BackupJob>("/jobs", body),
      );
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : t("common.saveFailed", "Could not save."),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="stack-sm" onSubmit={submit}>
      <Field
        label={t("common.name", "Name")}
        required
        maxLength={128}
        error={t("common.nameRequired", "Enter a name.")}
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <fieldset>
        <legend className="label">{t("jobs.form.what", "What to back up")}</legend>
        {enabledModules.length === 0 && (
          <p className="hint">
            {tx("jobs.form.noEnabled", "No modules are enabled. <link>Enable a module</link> first.", {
              link: (c) => <Link to="/modules">{c}</Link>,
            })}
          </p>
        )}
        {enabledModules.length > 0 && turnedOff.length > 0 && (
          <p className="hint">
            {tx(
              "jobs.form.notEnabled",
              "Not turned on yet: {names}. Turn modules on in <link>Modules</link>.",
              { names: list(turnedOff.map((m) => m.display_name)), link: (c) => <Link to="/modules">{c}</Link> },
            )}
          </p>
        )}
        {enabledModules.map((m) => (
          <span className="checkbox" key={m.id}>
            <input
              id={`mod-${m.id}`}
              type="checkbox"
              checked={mods.includes(m.id)}
              onChange={(e) =>
                setMods(
                  e.target.checked
                    ? [...mods, m.id]
                    : mods.filter((x) => x !== m.id),
                )
              }
            />
            <label htmlFor={`mod-${m.id}`}>{m.display_name}</label>
          </span>
        ))}
      </fieldset>
      {enabledModules
        .filter((m) => mods.includes(m.id))
        .map((m) => (
          <ScopePicker
            key={m.id}
            module={m}
            scope={scopes[m.id] ?? { mode: "all", ids: [] }}
            onChange={(s) => setScopes({ ...scopes, [m.id]: s })}
          />
        ))}
      <div className="field">
        <label htmlFor="job-repo">{t("jobs.form.repository", "Repository")}</label>
        <select
          id="job-repo"
          value={repo}
          onChange={(e) => setRepo(Number(e.target.value))}
          aria-describedby={moved ? "job-repo-moved" : undefined}
          required
        >
          {choices.repos.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>
        {moved && (
          <p className="hint" id="job-repo-moved">
            {t(
              "jobs.form.repositoryMoved",
              "The next run copies every current item into this repository, which takes about as long as a first backup. Earlier backups stay where they are.",
            )}
          </p>
        )}
      </div>
      <div className="grid-2">
        <div className="field">
          <label htmlFor="job-sched">{t("jobs.schedule", "Schedule")}</label>
          <select
            id="job-sched"
            value={sched.kind}
            onChange={(e) =>
              setSched({
                ...sched,
                kind: e.target.value as ScheduleForm["kind"],
                cron: toCron(sched),
              })
            }
          >
            <option value="daily">{t("jobs.form.daily", "Once a day")}</option>
            <option value="hourly">{t("jobs.form.hourly", "Every few hours")}</option>
            <option value="custom">{t("jobs.form.custom", "Custom (cron)")}</option>
          </select>
        </div>
        {sched.kind === "daily" && (
          <Field
            label={t("jobs.form.at", "At")}
            hint={t("jobs.form.serverTime", "Server time ({tz})", { tz })}
            type="time"
            required
            value={sched.time}
            onChange={(e) => setSched({ ...sched, time: e.target.value })}
          />
        )}
        {sched.kind === "hourly" && (
          <div className="field">
            <label htmlFor="job-hours">{t("jobs.form.every", "Every")}</label>
            <select
              id="job-hours"
              value={sched.hours}
              onChange={(e) =>
                setSched({ ...sched, hours: Number(e.target.value) })
              }
            >
              {[1, 2, 3, 4, 6, 8, 12].map((h) => (
                <option key={h} value={h}>
                  {t("jobs.form.hours", "{h, plural, one {hour} other {# hours}}", { h })}
                </option>
              ))}
            </select>
          </div>
        )}
        {sched.kind === "custom" && (
          <Field
            label={t("jobs.form.cron", "Cron expression")}
            hint={tx(
              "jobs.form.cron.hint",
              "Minute hour day month weekday, server time ({tz}). For example <code>30 1 * * 1-5</code>",
              { tz, code: (c) => <code>{c}</code> },
            )}
            required
            spellCheck={false}
            autoComplete="off"
            pattern="\S+(\s+\S+){4}"
            error={t("jobs.form.cron.error", "Use five fields, for example 30 1 * * 1-5")}
            value={sched.cron}
            onChange={(e) => setSched({ ...sched, cron: e.target.value })}
          />
        )}
      </div>
      <span className="checkbox">
        <input
          id="job-enabled"
          type="checkbox"
          checked={enabled}
          onChange={(e) => setEnabled(e.target.checked)}
        />
        <label htmlFor="job-enabled">{t("jobs.form.enabled", "Run on schedule")}</label>
      </span>
      <FormError message={error} />
      <div className="actions">
        <button type="button" className="button secondary" onClick={onCancel}>
          {t("common.cancel", "Cancel")}
        </button>
        <button type="submit" className="button primary" disabled={busy}>
          {busy
            ? t("common.saving", "Saving…")
            : job
              ? t("jobs.form.save", "Save job")
              : t("jobs.form.create", "Create job")}
        </button>
      </div>
    </form>
  );
}

function RunDetails({
  run,
  jobName,
  canStop,
  onStopped,
  onClose,
}: {
  run: JobRun | null;
  jobName: string;
  canStop: boolean;
  onStopped: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog
      open={!!run}
      title={t("run.details.title", "Run {id}: {job}", { id: run?.id ?? "", job: jobName })}
      onClose={onClose}
      closedBy="any"
      wide
    >
      {run && (
        <div className="stack-sm">
          <dl className="facts">
            <dt>{t("run.result", "Result")}</dt>
            <dd>
              <StatusBadge status={run.status} />
            </dd>
            <dt>{t("run.started", "Started")}</dt>
            <dd>
              {t("run.startedBy", "{time} by {user}", { time: fmt(run.started_at), user: run.requested_by })}
            </dd>
            <dt>{t("run.duration", "Duration")}</dt>
            <dd>{duration(run)}</dd>
            {run.error && (
              <>
                <dt>{run.status === "cancelled" ? t("run.note", "Note") : t("common.error", "Error")}</dt>
                <dd>{run.error}</dd>
              </>
            )}
          </dl>
          {run.status !== "queued" && (
            <p>
              <a
                className="button secondary small"
                href={`/api/v1/runs/${run.id}/log`}
                download={`run-${run.id}.log`}
              >
                {run.status === "running"
                  ? t("run.downloadLogSoFar", "Download the log so far")
                  : t("run.downloadLog", "Download log")}
              </a>
            </p>
          )}
          {run.kind === "restore" && <RestoreFacts run={run} />}
          {(run.status === "running" || run.status === "queued") && (
            <>
              <RunProgressView
                progress={run.progress ?? {}}
                status={run.status}
                stopping={run.stop_requested}
              />
              {canStop && <StopRunButton run={run} onStopped={onStopped} />}
            </>
          )}
          {!!run.stats.objects?.length && (
            <div
              className="table-wrap"
              tabIndex={0}
              role="region"
              aria-label={t("run.objects", "Objects in this run")}
            >
              <table>
                <thead>
                  <tr>
                    <th scope="col">{t("run.col.object", "Object")}</th>
                    <th scope="col">{t("run.col.new", "New")}</th>
                    <th scope="col">{t("run.col.changed", "Changed")}</th>
                    <th scope="col">{t("run.col.deleted", "Deleted")}</th>
                    <th scope="col">{t("run.col.unchanged", "Unchanged")}</th>
                    <th scope="col">{t("run.col.stored", "Stored")}</th>
                  </tr>
                </thead>
                <tbody>
                  {run.stats.objects.map((o, i) => (
                    <tr key={i}>
                      <th scope="row">
                        {o.object ?? o.module}
                        {o.error && (
                          <span className="error-text block">{o.error}</span>
                        )}
                        {!o.error && !!o.copies_missing && (
                          <span className="warn-text block">
                            {t(
                              "run.copiesMissing",
                              "{n, plural, one {# item has} other {# items have}} no restore copy yet, so {n, plural, one {it} other {they}} can't be restored into Microsoft 365 from here. The next backup tries again.",
                              { n: o.copies_missing },
                            )}
                          </span>
                        )}
                      </th>
                      <td>{num(o.new)}</td>
                      <td>{num(o.changed)}</td>
                      <td>{num(o.deleted)}</td>
                      <td>{num(o.unchanged)}</td>
                      <td>{formatBytes(o.bytes ?? 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Dialog>
  );
}

export function JobsPage() {
  const { session } = useApp();
  const toast = useToast();
  const operator = hasRole(session, "operator");
  const admin = hasRole(session);
  const [jobs, setJobs] = useState<BackupJob[] | null>(null);
  const [runs, setRuns] = useState<JobRun[]>([]);
  const [choices, setChoices] = useState<Choices | null>(null);
  const [tz, setTz] = useState("UTC");
  const [editing, setEditing] = useState<BackupJob | "new" | null>(null);
  const [deleting, setDeleting] = useState<BackupJob | null>(null);
  const [shown, setShown] = useState<JobRun | null>(null);
  const [watchUntil, setWatchUntil] = useState(0);
  const [needsGrant, setNeedsGrant] = useState(false);

  const load = useCallback(async () => {
    const [j, r] = await Promise.all([
      api.get<BackupJob[]>("/jobs"),
      api.get<JobRun[]>("/runs?limit=25"),
    ]);
    setJobs(j);
    setRuns(r);
  }, []);

  useEffect(() => {
    load().catch(() => setJobs([]));
    Promise.all([
      api.get<RepositoryInfo[]>("/repositories"),
      api.get<ModuleInfo[]>("/modules"),
    ]).then(
      ([repos, modules]) => setChoices({ repos, modules }),
      () => setChoices({ repos: [], modules: [] }),
    );
    api.get<SystemInfo>("/system").then((s) => setTz(s.timezone));
    if (admin)
      api.get<TenantSetup>("/setup/tenant").then(
        (setup) =>
          setNeedsGrant(permissionDrift(setup).some((d) => d.missing.length > 0)),
        () => {},
      );
  }, [load, admin]);

  // Open a run named in the address (from the header's task list).
  const runParam = useSearchParams().get("run");
  useEffect(() => {
    if (!runParam) return;
    api.get<JobRun>(`/runs/${encodeURIComponent(runParam)}`).then(setShown, () => {});
  }, [runParam]);
  const closeRun = () => {
    setShown(null);
    if (runParam) navigate("/jobs", { replace: true });
  };

  // Keep an open run's details current while it is polled.
  useEffect(() => {
    setShown((s) => (s ? (runs.find((r) => r.id === s.id) ?? s) : s));
  }, [runs]);

  // Refresh while something runs (or was just queued), less often otherwise.
  const active =
    runs.some((r) => r.status === "running" || r.status === "queued") ||
    Date.now() < watchUntil;
  useEffect(() => {
    const id = setInterval(() => load().catch(() => {}), active ? 3000 : 30000);
    return () => clearInterval(id);
  }, [active, load]);

  const runNow = async (job: BackupJob) => {
    try {
      await api.post(`/jobs/${job.id}/run`);
      toast(t("jobs.queued", "{job} queued.", { job: job.name }));
      setWatchUntil(Date.now() + 60_000);
      refreshTasks();
    } catch (err) {
      toast(
        err instanceof ApiError ? err.message : t("jobs.runFailed", "Could not start the job."),
        "error",
      );
    }
  };

  const remove = async () => {
    if (!deleting) return;
    try {
      await api.del(`/jobs/${deleting.id}`);
      toast(t("jobs.deleted", "{job} deleted. Its backups are kept.", { job: deleting.name }));
      setDeleting(null);
      load();
    } catch (err) {
      toast(
        err instanceof ApiError ? err.message : t("jobs.deleteFailed", "Could not delete the job."),
        "error",
      );
    }
  };

  const jobName = (id: number | null) =>
    jobs?.find((j) => j.id === id)?.name ?? t("jobs.deletedJob", "Deleted job");
  const runLabel = (r: JobRun) =>
    r.kind === "backup" ? (r.job_name ?? jobName(r.job_id)) : runTitle(r);
  const repoName = (id: number) =>
    choices?.repos.find((r) => r.id === id)?.name ?? `#${id}`;
  const moduleName = (id: string) =>
    choices?.modules.find((m) => m.id === id)?.display_name ?? id;
  const noRepo = choices && choices.repos.length === 0;

  return (
    <>
      <PageHeader title={t("nav.jobs", "Jobs")}>
        {t(
          "jobs.intro",
          "A job backs up the chosen modules into a repository on a schedule. Only new and changed items are stored each time.",
        )}
      </PageHeader>

      {noRepo && (
        <p className="card">
          {admin
            ? tx("jobs.noRepo.admin", "Backups need somewhere to go. <link>Set up backup storage</link> first.", {
                link: (c) => <Link to="/settings/storage">{c}</Link>,
              })
            : t("jobs.noRepo", "Backups need somewhere to go. Ask an administrator to set up backup storage first.")}
        </p>
      )}

      {needsGrant && (
        <p className="notice warn" role="status">
          {tx(
            "jobs.needsGrant",
            "<strong>Backups will fail until permissions are granted.</strong> The enabled modules need Microsoft Graph permissions the Backup app does not have yet. <link>Update permissions</link> (a Global Administrator signs in once).",
            { strong: (c) => <strong>{c}</strong>, link: (c) => <Link to="/setup/tenant">{c}</Link> },
          )}
        </p>
      )}

      {runs.some((r) => r.status === "running" || r.status === "queued") && (
        <section className="card stack-sm" aria-labelledby="now-heading">
          <h2 id="now-heading">{t("jobs.runningNow", "Running now")}</h2>
          {runs
            .filter((r) => r.status === "running" || r.status === "queued")
            .map((r) => (
              <div key={r.id} className="now-run">
                <div className="card-head">
                  <h3>{runLabel(r)}</h3>
                  <span className="muted">
                    {r.started_at
                      ? t("jobs.startedBy", "started {time} by {user}", { time: fmt(r.started_at), user: r.requested_by })
                      : t("jobs.queuedBy", "queued by {user}", { user: r.requested_by })}
                  </span>
                  {operator && (
                    <StopRunButton
                      run={r}
                      onStopped={() => load().catch(() => {})}
                    />
                  )}
                </div>
                <RunProgressView
                  progress={r.progress ?? {}}
                  status={r.status}
                  stopping={r.stop_requested}
                />
              </div>
            ))}
        </section>
      )}

      <section className="card" aria-labelledby="jobs-heading">
        <div className="card-head">
          <h2 id="jobs-heading">{t("jobs.title", "Jobs")}</h2>
          {operator && !noRepo && (
            <button
              type="button"
              className="button primary"
              onClick={() => setEditing("new")}
            >
              {t("jobs.new", "New job")}
            </button>
          )}
        </div>
        {jobs === null ? (
          <p className="muted">{t("common.loading", "Loading…")}</p>
        ) : jobs.length === 0 ? (
          <p className="muted">{t("jobs.none", "No backup jobs yet.")}</p>
        ) : (
          <div
            className="table-wrap"
            tabIndex={0}
            role="region"
            aria-labelledby="jobs-heading"
          >
            <table className="row-cards">
              <thead>
                <tr>
                  <th scope="col">{t("common.name", "Name")}</th>
                  <th scope="col">{t("jobs.col.modules", "Backs up")}</th>
                  <th scope="col">{t("jobs.schedule", "Schedule")}</th>
                  <th scope="col">{t("jobs.col.lastRun", "Last run")}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t("common.actions", "Actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => (
                  <tr key={j.id}>
                    <th scope="row">
                      {j.name}
                      <span className="muted block">
                        {t("jobs.toRepo", "to {repository}", { repository: repoName(j.repository_id) })}
                      </span>
                    </th>
                    <td data-label={t("jobs.col.modules", "Backs up")}>{list(j.modules.map(moduleName))}</td>
                    <td data-label={t("jobs.schedule", "Schedule")}>
                      {describeCron(j.schedule)}
                      <span className="muted block">
                        {j.enabled
                          ? t("jobs.next", "Next: {time}", { time: fmt(j.next_run_at) })
                          : t("jobs.paused", "Paused")}
                      </span>
                    </td>
                    <td data-label={t("jobs.col.lastRun", "Last run")}>
                      {j.last_run ? (
                        <button
                          type="button"
                          className="link-button run-link"
                          onClick={() => setShown(j.last_run)}
                        >
                          <StatusBadge status={j.last_run.status} />
                          <span className="muted block">
                            {fmt(j.last_run.started_at ?? j.last_run.queued_at)}
                          </span>
                        </button>
                      ) : (
                        <span className="muted">{t("jobs.never", "Never")}</span>
                      )}
                    </td>
                    <td className="row-actions">
                      {operator && (
                        <>
                          <button
                            type="button"
                            className="button primary small"
                            onClick={() => runNow(j)}
                          >
                            {t("jobs.runNow", "Run now")}
                            <span className="visually-hidden"> {j.name}</span>
                          </button>
                          <button
                            type="button"
                            className="button secondary small"
                            onClick={() => setEditing(j)}
                          >
                            {t("common.edit", "Edit")}
                            <span className="visually-hidden"> {j.name}</span>
                          </button>
                        </>
                      )}
                      {admin && (
                        <button
                          type="button"
                          className="button secondary small"
                          onClick={() => setDeleting(j)}
                        >
                          {t("common.delete", "Delete")}
                          <span className="visually-hidden"> {j.name}</span>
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

      {runs.length > 0 && (
        <section className="card" aria-labelledby="runs-heading">
          <h2 id="runs-heading">{t("jobs.recentRuns", "Recent runs")}</h2>
          <div
            className="table-wrap"
            tabIndex={0}
            role="region"
            aria-labelledby="runs-heading"
          >
            <table className="row-cards">
              <thead>
                <tr>
                  <th scope="col">{t("run.col.job", "Job")}</th>
                  <th scope="col">{t("run.result", "Result")}</th>
                  <th scope="col">{t("run.started", "Started")}</th>
                  <th scope="col">{t("run.duration", "Duration")}</th>
                  <th scope="col">{t("run.col.changes", "Changes")}</th>
                  <th scope="col">
                    <span className="visually-hidden">{t("run.details", "Details")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id}>
                    <th scope="row">{runLabel(r)}</th>
                    <td data-label={t("run.result", "Result")}>
                      <StatusBadge status={r.status} />
                    </td>
                    <td data-label={t("run.started", "Started")}>
                      {fmt(r.started_at ?? r.queued_at)}
                      <span className="muted block">{t("run.by", "by {user}", { user: r.requested_by })}</span>
                    </td>
                    <td data-label={t("run.duration", "Duration")}>{duration(r)}</td>
                    <td data-label={t("run.col.changes", "Changes")}>
                      {r.error ? (
                        <span className="error-text">{r.error}</span>
                      ) : (
                        changes(r)
                      )}
                    </td>
                    <td className="row-actions">
                      <button
                        type="button"
                        className="button secondary small"
                        onClick={() => setShown(r)}
                      >
                        {t("run.details", "Details")}
                        <span className="visually-hidden">
                          {" "}
                          {runLabel(r)}, {fmt(r.started_at ?? r.queued_at)}
                        </span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <Dialog
        open={editing !== null}
        title={editing === "new" ? t("jobs.newTitle", "New backup job") : t("jobs.editTitle", "Edit backup job")}
        onClose={() => setEditing(null)}
      >
        {editing !== null && choices && (
          <JobForm
            job={editing === "new" ? null : editing}
            choices={choices}
            tz={tz}
            onCancel={() => setEditing(null)}
            onSaved={(j) => {
              toast(t("jobs.saved", "{job} saved.", { job: j.name }));
              setEditing(null);
              load();
            }}
          />
        )}
      </Dialog>

      <Dialog
        open={!!deleting}
        title={t("jobs.delete.title", "Delete backup job?")}
        onClose={() => setDeleting(null)}
      >
        <p>
          {tx(
            "jobs.delete.body",
            "<strong>{job}</strong> will stop running. Backups it already made are kept and can still be restored.",
            { job: deleting?.name ?? "", strong: (c) => <strong>{c}</strong> },
          )}
        </p>
        <div className="actions">
          <button
            type="button"
            className="button secondary"
            onClick={() => setDeleting(null)}
            autoFocus
          >
            {t("common.cancel", "Cancel")}
          </button>
          <button type="button" className="button danger" onClick={remove}>
            {t("jobs.delete.button", "Delete job")}
          </button>
        </div>
      </Dialog>

      <RunDetails
        run={shown}
        jobName={shown ? runLabel(shown) : ""}
        canStop={operator || (shown?.kind === "restore" && hasRole(session, "restore_operator"))}
        onStopped={() => load().catch(() => {})}
        onClose={closeRun}
      />
    </>
  );
}
