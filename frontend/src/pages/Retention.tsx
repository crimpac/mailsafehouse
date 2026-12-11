import { type FormEvent, useCallback, useEffect, useState } from "react";
import { Dialog } from "../components/Dialog";
import { Field, FormError } from "../components/Field";
import { useToast } from "../components/Toasts";
import { locale, t, tx } from "../i18n";
import {
  api,
  ApiError,
  type BrowseObject,
  type Housekeeping,
  type JobRun,
  type ObjectPage,
  type RepositoryInfo,
  type RetentionPreview,
} from "../lib/api";
import { formatBytes } from "../lib/download";
import { Link } from "../lib/router";
import { useDebounced } from "./AreaPicker";
import { PageHeader } from "./Shell";

const when = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" });
const day = new Intl.DateTimeFormat(locale(), { dateStyle: "medium" });
const HOLDS_PAGE = 50;
const hourFmt = new Intl.DateTimeFormat(locale(), { hour: "numeric", minute: "2-digit" });

const PRESETS: { value: string; label: string; short: string; days: number | null }[] = [
  { value: "forever", label: t("retention.forever", "Forever"), short: t("retention.forever", "Forever"), days: null },
  { value: "365", label: t("retention.1y", "1 year"), short: t("retention.1y", "1 year"), days: 365 },
  { value: "1095", label: t("retention.3y", "3 years"), short: t("retention.3y", "3 years"), days: 1095 },
  {
    value: "2557",
    label: t("retention.7y.long", "7 years (common for legal and compliance)"),
    short: t("retention.7y", "7 years"),
    days: 2557,
  },
];

function presetOf(days: number | null): string {
  return PRESETS.find((p) => p.days === days)?.value ?? "custom";
}

function describe(days: number | null): string {
  const p = PRESETS.find((x) => x.days === (days || null));
  return p ? p.short : t("retention.days", "{n, plural, one {# day} other {# days}}", { n: days ?? 0 });
}

function lastRun(runs: JobRun[], repo: string): JobRun | undefined {
  return runs.find((r) => r.kind === "retention" && (r.stats as Record<string, unknown>).repository === repo);
}

function runSummary(run: JobRun): string {
  const st = run.stats as Record<string, number | undefined>;
  if (run.status === "running") return t("retention.run.running", "Running now…");
  if (run.error) return run.error;
  if (!st.versions_removed && !st.bytes_freed) return t("retention.run.nothing", "nothing expired");
  return t("retention.run.summary", "{versions, plural, one {# version removed} other {# versions removed}}, {size} freed", {
    versions: st.versions_removed ?? 0,
    size: formatBytes(st.bytes_freed ?? 0),
  });
}

/** One repository's policy: preset, preview of what would go, save, run now. */
function RepositoryRetention({
  repo,
  last,
  onSaved,
}: {
  repo: RepositoryInfo;
  last?: JobRun;
  onSaved: () => void;
}) {
  const toast = useToast();
  const [preset, setPreset] = useState(presetOf(repo.keep_days));
  const [custom, setCustom] = useState(String(repo.keep_days ?? 30));
  const [preview, setPreview] = useState<RetentionPreview | null>(null);
  // The setting the preview is for, so an older answer never describes a newer choice.
  const [previewFor, setPreviewFor] = useState<number | null | undefined>(undefined);
  const [understood, setUnderstood] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const days =
    preset === "custom"
      ? Number(custom) || null
      : (PRESETS.find((p) => p.value === preset)?.days ?? null);
  const changed = days !== repo.keep_days;
  const customInvalid =
    preset === "custom" && (!days || days < 1 || days > 36500);

  useEffect(() => {
    setUnderstood(false);
    setPreview(null);
    setPreviewFor(undefined);
    if (customInvalid) return;
    let stale = false;
    const id = setTimeout(() => {
      const q = days ? `?keep_days=${days}` : "";
      api.get<RetentionPreview>(`/repositories/${repo.id}/retention/preview${q}`).then(
        (p) => {
          if (stale) return;
          setPreview(p);
          setPreviewFor(days);
        },
        () => !stale && setPreviewFor(days), // no preview; saving still needs the confirmation
      );
    }, 250);
    return () => {
      stale = true;
      clearTimeout(id);
    };
  }, [repo.id, days, customInvalid]);

  const removes = !!preview && preview.versions > 0;
  // A shorter period deletes older backups, today or later: always confirmed.
  const shortens = changed && days !== null && (repo.keep_days === null || days < repo.keep_days);
  const previewPending = changed && previewFor !== days;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (customInvalid) return;
    setBusy(true);
    setError(null);
    try {
      await api.put(`/repositories/${repo.id}/retention`, { keep_days: days, confirm: shortens && understood });
      toast(t("retention.saved", "Retention for {name}: {period}.", { name: repo.name, period: describe(days) }));
      onSaved();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : t("retention.saveFailed", "Could not save the policy."),
      );
    } finally {
      setBusy(false);
    }
  };

  const runNow = async () => {
    try {
      await api.post(`/repositories/${repo.id}/retention/run`);
      toast(t("retention.queued", "Retention queued. It waits if a backup is writing to this repository."));
    } catch (err) {
      toast(
        err instanceof ApiError ? err.message : t("retention.startFailed", "Could not start retention."),
        "error",
      );
    }
  };

  const selectId = `ret-${repo.id}`;
  return (
    <section className="card stack-sm" aria-labelledby={`${selectId}-h`}>
      <div className="card-head">
        <h2 id={`${selectId}-h`}>{repo.name}</h2>
        <span className="muted">{t("retention.now", "Now: {period}", { period: describe(repo.keep_days) })}</span>
      </div>
      <form className="stack-sm" onSubmit={submit}>
        <div className="grid-2">
          <div className="field">
            <label htmlFor={selectId}>{t("retention.keepFor", "Keep restore points for")}</label>
            <select
              id={selectId}
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
            >
              {PRESETS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
              <option value="custom">{t("retention.custom", "Custom…")}</option>
            </select>
          </div>
          {preset === "custom" && (
            <Field
              label={t("retention.daysLabel", "Days")}
              type="number"
              min={1}
              max={36500}
              required
              error={t("retention.daysError", "Enter 1 to 36,500 days.")}
              value={custom}
              onChange={(e) => setCustom(e.target.value)}
            />
          )}
        </div>
        <p className="hint">
          {t(
            "retention.explain",
            "Every backup in this period can be restored exactly. Anything still in Microsoft 365 is always kept, however old; older versions, and items deleted from Microsoft 365, are removed once they fall outside the period. Objects on hold are never removed.",
          )}
        </p>
        {preview && !customInvalid && (
          <p className={removes ? "notice warn" : "muted"} aria-live="polite">
            {!days
              ? t("retention.preview.forever", "Nothing is ever removed.")
              : removes
                ? preview.items
                  ? t(
                      "retention.preview.removesItems",
                      "With this setting the next retention run removes {versions, plural, one {# version} other {# versions}} ({items, plural, one {# item entirely} other {# items entirely}}), up to {size}, from before {date}.",
                      {
                        versions: preview.versions,
                        items: preview.items,
                        size: formatBytes(preview.size),
                        date: day.format(new Date(preview.cutoff!)),
                      },
                    )
                  : t(
                      "retention.preview.removes",
                      "With this setting the next retention run removes {versions, plural, one {# version} other {# versions}}, up to {size}, from before {date}.",
                      {
                        versions: preview.versions,
                        size: formatBytes(preview.size),
                        date: day.format(new Date(preview.cutoff!)),
                      },
                    )
                : t("retention.preview.nothing", "Nothing is old enough to be removed yet (the period starts {date}).", {
                    date: day.format(new Date(preview.cutoff!)),
                  })}{" "}
            {preview.held_objects > 0 &&
              t("retention.preview.held", "{n, plural, one {# object is} other {# objects are}} on hold.", { n: preview.held_objects })}
          </p>
        )}
        {shortens && (
          <span className="checkbox">
            <input
              id={`${selectId}-ok`}
              type="checkbox"
              checked={understood}
              onChange={(e) => setUnderstood(e.target.checked)}
            />
            <label htmlFor={`${selectId}-ok`}>
              {removes
                ? t("retention.understand", "I understand these backups will be deleted permanently.")
                : t(
                    "retention.understandLater",
                    "I understand backups older than this will be deleted permanently from now on.",
                  )}
            </label>
          </span>
        )}
        <FormError message={error} />
        <div className="actions">
          {repo.keep_days && (
            <button type="button" className="button secondary" onClick={runNow}>
              {t("retention.runNow", "Run retention now")}
            </button>
          )}
          <button
            type="submit"
            className="button primary"
            disabled={
              busy || !changed || customInvalid || previewPending || (shortens && !understood)
            }
          >
            {busy ? t("common.saving", "Saving…") : t("common.save", "Save")}
          </button>
        </div>
      </form>
      <p className="muted">
        {last
          ? t("retention.last", "Last retention run: {when}: {summary}", {
              when: when.format(new Date(last.started_at ?? last.queued_at)),
              summary: runSummary(last),
            })
          : t("retention.lastNever", "Last retention run: never")}
      </p>
    </section>
  );
}

function HoldDialog({
  target,
  onClose,
  onDone,
}: {
  target: BrowseObject | null;
  onClose: () => void;
  onDone: () => void;
}) {
  const toast = useToast();
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setReason("");
    setError(null);
  }, [target]);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!target) return;
    try {
      await api.put(`/objects/${target.id}/hold`, { hold: true, reason });
      toast(t("retention.hold.placed", "{name} is on hold.", { name: target.display_name }));
      onDone();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : t("retention.hold.placeFailed", "Could not place the hold."),
      );
    }
  };
  return (
    <Dialog
      open={!!target}
      title={t("retention.hold.title", "Place {name} on hold", { name: target?.display_name ?? "" })}
      onClose={onClose}
    >
      <form className="stack-sm" onSubmit={submit}>
        <p>
          {target?.kind === "mailbox"
            ? t("retention.hold.explainMailbox", "Retention never removes anything backed up for this mailbox while the hold is in place.")
            : t("retention.hold.explain", "Retention never removes anything backed up for this object while the hold is in place.")}
        </p>
        <Field
          label={t("retention.hold.reason", "Reason")}
          hint={t("retention.hold.reason.hint", "E.g. a legal matter or a departed employee. Shown to other admins and kept in the audit log.")}
          required
          maxLength={500}
          error={t("retention.hold.reason.error", "Give a reason.")}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
        <FormError message={error} />
        <div className="actions">
          <button type="button" className="button secondary" onClick={onClose}>
            {t("common.cancel", "Cancel")}
          </button>
          <button type="submit" className="button primary">
            {t("retention.hold.place", "Place hold")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function Holds() {
  const toast = useToast();
  const [page, setPage] = useState<ObjectPage | null>(null);
  const [held, setHeld] = useState(0);
  const [q, setQ] = useState("");
  const needle = useDebounced(q.trim());
  const [limit, setLimit] = useState(HOLDS_PAGE);
  const [target, setTarget] = useState<BrowseObject | null>(null);
  useEffect(() => setLimit(HOLDS_PAGE), [needle]);
  // Objects on hold first, then the rest; the server searches and pages.
  const load = useCallback(() => {
    const p = new URLSearchParams({ hold_first: "true", limit: String(limit) });
    if (needle) p.set("q", needle);
    api
      .get<ObjectPage>(`/browse/objects?${p}`)
      .then(setPage, () => setPage({ total: 0, objects: [] }));
    api
      .get<ObjectPage>("/browse/objects?hold=true&limit=1")
      .then((r) => setHeld(r.total), () => {});
  }, [needle, limit]);
  useEffect(load, [load]);
  const objects = page?.objects ?? null;

  const release = async (o: BrowseObject) => {
    try {
      await api.put(`/objects/${o.id}/hold`, { hold: false });
      toast(t("retention.hold.released", "Hold on {name} released.", { name: o.display_name }));
      load();
    } catch (err) {
      toast(
        err instanceof ApiError ? err.message : t("retention.hold.releaseFailed", "Could not release the hold."),
        "error",
      );
    }
  };

  const shown = objects ?? [];

  return (
    <section className="card stack-sm" aria-labelledby="holds-h">
      <div className="card-head">
        <h2 id="holds-h">{t("retention.holds", "Holds")}</h2>
        <span className="muted">{held ? t("retention.holds.count", "{n} on hold", { n: held }) : t("common.none", "None")}</span>
      </div>
      <p className="hint">
        {t(
          "retention.holds.explain",
          "A hold keeps every backup of a mailbox (or other object) regardless of retention, e.g. for a legal matter or a departed employee. Objects appear here after their first backup.",
        )}
      </p>
      <input
        type="search"
        aria-label={t("retention.holds.search", "Search objects")}
        placeholder={t("common.search", "Search")}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      {objects === null ? (
        <p className="muted">{t("common.loading", "Loading…")}</p>
      ) : (
        <div
          className="table-wrap"
          tabIndex={0}
          role="region"
          aria-labelledby="holds-h"
        >
          <table className="row-cards">
            <thead>
              <tr>
                <th scope="col">{t("common.name", "Name")}</th>
                <th scope="col">{t("common.module", "Module")}</th>
                <th scope="col">{t("retention.holds.hold", "Hold")}</th>
                <th scope="col">
                  <span className="visually-hidden">{t("common.actions", "Actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {shown.map((o) => (
                <tr key={o.id}>
                  <th scope="row">
                    {o.display_name}
                    {o.gone && (
                      <span className="muted block">
                        {t("common.gone", "No longer in Microsoft 365")}
                      </span>
                    )}
                  </th>
                  <td data-label={t("common.module", "Module")}>{o.module_name}</td>
                  <td data-label={t("retention.holds.hold", "Hold")}>
                    {o.hold ? (
                      <>
                        <span className="badge warn">{t("retention.holds.onHold", "On hold")}</span>
                        <span className="muted block">
                          {t("retention.holds.by", "{reason} · {who}, {date}", {
                            reason: o.hold_reason,
                            who: o.hold_by,
                            date: o.hold_at ? day.format(new Date(o.hold_at)) : "",
                          })}
                        </span>
                      </>
                    ) : (
                      <span className="muted">{t("common.no", "No")}</span>
                    )}
                  </td>
                  <td className="row-actions">
                    {o.hold ? (
                      <button
                        type="button"
                        className="button secondary small"
                        onClick={() => release(o)}
                      >
                        {t("retention.hold.release", "Release")}
                        <span className="visually-hidden"> {o.display_name}</span>
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="button secondary small"
                        onClick={() => setTarget(o)}
                      >
                        {t("retention.hold.place", "Place hold")}
                        <span className="visually-hidden"> {o.display_name}</span>
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {page && page.objects.length < page.total && (
        <button
          type="button"
          className="button secondary small"
          onClick={() => setLimit(limit + HOLDS_PAGE)}
        >
          {t("browse.more", "Show more")}
        </button>
      )}
      <HoldDialog
        target={target}
        onClose={() => setTarget(null)}
        onDone={() => {
          setTarget(null);
          load();
        }}
      />
    </section>
  );
}

function Records() {
  const toast = useToast();
  const [cfg, setCfg] = useState<Housekeeping | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.get<Housekeeping>("/settings/housekeeping").then(setCfg);
  }, []);
  if (!cfg) return null;
  // A separate sentence, so no translation has to splice it into another.
  const years = (d: number) =>
    d % 365 < 3 && d >= 365
      ? " " + t("retention.aboutYears", "About {n, plural, one {# year} other {# years}}.", { n: Math.round(d / 365.25) })
      : "";
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      setCfg(await api.put<Housekeeping>("/settings/housekeeping", cfg));
      toast(t("common.saved", "Saved."));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.saveFailed", "Could not save."));
    }
  };
  return (
    <section className="card stack-sm" aria-labelledby="records-h">
      <h2 id="records-h">{t("retention.records", "Logs and schedule")}</h2>
      <form className="stack-sm" onSubmit={submit}>
        <div className="grid-2">
          <Field
            label={t("retention.auditDays", "Keep the audit log for (days)")}
            hint={
              t("retention.auditDays.hint", "Who signed in, viewed, downloaded or changed what. Six years is a common compliance choice.") +
              years(cfg.audit_log_days)
            }
            type="number"
            min={30}
            max={36500}
            value={cfg.audit_log_days}
            onChange={(e) =>
              setCfg({ ...cfg, audit_log_days: Number(e.target.value) })
            }
          />
          <Field
            label={t("retention.alertDays", "Keep alerts for (days)")}
            hint={
              <>
                {tx("retention.alertDays.hint", "The <link>Alerts</link> list.", {
                  link: (c) => <Link to="/alerts">{c}</Link>,
                })}
                {years(cfg.alert_days)}
              </>
            }
            type="number"
            min={7}
            max={36500}
            value={cfg.alert_days}
            onChange={(e) =>
              setCfg({ ...cfg, alert_days: Number(e.target.value) })
            }
          />
          <Field
            label={t("retention.runLogDays", "Keep job run logs for (days)")}
            hint={
              t(
                "retention.runLogDays.hint",
                "The detailed log each backup, restore and retention run keeps, for download from Jobs. The runs themselves are kept.",
              ) + years(cfg.run_log_days)
            }
            type="number"
            min={7}
            max={36500}
            value={cfg.run_log_days}
            onChange={(e) =>
              setCfg({ ...cfg, run_log_days: Number(e.target.value) })
            }
          />
          <div className="field">
            <label htmlFor="run-hour">{t("retention.runHour", "Run retention daily at")}</label>
            <span className="hint" id="run-hour-hint">
              {t("retention.runHour.hint", "Server time. If a backup is writing, retention waits and tries again every 30 minutes.")}
            </span>
            <select
              id="run-hour"
              aria-describedby="run-hour-hint"
              value={cfg.run_hour}
              onChange={(e) =>
                setCfg({ ...cfg, run_hour: Number(e.target.value) })
              }
            >
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>
                  {hourFmt.format(new Date(2000, 0, 1, h))}
                </option>
              ))}
            </select>
          </div>
        </div>
        <FormError message={error} />
        <div className="actions">
          <button type="submit" className="button primary">
            {t("common.save", "Save")}
          </button>
        </div>
      </form>
    </section>
  );
}

export function RetentionPage() {
  const [repos, setRepos] = useState<RepositoryInfo[] | null>(null);
  const [runs, setRuns] = useState<JobRun[]>([]);
  const load = useCallback(() => {
    api
      .get<RepositoryInfo[]>("/repositories")
      .then(setRepos, () => setRepos([]));
    api.get<JobRun[]>("/runs?limit=100").then(setRuns, () => {});
  }, []);
  useEffect(load, [load]);
  return (
    <>
      <PageHeader title={t("nav.retention", "Retention")}>
        {t(
          "retention.intro",
          "How long backups are kept. Retention is point in time: you can restore the tenant as it was at any backup within the period.",
        )}
      </PageHeader>
      {repos === null ? (
        <p className="muted">{t("common.loading", "Loading…")}</p>
      ) : repos.length === 0 ? (
        <p className="card">
          {tx("retention.noRepos", "No repositories yet. <link>Set up backup storage</link> first.", {
            link: (c) => <Link to="/settings/storage">{c}</Link>,
          })}
        </p>
      ) : (
        repos.map((r) => (
          <RepositoryRetention
            key={r.id}
            repo={r}
            last={lastRun(runs, r.name)}
            onSaved={load}
          />
        ))
      )}
      <Holds />
      <Records />
    </>
  );
}
