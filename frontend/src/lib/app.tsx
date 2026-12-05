/** App-wide state: branding and the signed-in session. */
import { createContext, useContext } from "react";
import type { Branding, Role, SessionInfo } from "./api";
import { t } from "../i18n";

export interface AppState {
  branding: Branding;
  setBranding: (b: Branding) => void;
  session: SessionInfo | null;
  setSession: (s: SessionInfo | null) => void;
}

export const AppContext = createContext<AppState | null>(null);

/** Access app state (inside {@link AppContext}). */
export function useApp(): AppState {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp outside AppContext");
  return ctx;
}

/** Whether the session may do something restricted to `roles` (admins always may). */
export function hasRole(session: SessionInfo | null, ...roles: Role[]): boolean {
  return !!session && (session.role === "admin" || roles.includes(session.role));
}

export const ROLE_LABELS: Record<Role, string> = {
  admin: t("role.admin", "Admin"),
  operator: t("role.operator", "Operator"),
  restore_operator: t("role.restoreOperator", "Restore operator"),
  auditor: t("role.auditor", "Auditor"),
};
