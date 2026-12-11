/**
 * Minimal client-side router on the History API (the app has a handful of
 * flat routes, so a routing library would be mostly unused weight).
 */
import { type AnchorHTMLAttributes, type MouseEvent, useSyncExternalStore } from "react";

const listeners = new Set<() => void>();

// The page just moved to in-app (or by Back/Forward): until the user presses a
// key or the pointer, that page's heading takes focus whenever it (re)appears,
// e.g. once more after loading, so screen readers announce the new page. Not
// set on first load.
let focusPath: string | null = null;
window.addEventListener("popstate", () => {
  focusPath = location.pathname;
});
for (const type of ["keydown", "pointerdown"])
  document.addEventListener(type, () => (focusPath = null), { capture: true });

/** Whether the heading of the page at `path` should take focus now. */
export function headingWantsFocus(path: string): boolean {
  return focusPath === path;
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  window.addEventListener("popstate", fn);
  return () => {
    listeners.delete(fn);
    window.removeEventListener("popstate", fn);
  };
}

/** Go to `to` (path plus optional query) without reloading. */
export function navigate(to: string, { replace = false } = {}): void {
  if (to === location.pathname + location.search) return;
  if (replace) history.replaceState(null, "", to);
  else history.pushState(null, "", to);
  focusPath = location.pathname;
  for (const fn of listeners) fn();
  window.scrollTo(0, 0);
}

/** The current path, re-rendering on navigation. */
export function usePath(): string {
  return useSyncExternalStore(subscribe, () => location.pathname);
}

/** The current query string parameters. */
export function useSearchParams(): URLSearchParams {
  const search = useSyncExternalStore(subscribe, () => location.search);
  return new URLSearchParams(search);
}

type LinkProps = AnchorHTMLAttributes<HTMLAnchorElement> & { to: string };

/** An in-app link: a real `<a href>` that navigates client-side on a plain click. */
export function Link({ to, onClick, ...rest }: LinkProps) {
  const handle = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
      return;
    e.preventDefault();
    navigate(to);
  };
  return <a href={to} onClick={handle} {...rest} />;
}
