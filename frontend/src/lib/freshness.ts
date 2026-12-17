export const STALE_AFTER_SECONDS = 86400;

export interface Freshness {
  label: string;
  stale: boolean;
  unknown: boolean;
}

const plural = (n: number, unit: string) => `${n} ${unit}${n === 1 ? '' : 's'} ago`;

export function describeFreshness(ageSeconds: number | null | undefined): Freshness {
  if (ageSeconds == null || Number.isNaN(ageSeconds)) {
    return { label: 'unknown', stale: false, unknown: true };
  }
  const age = Math.max(0, ageSeconds);
  const stale = age > STALE_AFTER_SECONDS;

  if (age < 60) return { label: 'just now', stale, unknown: false };
  if (age < 3600) return { label: plural(Math.round(age / 60), 'minute'), stale, unknown: false };
  if (age < STALE_AFTER_SECONDS) {
    return { label: plural(Math.round(age / 3600), 'hour'), stale, unknown: false };
  }
  return { label: plural(Math.floor(age / STALE_AFTER_SECONDS), 'day'), stale, unknown: false };
}
