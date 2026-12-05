/**
 * Find a mailbox (or other backed-up area) among thousands: a search box,
 * an optional module filter, and a list the server returns a page at a time.
 */
import { useEffect, useId, useState } from "react";
import { locale, t } from "../i18n";
import { type BrowseArea, type BrowseObject, type ObjectPage, api } from "../lib/api";
import { Link } from "../lib/router";

const PAGE = 50;
const numFmt = new Intl.NumberFormat(locale());
const num = (v: number) => numFmt.format(v);

/** Debounced copy of a value, for searching as people type. */
export function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setV(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return v;
}

/** The address under a mailbox's name, when it has one. */
export function objectDetail(o: BrowseObject): string | null {
  const m = o.metadata;
  const v = m.mail ?? m.upn ?? m.url;
  return typeof v === "string" && v ? v : null;
}

function AreaName({ o, detail }: { o: BrowseObject; detail: string | null }) {
  return (
    <span className="area-name" data-source="server">
      <span>{o.display_name}</span>
      {detail && detail !== o.display_name && <span className="muted area-detail">{detail}</span>}
    </span>
  );
}

export function AreaPicker({
  current,
  onPicked,
  onChoose,
  moduleId,
  label,
  autoFocus,
}: {
  current: number | null;
  onPicked?: () => void;
  /** Choose an object instead of opening it in Browse. */
  onChoose?: (o: BrowseObject) => void;
  /** Only this module's objects (no module filter shown). */
  moduleId?: string;
  /** The search box's label, when the surroundings already say what it finds. */
  label?: string;
  autoFocus?: boolean;
}) {
  const id = useId();
  const [areas, setAreas] = useState<BrowseArea[]>([]);
  const [chosenModule, setModule] = useState("");
  const module = moduleId ?? chosenModule;
  const [query, setQuery] = useState("");
  const q = useDebounced(query.trim());
  const [shown, setShown] = useState<ObjectPage | null>(null);
  const [limit, setLimit] = useState(PAGE);

  useEffect(() => {
    if (moduleId) return;
    api.get<BrowseArea[]>("/browse/areas").then(setAreas, () => setAreas([]));
  }, [moduleId]);

  useEffect(() => setLimit(PAGE), [q, module]);

  useEffect(() => {
    const p = new URLSearchParams({ limit: String(limit) });
    if (q) p.set("q", q);
    if (module) p.set("module_id", module);
    let stale = false;
    api.get<ObjectPage>(`/browse/objects?${p}`).then((r) => !stale && setShown(r));
    return () => {
      stale = true;
    };
  }, [q, module, limit]);

  // Group consecutive objects under their module's name.
  const groups: [string, BrowseObject[]][] = [];
  for (const o of shown?.objects ?? []) {
    const last = groups.at(-1);
    if (last && last[0] === o.module_name) last[1].push(o);
    else groups.push([o.module_name, [o]]);
  }
  const total = shown?.total ?? 0;
  const count = shown?.objects.length ?? 0;

  return (
    <div className="area-picker">
      <div className="field">
        <label htmlFor={`${id}-q`}>{label ?? t("browse.findArea", "Find a mailbox or area")}</label>
        <input
          id={`${id}-q`}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t("browse.findArea.placeholder", "Name or email address")}
          autoComplete="off"
          // In the dialog, opened from a button, the search box is what people came for.
          autoFocus={autoFocus}
        />
      </div>
      {areas.length > 1 && (
        <div className="field">
          <label htmlFor={`${id}-m`}>{t("common.module", "Module")}</label>
          <select id={`${id}-m`} value={module} onChange={(e) => setModule(e.target.value)}>
            <option value="">{t("browse.allModules", "All")}</option>
            {areas.map((a) => (
              <option key={a.module_id} value={a.module_id}>
                {a.module_name} ({num(a.objects)})
              </option>
            ))}
          </select>
        </div>
      )}
      <p className="muted area-count" aria-live="polite">
        {shown === null
          ? t("common.loading", "Loading…")
          : total === 0
            ? t("browse.noAreas", "No match.")
            : count < total
              ? t("browse.areasShown", "{shown} of {total}", { shown: num(count), total: num(total) })
              : t("browse.areasCount", "{n, plural, one {# result} other {# results}}", { n: total })}
      </p>
      {groups.map(([name, objs], i) => (
        <div key={`${name}-${i}`}>
          {!moduleId && (
            <h2 className="nav-heading" data-source="server">
              {name}
            </h2>
          )}
          <ul>
            {objs.map((o) => {
              const detail = objectDetail(o);
              return (
                <li key={o.id}>
                  {onChoose ? (
                    <button
                      type="button"
                      aria-pressed={o.id === current}
                      onClick={() => onChoose(o)}
                    >
                      <AreaName o={o} detail={detail} />
                    </button>
                  ) : (
                    <Link
                      to={`/browse?object=${o.id}`}
                      aria-current={o.id === current ? "page" : undefined}
                      onClick={onPicked}
                    >
                      <AreaName o={o} detail={detail} />
                      <span className="count">{num(o.items)}</span>
                    </Link>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {count < total && (
        <button type="button" className="button secondary small" onClick={() => setLimit(limit + PAGE)}>
          {t("browse.more", "Show more")}
        </button>
      )}
    </div>
  );
}
