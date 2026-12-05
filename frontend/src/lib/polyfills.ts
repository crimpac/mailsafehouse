/**
 * Load polyfills only where the browser lacks the feature:
 * - Popover API (toasts), Baseline 2025.
 * - `<input type="checkbox" switch>` (Safari only so far); the polyfill adds
 *   role="switch" and switch styling to the same checkbox.
 */
export async function loadPolyfills(): Promise<void> {
  const jobs: Promise<unknown>[] = [];
  if (!Object.hasOwn(HTMLElement.prototype, "popover")) {
    jobs.push(import("@oddbird/popover-polyfill"));
  }
  if (!("switch" in HTMLInputElement.prototype)) {
    jobs.push(import("input-switch-polyfill"));
  }
  await Promise.allSettled(jobs);
}
