import { t } from "../i18n";

/**
 * Keeps form fields' ARIA state in step with the CSS `:user-invalid` state,
 * so errors are shown and announced only after the user has finished with a
 * field (or tried to submit).
 *
 * Each field names its error message element in `data-error`; that id is
 * listed in `aria-describedby` only while the error is shown. Errors that
 * appear on blur are announced through one polite live region.
 */

const supportsUserInvalid = CSS.supports("selector(:user-invalid)");
const dirty = new WeakMap<Element, { typed: boolean; left: boolean }>();

function isUserInvalid(el: HTMLInputElement): boolean {
  if (supportsUserInvalid) return el.matches(":user-invalid");
  const state = dirty.get(el);
  return !!state && state.left && state.typed && !el.validity.valid;
}

function linkError(el: HTMLElement, shown: boolean): void {
  const errorId = el.dataset.error;
  if (!errorId) return;
  const ids = (el.getAttribute("aria-describedby") ?? "")
    .split(/\s+/)
    .filter((id) => id && id !== errorId);
  if (shown) ids.push(errorId);
  if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
  else el.removeAttribute("aria-describedby");
}

/** Install the document-wide listeners once at startup. */
export function installFormA11y(): void {
  const announcer = document.createElement("div");
  announcer.setAttribute("aria-live", "polite");
  announcer.className = "visually-hidden";
  document.body.append(announcer);
  let timer: number | undefined;
  const announced = new WeakSet<Element>();
  const flagged = new WeakSet<Element>();

  const announce = (el: HTMLInputElement) => {
    const error = el.dataset.error && document.getElementById(el.dataset.error);
    if (!error) return;
    const label = el.labels?.[0]?.textContent?.trim();
    clearTimeout(timer);
    announcer.textContent = "";
    timer = window.setTimeout(() => {
      const text = error.textContent?.trim() ?? "";
      announcer.textContent = label ? t("form.errorAnnounce", "{label}: {error}", { label, error: text }) : text;
    }, 500);
  };

  const sync = (target: EventTarget | null, speak = false) => {
    if (!(target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) return;
    const el = target as HTMLInputElement;
    const invalid = isUserInvalid(el);
    el.classList.toggle("user-invalid-fallback", !supportsUserInvalid && invalid);
    if (invalid) {
      if (speak && !announced.has(el)) {
        announce(el);
        announced.add(el);
      }
      el.setAttribute("aria-invalid", "true");
      linkError(el, true);
      flagged.add(el);
    } else if (flagged.has(el) || el.getAttribute("aria-invalid") !== "true") {
      el.setAttribute("aria-invalid", "false");
      linkError(el, false);
      flagged.delete(el);
      announced.delete(el);
    }
  };

  const mark = (el: EventTarget | null, key: "typed" | "left") => {
    if (supportsUserInvalid || !(el instanceof Element)) return;
    const state = dirty.get(el) ?? { typed: false, left: false };
    state[key] = true;
    dirty.set(el, state);
  };

  document.addEventListener(
    "blur",
    (e) => {
      mark(e.target, "left");
      sync(e.target, true);
    },
    true,
  );
  document.addEventListener("input", (e) => {
    mark(e.target, "typed");
    if (e.target instanceof Element && e.target.hasAttribute("aria-invalid")) sync(e.target);
  });
  document.addEventListener("change", (e) => sync(e.target, true), true);
  document.addEventListener(
    "invalid",
    (e) => {
      mark(e.target, "typed");
      mark(e.target, "left");
      if (e.target instanceof Element) announced.add(e.target);
      sync(e.target);
    },
    true,
  );
}
