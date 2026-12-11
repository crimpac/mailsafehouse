/** Countdown helpers for the setup wizard's sign-in session. */

/** Screen readers hear the time left only at these minutes. */
export const ANNOUNCE_AT = [10, 5, 1];

/** Milliseconds as m:ss, rounding up so 0:00 means the time is over. */
export function mmss(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/** The thresholds already reached with this much time left. */
export function reached(leftMs: number): number[] {
  return ANNOUNCE_AT.filter((m) => leftMs <= m * 60_000);
}

/**
 * The minute mark to announce now, if any: the lowest threshold reached that
 * has not been announced. Marks passed together (a sleeping laptop) give one
 * announcement, of the lowest.
 */
export function toAnnounce(leftMs: number, announced: ReadonlySet<number>): number | null {
  if (leftMs <= 0) return null;
  const fresh = reached(leftMs).filter((m) => !announced.has(m));
  return fresh.length ? Math.min(...fresh) : null;
}
