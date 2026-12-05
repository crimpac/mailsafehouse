import { type FormEvent, useId, useState } from "react";
import { Field, FormError } from "../components/Field";
import { useToast } from "../components/Toasts";
import { api, ApiError, type AssetKey, type Branding, type BrandingSettings } from "../lib/api";
import { useApp } from "../lib/app";
import { contrastRatio, readableOn } from "../lib/color";
import { applyBranding } from "../lib/theme";
import { PageHeader } from "./Shell";
import { BETA_LANGUAGES, LANGUAGES, locale, t } from "../i18n";

type Asset = { key: AssetKey; label: string; hint: string; updated: string; removed: string; remove: string };
const ASSETS: Asset[] = [
  {
    key: "logo",
    label: t("branding.logo", "Logo"),
    hint: t("branding.logo.hint", "Header and sign-in page. Wide logos work best (about 4:1). Up to 512 KiB."),
    updated: t("branding.logo.updated", "Logo updated."),
    removed: t("branding.logo.removed", "Logo removed."),
    remove: t("branding.logo.remove", "Remove logo"),
  },
  {
    key: "logo_dark",
    label: t("branding.logoDark", "Logo for dark mode"),
    hint: t("branding.logoDark.hint", "Optional. Used when the page is dark. Up to 512 KiB."),
    updated: t("branding.logoDark.updated", "Dark-mode logo updated."),
    removed: t("branding.logoDark.removed", "Dark-mode logo removed."),
    remove: t("branding.logoDark.remove", "Remove dark-mode logo"),
  },
  {
    key: "favicon",
    label: t("branding.favicon", "Favicon"),
    hint: t("branding.favicon.hint", "Square, at least 32×32. ICO, PNG or SVG. Up to 512 KiB."),
    updated: t("branding.favicon.updated", "Favicon updated."),
    removed: t("branding.favicon.removed", "Favicon removed."),
    remove: t("branding.favicon.remove", "Remove favicon"),
  },
];
const ACCEPT = "image/png,image/jpeg,image/webp,image/svg+xml,image/x-icon,.ico";

function settingsOf(b: Branding): BrandingSettings {
  const { logo_url: _l, logo_dark_url: _d, favicon_url: _f, ...rest } = b;
  return rest;
}

/** Colour input with its hex value and a contrast note for text on light/dark pages. */
function ColorField({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  const id = useId();
  const onLight = contrastRatio(value, "#ffffff");
  const onDark = contrastRatio(value, "#111318");
  const weak = Math.min(onLight, onDark) < 3;
  const ratio = new Intl.NumberFormat(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <span className="color-row">
        <input id={id} type="color" value={value} onChange={(e) => onChange(e.target.value)} />
        <code>{value}</code>
        <span className="swatch" style={{ background: value, color: readableOn(value) }}>
          {t("branding.buttonText", "Button text")}
        </span>
      </span>
      <span className="hint">
        {t("branding.contrast", "Contrast on light pages {light}:1, on dark pages {dark}:1.", {
          light: ratio.format(onLight),
          dark: ratio.format(onDark),
        })}
        {weak && ` ${t("branding.contrast.weak", "Links in this colour are adjusted automatically where contrast is too low.")}`}
      </span>
    </div>
  );
}

function AssetField({ asset, url, onChange }: { asset: Asset; url: string | null; onChange: (b: Branding) => void }) {
  const toast = useToast();
  const id = useId();
  const [busy, setBusy] = useState(false);

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    const form = new FormData();
    form.append("file", file);
    try {
      onChange(await api.put<Branding>(`/branding/assets/${asset.key}`, form));
      toast(asset.updated);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : t("branding.uploadFailed", "Upload failed."), "error");
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    try {
      onChange(await api.del<Branding>(`/branding/assets/${asset.key}`));
      toast(asset.removed);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : t("branding.removeFailed", "Could not remove."), "error");
    }
  };

  return (
    <div className="asset">
      <div className={`asset-preview ${asset.key === "logo_dark" ? "on-dark" : ""}`}>
        {url ? <img src={url} alt="" /> : <span className="muted">{t("common.none", "None")}</span>}
      </div>
      <div className="field">
        <label htmlFor={id}>{asset.label}</label>
        <span className="hint" id={`${id}-hint`}>
          {asset.hint}
        </span>
        <input
          id={id}
          type="file"
          accept={ACCEPT}
          aria-describedby={`${id}-hint`}
          disabled={busy}
          onChange={(e) => {
            void upload(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        {url && (
          <button type="button" className="link-button" onClick={remove}>
            {asset.remove}
          </button>
        )}
      </div>
    </div>
  );
}

export function BrandingSettingsPage() {
  const { branding, setBranding } = useApp();
  const toast = useToast();
  const [form, setForm] = useState<BrandingSettings>(settingsOf(branding));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const themeLabels = {
    system: t("shell.themeSystem", "Follow system"),
    light: t("shell.themeLight", "Light"),
    dark: t("shell.themeDark", "Dark"),
  };
  const set = <K extends keyof BrandingSettings>(k: K, v: BrandingSettings[K]) =>
    setForm((f) => ({ ...f, [k]: v }));

  // Assets save immediately; keep the unsaved text fields as they are.
  const assetsChanged = (b: Branding) => {
    setBranding(b);
    applyBranding({ ...b, ...form });
  };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await api.put<Branding>("/branding", {
        ...form,
        support_url: form.support_url || null,
      });
      setBranding(saved);
      setForm(settingsOf(saved));
      toast(t("branding.saved", "Branding saved."));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : t("common.saveFailed", "Could not save."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader title={t("nav.branding", "Branding")}>
        {t("branding.intro", "How the app presents itself to everyone, including on the sign-in page and in emails.")}
      </PageHeader>

      <form className="card stack" onSubmit={save} aria-labelledby="brand-text">
        <h2 id="brand-text">{t("branding.text.title", "Name, colours and text")}</h2>
        <div className="grid-2">
          <Field
            label={t("branding.productName", "Product name")}
            required
            maxLength={64}
            error={t("common.nameRequired", "Enter a name.")}
            value={form.product_name}
            onChange={(e) => set("product_name", e.target.value)}
          />
          <Field
            label={t("branding.tagline", "Tagline")}
            maxLength={120}
            value={form.tagline}
            onChange={(e) => set("tagline", e.target.value)}
          />
          <ColorField
            label={t("branding.primary", "Primary colour")} value={form.primary_color} onChange={(v) => set("primary_color", v)} />
          <ColorField
            label={t("branding.accent", "Accent colour")} value={form.accent_color} onChange={(v) => set("accent_color", v)} />
        </div>

        <fieldset>
          <legend>{t("branding.theme", "Default theme")}</legend>
          <p className="hint">{t("branding.theme.hint", "People can still choose their own in the header.")}</p>
          {(["system", "light", "dark"] as const).map((v) => (
            <span className="radio" key={v}>
              <input
                type="radio"
                id={`theme-${v}`}
                name="default_theme"
                value={v}
                checked={form.default_theme === v}
                onChange={() => set("default_theme", v)}
              />
              <label htmlFor={`theme-${v}`}>{themeLabels[v]}</label>
            </span>
          ))}
        </fieldset>

        <div className="field">
          <label htmlFor="default-language">{t("branding.language", "Default language")}</label>
          <span className="hint" id="default-language-hint">
            {t(
              "branding.language.hint",
              "For people who have not chosen a language. People can still choose their own in the header.",
            )}
          </span>
          <select
            id="default-language"
            aria-describedby="default-language-hint"
            value={form.default_language}
            onChange={(e) => set("default_language", e.target.value as BrandingSettings["default_language"])}
          >
            <option value="auto">{t("branding.language.auto", "Follow each browser")}</option>
            {LANGUAGES.map((l) => (
              <option key={l.code} value={l.code} lang={l.code}>
                {BETA_LANGUAGES.includes(l.code) ? t("shell.languageBeta", "{name} (beta)", { name: l.name }) : l.name}
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <label htmlFor="login-message">{t("branding.loginMessage", "Sign-in page message")}</label>
          <span className="hint" id="login-message-hint">
            {t("branding.loginMessage.hint", "For example an acceptable-use notice. Plain text.")}
          </span>
          <textarea
            id="login-message"
            aria-describedby="login-message-hint"
            maxLength={1000}
            rows={3}
            value={form.login_message}
            onChange={(e) => set("login_message", e.target.value)}
          />
        </div>

        <div className="grid-2">
          <Field
            label={t("branding.supportEmail", "Support email")}
            type="email"
            autoComplete="off"
            maxLength={256}
            error={t("branding.supportEmail.error", "Enter an email address like help@example.com.")}
            value={form.support_email}
            onChange={(e) => set("support_email", e.target.value)}
          />
          <Field
            label={t("branding.supportUrl", "Support URL")}
            type="url"
            placeholder="https://"
            error={t("branding.supportUrl.error", "Enter a full address starting with https://.")}
            value={form.support_url ?? ""}
            onChange={(e) => set("support_url", e.target.value)}
          />
        </div>

        <div className="field">
          <label htmlFor="email-footer">{t("branding.emailFooter", "Email footer")}</label>
          <span className="hint" id="email-footer-hint">
            {t("branding.emailFooter.hint", "Added to every notification email.")}
          </span>
          <textarea
            id="email-footer"
            aria-describedby="email-footer-hint"
            maxLength={1000}
            rows={3}
            value={form.email_footer}
            onChange={(e) => set("email_footer", e.target.value)}
          />
        </div>

        <FormError message={error} />
        <div className="actions">
          <button
            type="button"
            className="button secondary"
            onClick={() => applyBranding({ ...branding, ...form })}
          >
            {t("branding.preview", "Preview")}
          </button>
          <button type="submit" className="button primary" disabled={busy}>
            {busy ? t("common.saving", "Saving…") : t("branding.save", "Save branding")}
          </button>
        </div>
      </form>

      <section className="card stack" aria-labelledby="brand-images">
        <h2 id="brand-images">{t("branding.images", "Images")}</h2>
        <p className="hint">
          {t(
            "branding.images.hint",
            "PNG, JPEG, WebP, ICO or SVG. SVGs with scripts or external links are refused. Changes apply at once.",
          )}
        </p>
        {ASSETS.map((a) => (
          <AssetField
            key={a.key}
            asset={a}
            url={branding[`${a.key}_url` as const]}
            onChange={assetsChanged}
          />
        ))}
      </section>
    </>
  );
}
