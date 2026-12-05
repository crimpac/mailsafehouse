import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { useToast } from "../components/Toasts";
import {
  api,
  ApiError,
  type JobRun,
  type ModuleInfo,
  type ObjectsResponse,
  type RunProgress,
  type SelectionRules,
} from "../lib/api";
import { formatBytes } from "../lib/download";
import { nounFor } from "../lib/nouns";
import { locale, t, tx } from "../i18n";

export type ScopeMode = "all" | "except" | "only";
export interface Scope {
  mode: ScopeMode;
  ids: string[];
}

export function scopeFromRules(rules: SelectionRules | undefined): Scope {
  if (rules && Array.isArray(rules.include))
    return { mode: "only", ids: rules.include };
  if (rules?.exclude?.length) return { mode: "except", ids: rules.exclude };
  return { mode: "all", ids: [] };
}

export function rulesFromScope(scope: Scope): SelectionRules {
  if (scope.mode === "only") return { include: scope.ids };
  if (scope.mode === "except" && scope.ids.length)
    return { exclude: scope.ids };
  return {};
}

const when = new Intl.DateTimeFormat(locale(), {
  dateStyle: "medium",
  timeStyle: "short",
});

/** Choose what of one module a job backs up: the entire organization, all but some, or only some. */
export function ScopePicker({
  module,
  scope,
  onChange,
}: {
  module: ModuleInfo;
  scope: Scope;
  onChange: (s: Scope) => void;
}) {
  const noun = nounFor(module.id, module.object_noun);
  const plural = noun.plural;
  const name = useId();
  const [data, setData] = useState<ObjectsResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");

  const load = useCallback(
    async (refresh: boolean) => {
      setBusy(true);
      setError(null);
      try {
        const res = await api.get<ObjectsResponse>(
          `/modules/${module.id}/objects${refresh ? "?refresh=true" : ""}`,
        );
        setData(res);
        return res;
      } catch (err) {
        setError(
          err instanceof ApiError
            ? err.message
            : t("scope.listFailed", "Could not list the {objects}.", { objects: plural }),
        );
        return null;
      } finally {
        setBusy(false);
      }
    },
    [module.id, plural],
  );

  // The list is only needed once a subset is chosen; discover if nothing is known yet.
  useEffect(() => {
    if (scope.mode === "all" || data) return;
    load(false).then((res) => {
      if (res && res.objects.length === 0) load(true);
    });
  }, [scope.mode, data, load]);

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const all = data?.objects ?? [];
    return needle
      ? all.filter((o) =>
          [
            o.display_name,
            String(o.metadata.mail ?? ""),
            String(o.metadata.upn ?? ""),
          ].some((v) => v.toLowerCase().includes(needle)),
        )
      : all;
  }, [data, q]);

  const known = new Set((data?.objects ?? []).map((o) => o.external_id));
  const missing = scope.ids.filter((id) => data && !known.has(id));
  const toggle = (id: string, on: boolean) =>
    onChange({
      ...scope,
      ids: on ? [...scope.ids, id] : scope.ids.filter((x) => x !== id),
    });

  return (
    <fieldset className="scope">
      <legend className="label">{module.display_name}</legend>
      <span className="radio">
        <input
          type="radio"
          id={`${name}-all`}
          name={name}
          checked={scope.mode === "all"}
          onChange={() => onChange({ mode: "all", ids: [] })}
        />
        <label htmlFor={`${name}-all`}>
          {tx(
            "scope.all",
            "Entire organization <muted>(all {objects}, including new ones)</muted>",
            { objects: plural, muted: (c) => <span className="muted">{c}</span> },
          )}
        </label>
      </span>
      <span className="radio">
        <input
          type="radio"
          id={`${name}-except`}
          name={name}
          checked={scope.mode === "except"}
          onChange={() => onChange({ mode: "except", ids: [] })}
        />
        <label htmlFor={`${name}-except`}>
          {t("scope.except", "Entire organization, except selected {objects}", { objects: plural })}
        </label>
      </span>
      <span className="radio">
        <input
          type="radio"
          id={`${name}-only`}
          name={name}
          checked={scope.mode === "only"}
          onChange={() => onChange({ mode: "only", ids: [] })}
        />
        <label htmlFor={`${name}-only`}>
          {tx("scope.only", "Only selected {objects} <muted>(new {objects} are not added)</muted>", {
            objects: plural,
            muted: (c) => <span className="muted">{c}</span>,
          })}
        </label>
      </span>

      {scope.mode !== "all" && (
        <div className="scope-list stack-sm">
          <div className="scope-tools">
            <input
              type="search"
              aria-label={t("scope.search", "Search {objects}", { objects: plural })}
              placeholder={t("scope.search", "Search {objects}", { objects: plural })}
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <button
              type="button"
              className="button secondary small"
              disabled={busy}
              onClick={() => load(true)}
            >
              {busy ? t("scope.looking", "Looking…") : t("scope.refresh", "Refresh list")}
            </button>
          </div>
          <p className="hint" aria-live="polite">
            {data
              ? scope.mode === "only"
                ? t("scope.countOnly", "Back up: {selected} of {total}", {
                    selected: num(scope.ids.length),
                    total: noun.count(data.objects.length),
                  })
                : t("scope.countExcept", "Leave out: {selected} of {total}", {
                    selected: num(scope.ids.length),
                    total: noun.count(data.objects.length),
                  })
              : t("common.loading", "Loading…")}
            {data?.discovered_at &&
              ` · ${t("scope.listFrom", "list from {time}", { time: when.format(new Date(data.discovered_at)) })}`}
          </p>
          {error && <p className="error-text">{error}</p>}
          {data && data.objects.length === 0 && !busy && !error && (
            <p className="muted">
              {t("scope.none", "No {objects} found. Check the module’s settings, or refresh.", { objects: plural })}
            </p>
          )}
          <ul className="scope-items" aria-label={plural}>
            {shown.map((o) => {
              const id = `${name}-${o.external_id}`;
              const detail = [
                o.metadata.mail,
                o.metadata.type && o.metadata.type !== "user"
                  ? o.metadata.type
                  : null,
              ]
                .filter(Boolean)
                .join(" · ");
              return (
                <li key={o.external_id} className="checkbox">
                  <input
                    id={id}
                    type="checkbox"
                    checked={scope.ids.includes(o.external_id)}
                    onChange={(e) => toggle(o.external_id, e.target.checked)}
                  />
                  <label htmlFor={id}>
                    {o.display_name}
                    {detail && <span className="muted"> {detail}</span>}
                  </label>
                </li>
              );
            })}
          </ul>
          {missing.length > 0 && (
            <p className="hint">
              {t("scope.missing", "{n, plural, one {# selected item is} other {# selected items are}} no longer in the tenant.", {
                n: missing.length,
              })}
            </p>
          )}
        </div>
      )}
    </fieldset>
  );
}

function fmtEta(seconds: number): string {
  if (seconds < 60) return t("eta.underMinute", "less than a minute");
  const m = Math.round(seconds / 60);
  if (m < 60) return t("eta.minutes", "{m} min", { m });
  return t("eta.hours", "{h} h {m} min", { h: Math.floor(m / 60), m: m % 60 });
}

const numFmt = new Intl.NumberFormat(locale());
const n = (v: number | null | undefined) => numFmt.format(v ?? 0);
const num = n;

/** One line saying what a run is doing, or null while it waits or starts. */
export function progressHeadline(p: RunProgress): string {
  const noun = nounFor(p.module, p.noun);
  const total = p.objects_total ?? 0;
  const module = p.module_name ?? "";
  const phaseText =
    p.phase === "discovering"
      ? t("progress.discovering", "Finding {objects} in {module}…", { objects: noun.plural, module })
      : p.phase === "estimating"
        ? t("progress.estimating", "Counting what to back up in {objects}…", { objects: noun.count(total) })
        : p.phase === "backing_up"
          ? p.objects_failed
            ? t("progress.backingUpFailed", "{module}: {done} of {objects} done, {failed} failed", {
                module,
                done: n(p.objects_done),
                objects: noun.count(total),
                failed: n(p.objects_failed),
              })
            : t("progress.backingUp", "{module}: {done} of {objects} done", {
                module,
                done: n(p.objects_done),
                objects: noun.count(total),
              })
          : p.phase === "restoring"
            ? t("progress.restoring", "Restoring into {mailbox}…", { mailbox: p.active?.[0]?.object ?? "" })
            : p.phase === "finishing"
              ? t("progress.finishing", "Finishing…")
              : p.phase === "stopping"
                ? t("progress.stopping", "Stopping: storing what was already read…")
                : t("progress.finished", "Finished");
  const inModule = p.phase === "discovering" || p.phase === "estimating" || p.phase === "backing_up";
  return inModule && p.modules_total && p.modules_total > 1
    ? t("progress.module", "Module {i} of {total}: {status}", {
        i: Math.min((p.modules_done ?? 0) + 1, p.modules_total),
        total: p.modules_total,
        status: phaseText,
      })
    : phaseText;
}

/** The status line of a run that is waiting, starting or stopping; null otherwise. */
export function waitingText(p: RunProgress, status: string, stopping = false): string | null {
  if (status === "queued") return t("progress.queued", "Waiting for a worker to pick it up…");
  if (!p.phase) return t("progress.starting", "Starting…");
  if (stopping && p.phase !== "stopping")
    return t("progress.stopRequested", "Stop requested; the worker will stop within a few seconds…");
  return null;
}

/** What a running (or just finished) run is doing, with a progress bar and an estimate of the time left. */
export function RunProgressView({
  progress,
  status,
  stopping = false,
}: {
  progress: RunProgress;
  status: string;
  stopping?: boolean;
}) {
  const p = progress;
  const waiting = waitingText(p, status, stopping);
  if (waiting) return <p className="muted">{waiting}</p>;
  const headline = progressHeadline(p);
  const stale =
    p.updated_at &&
    status === "running" &&
    Date.now() - new Date(p.updated_at).getTime() > 90_000;
  const facts = [
    p.items_expected
      ? t("progress.itemsOfAbout", "{done} of about {expected, plural, one {# item} other {# items}}", {
          done: n(p.items_done),
          expected: p.items_expected,
        })
      : p.items_done
        ? t("progress.items", "{n, plural, one {# item} other {# items}}", { n: p.items_done })
        : null,
    p.stored?.bytes ? t("progress.stored", "{size} stored", { size: formatBytes(p.stored.bytes) }) : null,
    p.items_per_minute ? t("progress.rate", "{n} items/min", { n: n(p.items_per_minute) }) : null,
    p.eta_seconds != null
      ? t("progress.eta", "about {time} left", { time: fmtEta(p.eta_seconds) })
      : p.phase === "backing_up"
        ? t("progress.etaPending", "estimating time left…")
        : null,
  ].filter(Boolean);
  return (
    <div className="run-progress stack-sm">
      <p>
        <strong>{headline}</strong>
      </p>
      {status === "running" && (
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
      {facts.length > 0 && <p className="muted">{facts.join(" · ")}</p>}
      {!!p.active?.length && (
        <ul className="active-list">
          {p.active.map((a) => (
            <li key={a.object}>
              <strong>{a.object}</strong>
              {a.message && <> · {a.message}</>}
              {a.unit === "items" && (
                <span className="muted">
                  {" "}
                  ·{" "}
                  {a.total
                    ? t("progress.activeItemsOf", "{done} of {total, plural, one {# item} other {# items}}", {
                        done: n(a.done),
                        total: a.total,
                      })
                    : t("progress.items", "{n, plural, one {# item} other {# items}}", { n: a.done })}
                </span>
              )}
              {a.unit === "steps" && a.total ? (
                <span className="muted">
                  {" "}
                  · {t("progress.step", "step {i} of {total}", { i: a.done + 1, total: a.total })}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {stale && (
        <p className="notice warn">
          {tx(
            "progress.stale",
            "No progress reported for a while. The worker may be waiting on Microsoft (throttling) or may have stopped; check <code>docker compose logs worker</code>.",
            { code: (c) => <code>{c}</code> },
          )}
        </p>
      )}
    </div>
  );
}

/** Stop a running run, after a confirmation. */
export function StopRunButton({
  run,
  onStopped,
}: {
  run: JobRun;
  onStopped: () => void;
}) {
  const toast = useToast();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const waiting = run.kind === "restore" && run.status === "queued";
  if (run.status !== "running" && !waiting) return null;
  if (run.stop_requested) return <span className="muted">{t("run.stopping", "Stopping…")}</span>;
  if (!confirm)
    return (
      <button
        type="button"
        className="button secondary small"
        onClick={() => setConfirm(true)}
      >
        {t("run.stop", "Stop")}
      </button>
    );
  return (
    <span className="confirm-inline" role="group" aria-label={t("run.stop.confirmLabel", "Confirm stop")}>
      <span>
        {run.kind === "restore"
          ? t("run.stop.confirmRestore", "Stop this restore? What was restored stays.")
          : t("run.stop.confirm", "Stop this run? What was stored is kept.")}
      </span>
      <button
        type="button"
        className="button danger small"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          try {
            await api.post(`/runs/${run.id}/stop`);
            toast(t("run.stop.toast", "Stopping. The run ends after it stores what it already read."));
            onStopped();
          } catch (err) {
            toast(
              err instanceof ApiError ? err.message : t("run.stop.failed", "Could not stop the run."),
              "error",
            );
          } finally {
            setBusy(false);
            setConfirm(false);
          }
        }}
      >
        {t("run.stop.button", "Stop run")}
      </button>
      <button
        type="button"
        className="button secondary small"
        onClick={() => setConfirm(false)}
      >
        {t("run.stop.keep", "Keep running")}
      </button>
    </span>
  );
}
