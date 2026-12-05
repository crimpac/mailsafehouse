import { useEffect, useState } from "react";
import { Switch } from "../components/Switch";
import { useToast } from "../components/Toasts";
import { api, ApiError, type ModuleInfo } from "../lib/api";
import { hasRole, useApp } from "../lib/app";
import { PageHeader } from "./Shell";
import { t } from "../i18n";

interface SchemaProp {
  type?: string;
  title?: string;
  description?: string;
}

/** On/off settings from the module's config schema, saved as they change. */
function ModuleSettings({
  module,
  disabled,
  onSave,
}: {
  module: ModuleInfo;
  disabled: boolean;
  onSave: (config: Record<string, unknown>) => Promise<void>;
}) {
  const props = (module.config_schema.properties ?? {}) as Record<string, SchemaProp>;
  const flags = Object.entries(props).filter(([, p]) => p.type === "boolean");
  if (!flags.length) return null;
  return (
    <fieldset className="stack-sm module-settings">
      <legend className="label">{t("modules.include", "What to include")}</legend>
      {flags.map(([key, p]) => (
        <div key={key}>
          <Switch
            label={p.title ?? key}
            checked={Boolean(module.config[key])}
            disabled={disabled}
            aria-describedby={p.description ? `${module.id}-${key}-hint` : undefined}
            onChange={(e) => onSave({ ...module.config, [key]: e.target.checked })}
          />
          {p.description && (
            <p className="hint" id={`${module.id}-${key}-hint`}>
              {p.description}
            </p>
          )}
        </div>
      ))}
    </fieldset>
  );
}

export function ModulesPage() {
  const { session } = useApp();
  const toast = useToast();
  const [modules, setModules] = useState<ModuleInfo[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const admin = hasRole(session);

  useEffect(() => {
    api.get<ModuleInfo[]>("/modules").then(setModules, () => setModules([]));
  }, []);

  const toggle = async (m: ModuleInfo, enabled: boolean) => {
    setBusy(m.id);
    try {
      const updated = await api.put<ModuleInfo>(`/modules/${m.id}`, { enabled });
      setModules((ms) => ms?.map((x) => (x.id === m.id ? updated : x)) ?? null);
      toast(enabled ? t("modules.enabled", "{name} enabled.", { name: m.display_name }) : t("modules.disabled", "{name} disabled.", { name: m.display_name }));
    } catch (err) {
      toast(err instanceof ApiError ? err.message : t("modules.changeFailed", "Could not change the module."), "error");
    } finally {
      setBusy(null);
    }
  };

  const saveConfig = async (m: ModuleInfo, config: Record<string, unknown>) => {
    setBusy(m.id);
    try {
      const updated = await api.put<ModuleInfo>(`/modules/${m.id}`, { config });
      setModules((ms) => ms?.map((x) => (x.id === m.id ? updated : x)) ?? null);
      toast(t("modules.settingsSaved", "{name} settings saved. They apply from the next backup.", { name: m.display_name }));
    } catch (err) {
      toast(err instanceof ApiError ? err.message : t("modules.saveFailed", "Could not save the settings."), "error");
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <PageHeader title={t("nav.modules", "Modules")}>
        {t("modules.intro", "Each module backs up one part of Microsoft 365. Disabled modules keep their existing backups but take no new ones.")}
      </PageHeader>
      {modules === null ? (
        <p className="muted">{t("common.loading", "Loading…")}</p>
      ) : modules.length === 0 ? (
        <p className="card">{t("modules.none", "No modules are installed in this build yet.")}</p>
      ) : (
        <ul className="module-list">
          {modules.map((m) => (
            <li key={m.id} className="card module">
              <div>
                <h2>{m.display_name}</h2>
                <p className="muted" data-source="server">
                  {m.description}
                </p>
              </div>
              <Switch
                label={t("modules.toggle", "Back up {name}", { name: m.display_name })}
                checked={m.enabled}
                disabled={!admin || busy === m.id}
                onChange={(e) => toggle(m, e.target.checked)}
              />
              <ModuleSettings
                module={m}
                disabled={!admin || busy === m.id}
                onSave={(config) => saveConfig(m, config)}
              />
              <details>
                <summary>{t("modules.details", "Permissions and formats")}</summary>
                <dl className="facts">
                  <dt>{t("modules.backupPerms", "Backup (read-only)")}</dt>
                  <dd>{m.backup_permissions.join(", ") || t("common.none", "None")}</dd>
                  <dt>{t("modules.restorePerms", "Restore")}</dt>
                  <dd>{m.restore_permissions.join(", ") || t("common.none", "None")}</dd>
                  <dt>{t("modules.formats", "Export formats")}</dt>
                  <dd>{m.export_formats.join(", ") || t("common.none", "None")}</dd>
                  <dt>{t("overview.version", "Version")}</dt>
                  <dd>{m.version}</dd>
                </dl>
              </details>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
