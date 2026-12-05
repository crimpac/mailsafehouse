import { locale, t } from "../i18n";

/** Cron schedules: the presets the job form offers, and a plain-English description. */

export type ScheduleKind = "daily" | "hourly" | "custom";

export interface ScheduleForm {
  kind: ScheduleKind;
  /** "HH:MM" for daily. */
  time: string;
  /** Interval for hourly: every N hours. */
  hours: number;
  cron: string;
}

const pad = (n: number) => String(n).padStart(2, "0");

export function toCron(f: ScheduleForm): string {
  if (f.kind === "daily") {
    const [h, m] = f.time.split(":").map(Number);
    return `${m || 0} ${h || 0} * * *`;
  }
  if (f.kind === "hourly") return f.hours === 1 ? "0 * * * *" : `0 */${f.hours} * * *`;
  return f.cron.trim().split(/\s+/).join(" ");
}

export function fromCron(cron: string): ScheduleForm {
  const base: ScheduleForm = { kind: "custom", time: "22:00", hours: 4, cron };
  const daily = /^(\d{1,2}) (\d{1,2}) \* \* \*$/.exec(cron);
  if (daily) return { ...base, kind: "daily", time: `${pad(Number(daily[2]))}:${pad(Number(daily[1]))}` };
  const hourly = /^0 (?:\*|\*\/(\d{1,2})) \* \* \*$/.exec(cron);
  if (hourly) return { ...base, kind: "hourly", hours: hourly[1] ? +hourly[1] : 1 };
  return base;
}

export function describeCron(cron: string): string {
  const f = fromCron(cron);
  if (f.kind === "daily") {
    const [h, m] = f.time.split(":").map(Number);
    const time = new Intl.DateTimeFormat(locale(), { hour: "numeric", minute: "2-digit" }).format(
      new Date(2000, 0, 1, h ?? 0, m ?? 0),
    );
    return t("schedule.daily", "Daily at {time}", { time });
  }
  if (f.kind === "hourly") return t("schedule.hourly", "{n, plural, one {Every hour} other {Every # hours}}", { n: f.hours });
  return t("schedule.cron", "Cron: {cron}", { cron });
}
