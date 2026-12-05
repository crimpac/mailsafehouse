import { useEffect, useState } from "react";
import { api, type AppEvent } from "../lib/api";
import { hasRole, useApp } from "../lib/app";
import { Link } from "../lib/router";
import { PageHeader } from "./Shell";
import { locale, t, tx } from "../i18n";

const when = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" });

const SEVERITY: Record<AppEvent["severity"], [string, string]> = {
  error: [t("severity.error", "Error"), "danger"],
  warning: [t("severity.warning", "Warning"), "warn"],
  info: [t("severity.info", "Info"), ""],
};

const DELIVERY: Record<AppEvent["delivery_status"], string> = {
  pending: t("alerts.delivery.pending", "Waiting to send"),
  sent: t("alerts.delivery.sent", "Emailed"),
  skipped: t("alerts.delivery.skipped", "Not emailed"),
  throttled: t("alerts.delivery.throttled", "Not emailed (sent recently)"),
  failed: t("alerts.delivery.failed", "Email failed"),
};

function items(e: AppEvent): { change?: string; name?: string; path?: string }[] {
  const list = e.body.items;
  return Array.isArray(list) ? (list as { change?: string; name?: string; path?: string }[]) : [];
}

export function AlertsPage() {
  const { session } = useApp();
  const [events, setEvents] = useState<AppEvent[] | null>(null);

  useEffect(() => {
    const load = () => api.get<AppEvent[]>("/events?limit=200").then(setEvents, () => setEvents([]));
    load();
    const id = setInterval(load, 30_000);
    return () => clearInterval(id);
  }, []);

  return (
    <>
      <PageHeader title={t("nav.alerts", "Alerts")}>
        {t("alerts.intro", "Everything the server wanted to tell you: failed backups, warnings and security-relevant changes.")}{" "}
        {hasRole(session) &&
          tx("alerts.introEmail", "Choose who gets email in <link>Notifications</link>.", {
            link: (c) => <Link to="/settings/notifications">{c}</Link>,
          })}
      </PageHeader>
      <section className="card" aria-labelledby="alerts-heading">
        <h2 id="alerts-heading" className="visually-hidden">
          {t("alerts.recent", "Recent alerts")}
        </h2>
        {events === null ? (
          <p className="muted">{t("common.loading", "Loading…")}</p>
        ) : events.length === 0 ? (
          <p className="muted">{t("alerts.none", "No alerts yet.")}</p>
        ) : (
          <ul className="alert-list">
            {events.map((e) => {
              const [label, tone] = SEVERITY[e.severity] ?? SEVERITY.info;
              const list = items(e);
              return (
                <li key={e.id}>
                  <div className="alert-head">
                    <span className={`badge ${tone}`}>{label}</span>
                    <strong>{e.subject}</strong>
                  </div>
                  <p className="muted">
                    <time dateTime={e.created_at}>{when.format(new Date(e.created_at))}</time> {"· "}
                    <span title={e.delivery_error ?? undefined}>{DELIVERY[e.delivery_status]}</span>
                    {e.delivery_status === "failed" && e.delivery_error && (
                      <span className="error-text block">{e.delivery_error}</span>
                    )}
                  </p>
                  {list.length > 0 && (
                    <details>
                      <summary>
                        {t("alerts.items", "{n, plural, one {# item} other {# items}}", { n: list.length })}
                      </summary>
                      <ul>
                        {list.slice(0, 200).map((i, n) => (
                          <li key={n}>
                            {i.change === "new"
                              ? t("alerts.item.added", "Added: {name}", { name: i.name })
                              : i.change === "deleted"
                                ? t("alerts.item.deleted", "Deleted: {name}", { name: i.name })
                                : t("alerts.item.changed", "Changed: {name}", { name: i.name })}
                            {i.path && <span className="muted"> ({i.path})</span>}
                          </li>
                        ))}
                      </ul>
                      <p>
                        <Link to="/browse">{t("alerts.compare", "Compare in Browse backups")}</Link>
                      </p>
                    </details>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </>
  );
}
