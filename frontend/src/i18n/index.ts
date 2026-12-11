/**
 * Translation.
 *
 * The language is chosen once, before the app is loaded (see main.tsx), and
 * changing it reloads the page. So `t()` can be called anywhere, including
 * module-level tables, and every Intl formatter sees the right locale.
 *
 * Messages are ICU MessageFormat: `t("jobs.count", "{n, plural, one {# job} other {# jobs}}", { n })`.
 * Write whole sentences with placeholders; never assemble sentences from
 * pieces, since word order and plurals differ by language. The id and the
 * English text must be string literals: `npm run i18n` extracts them into
 * src/locales/en.json, which translators work from.
 */
import type { MessageFormatElement } from "@formatjs/icu-messageformat-parser";
import type { ReactNode } from "react";
import { createIntl, createIntlCache, type IntlShape } from "react-intl";

export type LanguageCode = "en" | "es" | "fr";
/** Offered languages, with their names in their own language (never translated). */
export const LANGUAGES: { code: LanguageCode; name: string }[] = [
  { code: "en", name: "English" },
  { code: "es", name: "Español" },
  { code: "fr", name: "Français" },
];
/** Languages whose translation has not yet been reviewed by a native speaker. */
export const BETA_LANGUAGES: LanguageCode[] = ["es", "fr"];
/** Test-only pseudo-language: accented, ~35% longer, bracketed. */
export const PSEUDO = "en-XA";
const RTL = new Set(["ar", "fa", "he", "ur"]);
const STORAGE_KEY = "mailsafehouse.lang";
/** Where browsers from before the rename keep it: still read, removed on the next change. */
const OLD_STORAGE_KEY = "s365b.lang";

type Messages = Record<string, string> | Record<string, MessageFormatElement[]>;
type Values = Record<string, ReactNode | ((chunks: ReactNode[]) => ReactNode)>;

const cache = createIntlCache();
let intl: IntlShape = createIntl({ locale: "en", defaultLocale: "en", messages: {} }, cache);
let current = "en";

/** The active locale, for Intl formatters (`new Intl.DateTimeFormat(locale(), …)`). */
export function locale(): string {
  return current === PSEUDO ? "en" : current;
}

/** The active language code (or the pseudo-language). */
export function language(): string {
  return current;
}

/** The user's own choice on this browser, if any. */
export function storedLanguage(): string | null {
  const v = localStorage.getItem(STORAGE_KEY) ?? localStorage.getItem(OLD_STORAGE_KEY);
  return v && (v === PSEUDO || LANGUAGES.some((l) => l.code === v)) ? v : null;
}

/** Remember (null: forget) the user's choice and reload in that language. */
export function setStoredLanguage(code: string | null): void {
  if (code) localStorage.setItem(STORAGE_KEY, code);
  else localStorage.removeItem(STORAGE_KEY);
  localStorage.removeItem(OLD_STORAGE_KEY);
  window.location.reload();
}

/** Pick the language: ?lang=, the user's choice, the organization default, the browser, English. */
export function resolveLanguage(orgDefault: string): string {
  const query = new URLSearchParams(window.location.search).get("lang");
  if (query && (query === PSEUDO || LANGUAGES.some((l) => l.code === query))) return query;
  const stored = storedLanguage();
  if (stored) return stored;
  if (orgDefault !== "auto" && LANGUAGES.some((l) => l.code === orgDefault)) return orgDefault;
  for (const tag of navigator.languages ?? [navigator.language]) {
    const primary = tag.toLowerCase().split("-")[0] ?? "";
    if (LANGUAGES.some((l) => l.code === primary)) return primary;
  }
  return "en";
}

async function load(code: string): Promise<Messages> {
  switch (code) {
    case "es":
      return (await import("../locales/es.json")).default;
    case "fr":
      return (await import("../locales/fr.json")).default;
    case PSEUDO:
      return (await import("../locales/en-XA.json")).default as unknown as Messages;
    default:
      return {}; // English is the text in the code.
  }
}

/** Load a language and make it active. Call before the app is imported. */
export async function startLanguage(code: string): Promise<void> {
  const messages = await load(code).catch(() => ({}));
  current = code;
  intl = createIntl(
    {
      locale: locale(),
      defaultLocale: "en",
      messages,
      onError: (err) => {
        if (import.meta.env.DEV) console.warn(err.message);
      },
    },
    cache,
  );
  const root = document.documentElement;
  root.lang = code;
  root.dir = RTL.has(code.split("-")[0] ?? "") ? "rtl" : "ltr";
}

/** A translated string. */
export function t(id: string, message: string, values?: Record<string, string | number | Date | null | undefined>): string {
  return intl.formatMessage({ id, defaultMessage: message }, values as Record<string, string>);
}

/** A translated message with markup: `tx("x", "See <link>alerts</link>", { link: (c) => <Link …>{c}</Link> })`. */
export function tx(id: string, message: string, values: Values): ReactNode {
  return intl.formatMessage({ id, defaultMessage: message }, values) as ReactNode;
}

/** Format a list ("a, b and c") in the active language. */
export function list(items: string[], type: "conjunction" | "disjunction" = "conjunction"): string {
  return intl.formatList(items, { type }) as string;
}
