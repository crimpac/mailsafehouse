/**
 * Applies branding to the page: colours (as CSS custom properties), the
 * light/dark preference, favicon and document title.
 */
import type { Branding } from "./api";
import { readableOn } from "./color";

export type ThemeChoice = "system" | "light" | "dark";
const STORAGE_KEY = "mailsafehouse.theme";
/** Where browsers from before the rename keep it: still read, removed on the next change. */
const OLD_STORAGE_KEY = "s365b.theme";

/** The user's own theme choice, if they made one on this browser. */
export function storedTheme(): ThemeChoice | null {
  const v = localStorage.getItem(STORAGE_KEY) ?? localStorage.getItem(OLD_STORAGE_KEY);
  return v === "light" || v === "dark" || v === "system" ? v : null;
}

/** Remember (or with null, forget) the user's theme choice and apply it. */
export function setStoredTheme(choice: ThemeChoice | null, fallback: ThemeChoice): void {
  if (choice) localStorage.setItem(STORAGE_KEY, choice);
  else localStorage.removeItem(STORAGE_KEY);
  localStorage.removeItem(OLD_STORAGE_KEY);
  applyTheme(choice ?? fallback);
}

/**
 * Set the page colour scheme. "system" follows the OS; CSS `light-dark()`
 * tokens and native controls adapt from `color-scheme`.
 */
export function applyTheme(choice: ThemeChoice): void {
  const root = document.documentElement;
  if (choice === "system") delete root.dataset.theme;
  else root.dataset.theme = choice;
}

/** Push branding into CSS variables, favicon and title. */
export function applyBranding(b: Branding): void {
  const s = document.documentElement.style;
  s.setProperty("--brand", b.primary_color);
  s.setProperty("--brand-accent", b.accent_color);
  // Fallback for browsers without contrast-color(); styles.css prefers the native function.
  s.setProperty("--on-brand", readableOn(b.primary_color));
  s.setProperty("--on-brand-accent", readableOn(b.accent_color));
  applyTheme(storedTheme() ?? b.default_theme);

  const icon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
  if (icon) icon.href = b.favicon_url ?? "/favicon.svg";
  document.title = b.product_name;
}

/** Title for a page: "Page · Product". */
export function pageTitle(page: string, product: string): string {
  return page ? `${page} · ${product}` : product;
}
