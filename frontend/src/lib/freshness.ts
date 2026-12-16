/**
 * describeFreshness — how old is the data behind an AI narrative?
 *
 * Why this exists: the Executive briefing rendered two raw timestamps
 * ("Generated <today> · data as of <six days ago>") and left the reader to
 * subtract them. A six-day-old set of numbers therefore read as current, sat
 * beside the page's own live KPIs. An age, plainly stated, is what makes the
 * difference visible — and `stale` is what earns the Regenerate button its
 * prominence.
 *
 * Threshold: 24h. The Revenue Controller snapshots nightly (the RD §G.3
 * cadence), so anything inside a day is the expected rhythm; past that, the
 * briefing is behind the book and the reader should know before they quote it.
 */
export const STALE_AFTER_SECONDS = 86400;

export interface Freshness {
  /** Human age, e.g. "3 hours ago", "6 days ago", "just now", "unknown". */
  label: string;
  /** True when the underlying data is older than the nightly cadence. */
  stale: boolean;
  /** True when no age was supplied — never rendered as fresh. */
  unknown: boolean;
}

const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'} ago`;

export function describeFreshness(ageSeconds: number | null | undefined): Freshness {
  if (ageSeconds == null || Number.isNaN(ageSeconds)) {
    return { label: 'unknown', stale: false, unknown: true };
  }
  // Clock skew between browser and server must not produce "-2 minutes ago".
  const age = Math.max(0, ageSeconds);
  const stale = age > STALE_AFTER_SECONDS;

  if (age < 60) return { label: 'just now', stale, unknown: false };
  if (age < 3600) return { label: plural(Math.round(age / 60), 'minute'), stale, unknown: false };
  if (age < STALE_AFTER_SECONDS) {
    return { label: plural(Math.round(age / 3600), 'hour'), stale, unknown: false };
  }
  return { label: plural(Math.floor(age / STALE_AFTER_SECONDS), 'day'), stale, unknown: false };
}
