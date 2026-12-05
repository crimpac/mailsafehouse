/**
 * Browse-view columns: headings and cell values.
 *
 * The server sends English headings. Built-in columns get translated ones
 * here; a column from another module keeps the server's heading.
 */
import { list, locale, t } from "../i18n";
import type { ItemColumn } from "./api";

export function columnLabel(c: ItemColumn): string {
  switch (c.key) {
    case "mail":
      return t("column.mail", "Primary email address");
    case "accountEnabled":
      return t("column.accountEnabled", "Enabled");
    case "groupTypes":
      return t("column.groupTypes", "Group type");
    case "appId":
      return t("column.appId", "Application ID");
    case "servicePrincipalType":
      return t("column.servicePrincipalType", "Kind");
    case "consentType":
      return t("column.consentType", "Consent");
    case "scope":
      return t("column.scope", "Permissions");
    case "directoryScopeId":
      return t("column.directoryScopeId", "Scope");
    case "state":
      return t("column.state", "State");
    case "isVerified":
      return t("column.isVerified", "Verified");
    case "isDefault":
      return t("column.isDefault", "Default");
    case "from":
      return t("browse.mail.from", "From");
    case "received":
      return t("column.received", "Received");
    case "start":
      return t("column.start", "Starts");
    case "organizer":
      return t("column.organizer", "Organizer");
    case "location":
      return t("column.location", "Location");
    case "phone":
      return t("column.phone", "Phone");
    case "company":
      return t("column.company", "Company");
    case "due":
      return t("column.due", "Due");
    case "completed":
      return t("column.completed", "Completed");
    default:
      return c.label;
  }
}

const when = new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" });
const day = new Intl.DateTimeFormat(locale(), { dateStyle: "medium" });
const ISO = /^\d{4}-\d\d-\d\dT\d\d:\d\d/;
const DAY = /^(\d{4})-(\d\d)-(\d\d)$/;

/** A text value for a cell; booleans are drawn by the caller. */
export function cellText(value: unknown, format: ItemColumn["format"]): string {
  if (value === undefined || value === null || value === "") return "";
  if (Array.isArray(value)) return list(value.map(String));
  // A day without a time (an all-day event, a due date): the same day everywhere.
  const ymd = typeof value === "string" && format === "datetime" ? DAY.exec(value) : null;
  if (ymd) return day.format(new Date(Number(ymd[1]), Number(ymd[2]) - 1, Number(ymd[3])));
  if (typeof value === "string" && (format === "datetime" || ISO.test(value))) {
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? value : when.format(d);
  }
  if (typeof value === "boolean") return value ? t("common.yes", "Yes") : t("common.no", "No");
  return String(value);
}
