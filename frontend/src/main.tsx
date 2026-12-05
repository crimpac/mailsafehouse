import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { resolveLanguage, startLanguage } from "./i18n";
import { api, type Branding } from "./lib/api";
import { installFormA11y } from "./lib/formA11y";
import { loadPolyfills } from "./lib/polyfills";
import { applyBranding } from "./lib/theme";
import "./styles.css";

const FALLBACK_BRANDING: Branding = {
  product_name: "Mail Safehouse",
  tagline: "Microsoft 365 backup",
  primary_color: "#2563eb",
  accent_color: "#0d9488",
  default_theme: "system",
  default_language: "auto",
  login_message: "",
  support_email: "",
  support_url: null,
  email_footer: "",
  logo_url: null,
  logo_dark_url: null,
  favicon_url: null,
};

async function start() {
  const [branding] = await Promise.all([
    api.get<Branding>("/branding").catch(() => FALLBACK_BRANDING),
    loadPolyfills(),
  ]);
  // The language is fixed before the app's modules load, so module-level
  // tables and formatters are created in it.
  await startLanguage(resolveLanguage(branding.default_language));
  const { App } = await import("./App");
  applyBranding(branding);
  installFormA11y();
  const root = document.getElementById("root");
  if (!root) return;
  createRoot(root).render(
    <StrictMode>
      <App initialBranding={branding} />
    </StrictMode>,
  );
}

void start();
