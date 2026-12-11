/**
 * Thin client for the Mail Safehouse API.
 *
 * Cookies carry the session; state-changing requests also send the session's
 * CSRF token in `X-CSRF-Token` (set with {@link setCsrfToken} after sign-in).
 */
import { t } from "../i18n";

export type Role = "admin" | "operator" | "restore_operator" | "auditor";

export interface SessionInfo {
  username: string;
  display_name: string;
  role: Role;
  method: "local" | "entra";
  break_glass: boolean;
  csrf_token: string;
}

export interface SignInOptions {
  entra_enabled: boolean;
  bootstrap_required: boolean;
}

export interface Enrolment {
  username: string;
  totp_secret: string;
  totp_uri: string;
  recovery_codes: string[];
}

export interface Branding {
  product_name: string;
  tagline: string;
  primary_color: string;
  accent_color: string;
  default_theme: "system" | "light" | "dark";
  default_language: "auto" | "en" | "es" | "fr";
  login_message: string;
  support_email: string;
  support_url: string | null;
  email_footer: string;
  logo_url: string | null;
  logo_dark_url: string | null;
  favicon_url: string | null;
}

export type BrandingSettings = Omit<Branding, "logo_url" | "logo_dark_url" | "favicon_url">;
export type AssetKey = "logo" | "logo_dark" | "favicon";

export interface SystemInfo {
  version: string;
  modules_installed: string[];
  module_names: string[];
  setup_complete: boolean;
  has_admin: boolean;
  tenant_connected: boolean;
  timezone: string;
}

export interface ModuleInfo {
  id: string;
  display_name: string;
  description: string;
  version: string;
  enabled: boolean;
  config: Record<string, unknown>;
  config_schema: Record<string, unknown>;
  backup_permissions: string[];
  restore_permissions: string[];
  export_formats: string[];
  item_types: ItemType[];
  /** Singular and plural name of what the module protects, e.g. ["mailbox", "mailboxes"]. */
  object_noun: [string, string];
  /** Whether its backups can be restored into Microsoft 365. */
  restore?: boolean;
}

/** A metadata column in the browse view. */
export interface ItemColumn {
  key: string;
  label: string;
  format: "text" | "bool" | "datetime" | "list";
}

export interface ItemType {
  id: string;
  label: string;
  icon: string;
  columns: ItemColumn[];
  preview: boolean;
  /** application/json (shown and compared as JSON) or message/rfc822 (an email). */
  media_type: string;
  extension: string;
  /** Formats items of this type can be downloaded in, e.g. "ics". */
  exports: string[];
}

export interface MailView {
  subject: string;
  sender: string;
  to: string;
  cc: string;
  date: string;
  body: string;
  body_was_html: boolean;
  truncated: boolean;
  attachments: { filename: string; content_type: string; size: number }[];
}

export interface User {
  id: number;
  source: "local" | "entra";
  username: string;
  display_name: string;
  role: Role | null;
  disabled: boolean;
  totp_confirmed: boolean;
  recovery_codes_left: number;
  locked_until: string | null;
  last_login_at: string | null;
}

export interface EntraConfig {
  enabled: boolean;
  tenant_id: string;
  client_id: string;
  credential: "certificate" | "secret";
  client_secret_set: boolean;
  redirect_uri: string;
}

export interface LocalAuthSettings {
  allowed_networks: string[];
}

/** An API error with a message fit to show the user. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

let csrfToken: string | null = null;

/** Remember the CSRF token of the current session (or forget it with null). */
export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** Turn FastAPI's `detail` (string or validation list) into one sentence. */
export function errorMessage(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => {
        const field = d.loc?.filter((p) => p !== "body").join(".");
        return field ? `${field}: ${d.msg}` : (d.msg ?? t("api.invalid", "invalid value"));
      })
      .join("; ");
  }
  return t("api.failed", "Request failed ({status})", { status });
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  const res = await fetch(`/api/v1${path}`, {
    method,
    headers,
    body: payload,
    credentials: "same-origin",
  });
  if (res.status === 204) return undefined as T;
  const data: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(res.status, errorMessage(detail, res.status));
  }
  return data as T;
}

/** A file from a POST request, with the name the server gave it. */
async function download(path: string, body: unknown): Promise<{ blob: Blob; filename: string }> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const res = await fetch(`/api/v1${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
  if (!res.ok) {
    const data: unknown = await res.json().catch(() => null);
    const detail = (data as { detail?: unknown } | null)?.detail;
    throw new ApiError(res.status, errorMessage(detail, res.status));
  }
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
  const plain = /filename="([^"]+)"/i.exec(disposition)?.[1];
  const filename = encoded ? decodeURIComponent(encoded) : (plain ?? "download");
  return { blob: await res.blob(), filename };
}

export const api = {
  download,
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, body),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, body),
  del: <T>(path: string) => request<T>("DELETE", path),
};

export type AppPurpose = "backup" | "restore" | "notifications" | "signin";

export interface SetupStep {
  key: string;
  label: string;
  status: "pending" | "running" | "done" | "failed" | "skipped";
  detail: string;
}

export interface ConnectState {
  status: "idle" | "waiting" | "signed_in" | "provisioning" | "done" | "failed";
  /** "wizard" keeps the sign-in until Apply; "connect" provisions at once. */
  mode: "connect" | "wizard";
  /** While signed in (wizard): when the sign-in session ends. */
  session_expires_at: string | null;
  user_code: string;
  verification_uri: string;
  expires_at: string | null;
  interval: number;
  message: string;
  admin_upn: string;
  steps: SetupStep[];
}

export type PlannedApp = { purpose: AppPurpose; display_name: string; permissions: string[]; delegated_scopes: string[] };

export interface TenantSetup {
  state: ConnectState;
  tenant: {
    tenant_id: string;
    display_name: string;
    default_domain: string;
    apps: {
      purpose: AppPurpose;
      display_name: string;
      client_id: string;
      /** The enterprise application's object ID. */
      sp_object_id: string;
      cert_not_after: string;
      permissions: string[];
    }[];
  } | null;
  plan: PlannedApp[];
  admin_scopes: string[];
  public_client_id: string;
}

/** A licence in use in the tenant: seats assigned, and the workloads it includes. */
export interface Licence {
  sku: string;
  in_use: number;
  exchange: boolean;
  files: boolean;
}

/** What the setup wizard found in the tenant. */
export interface Discovery {
  tenant_id: string;
  organization: string;
  domains: string[];
  admin_name: string;
  admin_upn: string;
  admin_email: string;
  licences: Licence[];
  existing_apps: AppPurpose[];
  suggested_modules: string[];
}

/** Someone in the tenant, and the role they get. */
export interface Person {
  id: string;
  name: string;
  upn: string;
  email: string;
  role: Role;
}

export type AlertMethod = "mailbox" | "smtp" | "later";

export interface WizardChoices {
  discovery: Discovery | null;
  modules: string[] | null;
  alert_method: AlertMethod | null;
  recipients: string[];
  people: Person[];
}

export interface WizardView {
  state: ConnectState;
  choices: WizardChoices;
  plan: PlannedApp[];
  admin_scopes: string[];
  server_time: string;
}

export interface RepositoryInfo {
  id: number;
  name: string;
  backend: string;
  location: string;
  repo_id: string;
  created_at: string;
  blobs: number | null;
  stored_bytes: number | null;
  raw_bytes: number | null;
  error: string | null;
  /** Keep restore points this many days; null = forever. */
  keep_days: number | null;
}

export interface RetentionPreview {
  keep_days: number | null;
  versions: number;
  items: number;
  size: number;
  held_objects: number;
  cutoff: string | null;
}

export interface Housekeeping {
  audit_log_days: number;
  alert_days: number;
  run_log_days: number;
  run_hour: number;
}

export interface CreatedRepository extends RepositoryInfo {
  recovery_kit: string;
}

export type RunStatus = "queued" | "running" | "success" | "warning" | "failed" | "cancelled";

export interface RunTotals {
  new?: number;
  changed?: number;
  deleted?: number;
  unchanged?: number;
  bytes?: number;
}

export interface RunObjectStats extends RunTotals {
  module: string;
  object?: string;
  error: string | null;
  /** Items with no restore copy yet (they can't be restored into Microsoft 365). */
  copies_missing?: number;
}

export interface JobRun {
  id: number;
  job_id: number | null;
  kind: string;
  status: RunStatus;
  requested_by: string;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  stats: { totals?: RunTotals; objects?: RunObjectStats[] } & Partial<RestoreStats>;
  progress: RunProgress;
  /** Someone pressed Stop; the worker is finishing what it already read. */
  stop_requested: boolean;
  /** Name of the backup job, if the run belongs to one that still exists. */
  job_name?: string | null;
}

/** Live progress of a run, saved every few seconds by the worker (empty before it starts). */
export interface RunProgress {
  phase?:
    | "starting"
    | "discovering"
    | "estimating"
    | "backing_up"
    | "restoring"
    | "stopping"
    | "finishing"
    | "done";
  modules_total?: number;
  modules_done?: number;
  module?: string;
  module_name?: string;
  noun?: [string, string];
  objects_total?: number;
  objects_done?: number;
  objects_failed?: number;
  items_expected?: number | null;
  items_done?: number;
  percent?: number | null;
  eta_seconds?: number | null;
  items_per_minute?: number | null;
  stored?: RunTotals;
  active?: { object: string; message: string; done: number; total: number | null; unit: string }[];
  updated_at?: string;
}

export interface ProtectedObjectInfo {
  external_id: string;
  display_name: string;
  kind: string;
  metadata: Record<string, unknown>;
  last_seen_at: string;
}

export interface ObjectsResponse {
  objects: ProtectedObjectInfo[];
  discovered_at: string | null;
}

/** A job's per-module rules: everything, everything except some, or only some. */
export interface SelectionRules {
  include?: "all" | string[];
  exclude?: string[];
}

export interface BackupJob {
  id: number;
  name: string;
  enabled: boolean;
  schedule: string;
  repository_id: number;
  modules: string[];
  selection: Record<string, SelectionRules>;
  next_run_at: string | null;
  last_run: JobRun | null;
}

export type JobInput = Omit<BackupJob, "id" | "next_run_at" | "last_run">;

/** Differences between the permissions granted and what the enabled modules need. */
export function permissionDrift(data: TenantSetup): { app: string; missing: string[]; extra: string[] }[] {
  return (data.tenant?.apps ?? [])
    .map((a) => {
      const want = new Set(data.plan.find((p) => p.purpose === a.purpose)?.permissions ?? []);
      const have = new Set(a.permissions);
      return {
        app: a.display_name,
        missing: [...want].filter((p) => !have.has(p)).sort(),
        extra: [...have].filter((p) => !want.has(p)).sort(),
      };
    })
    .filter((d) => d.missing.length || d.extra.length);
}


export interface BrowseObject {
  id: number;
  module_id: string;
  module_name: string;
  kind: string;
  external_id: string;
  display_name: string;
  metadata: Record<string, unknown>;
  items: number;
  last_backup_at: string | null;
  gone: boolean;
  hold: boolean;
  hold_reason: string | null;
  hold_by: string | null;
  hold_at: string | null;
}

/** Which items a restore covers: picked ones, or everything Browse shows. */
export interface RestoreScope {
  object_id: number;
  at?: string | null;
  item_ids?: number[];
  path?: string | null;
  subfolders?: boolean;
  q?: string;
  include_deleted?: boolean;
}

export interface ExportRequest extends RestoreScope {
  format: "ics";
}

export interface RestoreRequest extends RestoreScope {
  /** Another object to restore into; null for the original. */
  target_object_id?: number | null;
  destination: "original" | "folder";
  folder_name?: string;
  /** Email when it finishes, whatever the minimum severity for alerts. */
  notify?: boolean;
}

export interface RestorePreview {
  items: number;
  bytes: number;
  /** Items backed up before restore copies were kept. */
  without_copy: number;
  folders: number;
}

/** What a restore run records. */
export interface RestoreStats {
  request: RestoreRequest;
  source: string;
  target: string;
  module: string;
  items: number;
  restored: number;
  skipped: number;
  failed: number;
  errors: string[];
  folders_created: string[];
}

/** A page of protected objects, from `/browse/objects`. */
export interface ObjectPage {
  total: number;
  objects: BrowseObject[];
}

/** A module with how many protected objects it has. */
export interface BrowseArea {
  module_id: string;
  module_name: string;
  objects: number;
}

export interface Snapshot {
  run_id: number;
  job_id: number | null;
  at: string;
  status: RunStatus;
}

export interface BrowseItem {
  item_id: number;
  version_id: number;
  item_key: string;
  item_type: string;
  name: string;
  path: string;
  metadata: Record<string, unknown>;
  deleted: boolean;
  size: number;
  valid_from: string;
}

export interface ItemPage {
  total: number;
  items: BrowseItem[];
  paths: Record<string, number>;
}

export interface ItemVersion {
  version_id: number;
  run_id: number | null;
  valid_from: string;
  valid_to: string | null;
  deleted: boolean;
  name: string;
  size: number;
}

export interface Change {
  change: "new" | "changed" | "deleted";
  item_id: number;
  item_type: string;
  name: string;
  path: string;
  version_id: number;
  previous_version_id: number | null;
  at: string;
}

export interface NotificationConfig {
  enabled: boolean;
  recipients: string[];
  min_severity: "info" | "warning" | "error";
  throttle_hours: number;
  subject_prefix: string;
  method: "graph" | "smtp";
  fallback: "none" | "graph" | "smtp";
  graph_sender: string;
  smtp_host: string;
  smtp_port: number;
  smtp_security: "starttls" | "tls" | "none";
  smtp_username: string;
  smtp_from: string;
}

export interface NotificationSettingsView extends NotificationConfig {
  has_smtp_password: boolean;
  suggested_sender: string;
  notifications_app: { client_id: string; sp_object_id: string } | null;
  exchange_script: string;
}

export interface AppEvent {
  id: number;
  created_at: string;
  type: string;
  severity: "info" | "warning" | "error";
  subject: string;
  body: Record<string, unknown>;
  delivery_status: "pending" | "sent" | "skipped" | "throttled" | "failed";
  delivered_at: string | null;
  delivery_error: string | null;
  delivery_attempts: number;
}
