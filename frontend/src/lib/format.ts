/**
 * Shared currency / number / date formatting helpers.
 *
 * Moved out of `src/data/demoData.ts` so wired pages no longer need to import
 * from the demo-data module. The demoData file may still re-export these for
 * legacy callers, but new code should import from here.
 */
export type Currency =
  | 'USD'
  | 'EUR'
  | 'GBP'
  | 'JPY'
  | 'AUD'
  | 'CAD'
  | 'CHF'
  | 'INR';

export const currencySymbols: Record<Currency, string> = {
  USD: '$',
  EUR: '€',
  GBP: '£',
  JPY: '¥',
  AUD: 'A$',
  CAD: 'C$',
  CHF: 'CHF',
  INR: '₹',
};

export const formatCurrency = (value: number, currency: Currency = 'USD') => {
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    maximumFractionDigits: 0,
  }).format(value);
};

export const formatCurrencyShort = (
  value: number,
  currency: Currency = 'USD',
) => {
  const sym = currencySymbols[currency];
  if (value >= 1_000_000) return `${sym}${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${sym}${(value / 1_000).toFixed(0)}K`;
  return `${sym}${value}`;
};

// Money is never FX-converted on the client — all currency math goes through
// the backend FxRateService (CLAUDE.md rule 5). No client-side rate table.

/** THE money renderer for server payloads: parses the string/number the
 *  API sends and formats with the right symbol, guarding unknown currency
 *  codes (falls back to USD styling). Replaces the per-page `fmtMoney`
 *  clones that printed "USD 1.2M" on one page and "$1,200,000" on its
 *  sibling for the SAME payload (rule 12: one formatter). */
export const formatMoney = (
  raw: string | number | null | undefined,
  currency = 'USD',
): string => {
  const n = typeof raw === 'number' ? raw : parseFloat(String(raw ?? '0'));
  if (!Number.isFinite(n)) return '—';
  const c: Currency = (Object.keys(currencySymbols) as Currency[]).includes(
    currency as Currency,
  )
    ? (currency as Currency)
    : 'USD';
  return formatCurrency(n, c);
};

/** Short variant of formatMoney — "$1.2M" / "$450K". */
export const formatMoneyShort = (
  raw: string | number | null | undefined,
  currency = 'USD',
): string => {
  const n = typeof raw === 'number' ? raw : parseFloat(String(raw ?? '0'));
  if (!Number.isFinite(n)) return '—';
  const c: Currency = (Object.keys(currencySymbols) as Currency[]).includes(
    currency as Currency,
  )
    ? (currency as Currency)
    : 'USD';
  return formatCurrencyShort(n, c);
};

/** THE relative-time helper ("3h ago", "2d ago") — replaces 5+ per-page
 *  clones (Today, MissionControl, NotificationCenter, ActivityTimeline,
 *  DealDetail). */
export const timeAgo = (iso: string | Date | null | undefined): string => {
  if (!iso) return '';
  const d = typeof iso === 'string' ? new Date(iso) : iso;
  const ms = Date.now() - d.getTime();
  if (!Number.isFinite(ms)) return '';
  const mins = Math.floor(ms / 60_000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  const months = Math.floor(days / 30);
  if (months < 12) return `${months}mo ago`;
  return `${Math.floor(months / 12)}y ago`;
};

// ─── Timezone preference (User Timezone Capability) ─────────────────────────
// Canonical storage is UTC; INSTANTS are displayed in the user's preference
// zone. The default is the DEVICE zone, so this is a no-op until a user
// overrides — display behaviour is unchanged for anyone who hasn't set one.
// CALENDAR DATES (date-only strings like a close/due date) are NEVER shifted:
// a day is not a moment. The preference is set once at session start from /me
// (see AuthContext) via `setUserTimeZone`.

const _deviceTz = (): string => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
};

let _userTz: string = _deviceTz();

const _isValidZone = (tz: string): boolean => {
  try {
    // Throws RangeError for an unknown IANA zone.
    new Intl.DateTimeFormat('en-US', { timeZone: tz });
    return true;
  } catch {
    return false;
  }
};

// Subscribers notified when the display zone changes, so React can re-render
// already-mounted views (dates render through a module-level zone, not props —
// see AppLayout's useSyncExternalStore, which remounts the page on change so
// the preference truly applies "everywhere", not just on the next navigation).
const _tzListeners = new Set<() => void>();

/** Subscribe to display-zone changes; returns an unsubscribe fn. */
export const subscribeUserTimeZone = (cb: () => void): (() => void) => {
  _tzListeners.add(cb);
  return () => {
    _tzListeners.delete(cb);
  };
};

/**
 * Set the logged-in user's display timezone (IANA name). `null`/empty reverts
 * to the device zone; an invalid zone is ignored (keeps the last good value).
 * Notifies subscribers only when the effective zone actually changes.
 */
export const setUserTimeZone = (tz: string | null | undefined): void => {
  const prev = _userTz;
  if (!tz) {
    _userTz = _deviceTz();
  } else if (_isValidZone(tz)) {
    _userTz = tz;
  }
  if (_userTz !== prev) _tzListeners.forEach((cb) => cb());
};

/** The timezone the app is currently displaying instants in. */
export const getUserTimeZone = (): string => _userTz;

// ─── Local ↔ UTC boundary math (for INSTANT-column filters + inputs) ─────────
// A day/time the USER means is in THEIR zone; the DB stores/filters UTC. These
// convert a local wall-clock (in the preference zone) to the UTC instant — the
// input-in edge (typed times) and the filter-bound edge (date ranges on
// created_at etc.). Calendar-date columns (close/due dates) must NOT use these.

// ms the IANA `zone` is ahead of UTC at the given UTC instant (DST-aware).
const _zoneOffsetMs = (zone: string, utcMs: number): number => {
  const dtf = new Intl.DateTimeFormat('en-US', {
    timeZone: zone, hourCycle: 'h23', // h23 = 00–23; never '24' at midnight
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
  const p: Record<string, string> = {};
  for (const part of dtf.formatToParts(new Date(utcMs))) p[part.type] = part.value;
  const h = p.hour === '24' ? 0 : Number(p.hour); // belt-and-suspenders
  const asIfUtc = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), h, Number(p.minute), Number(p.second));
  // Compare at second granularity — the formatted parts carry no ms, and zone
  // offsets are whole minutes, so drop the sub-second part of utcMs to avoid a
  // spurious skew (which would shift a .999 boundary by ~1s).
  return asIfUtc - Math.floor(utcMs / 1000) * 1000;
};

// The UTC instant whose wall-clock in `zone` is exactly y-m-d hh:mm:ss.ms.
const _zonedWallClockToUtc = (
  y: number, m: number, d: number, hh: number, mm: number, ss: number, ms: number, zone: string,
): Date => {
  const guess = Date.UTC(y, m - 1, d, hh, mm, ss, ms);
  // Refine twice so a DST-transition day resolves to the right side.
  const utc1 = guess - _zoneOffsetMs(zone, guess);
  const utc2 = guess - _zoneOffsetMs(zone, utc1);
  return new Date(utc2);
};

/** Today's calendar date (yyyy-mm-dd) in the user's preference zone. */
export const localTodayISO = (): string => {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: _userTz, year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date()); // en-CA → "YYYY-MM-DD"
  return parts;
};

/** The calendar date (yyyy-mm-dd) an INSTANT falls on IN the preference zone.
 *  Use with localTodayISO for relative-day bucketing ("Today"/"Yesterday") so
 *  the bucket and the displayed time share ONE frame (never device vs zone). */
export const localDayISO = (input: string | Date | number): string => {
  const d = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(d.getTime())) return '';
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: _userTz, year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(d);
};

/**
 * Convert an inclusive LOCAL calendar-day range (yyyy-mm-dd, in the user's zone)
 * to the UTC instant bounds for filtering an INSTANT column: [start-of-from-day,
 * end-of-to-day] as ISO-8601 UTC. null passes through. This is what the client
 * sends for created_at / updated_at / activity-time filters.
 */
export const instantRangeToUtc = (
  from: string | null,
  to: string | null,
): { from: string | null; to: string | null } => {
  const parse = (s: string): [number, number, number] => {
    const [y, m, d] = s.split('-').map(Number);
    return [y, m, d];
  };
  const fromIso = from
    ? _zonedWallClockToUtc(...parse(from), 0, 0, 0, 0, _userTz).toISOString()
    : null;
  const toIso = to
    ? _zonedWallClockToUtc(...parse(to), 23, 59, 59, 999, _userTz).toISOString()
    : null;
  return { from: fromIso, to: toIso };
};

/**
 * Convert a `datetime-local` input value (naive local wall-clock in the user's
 * zone, "YYYY-MM-DDTHH:mm") to a UTC ISO instant for storage — the input-in
 * edge. Returns null for empty/invalid.
 */
export const localInputToUtc = (value: string | null | undefined): string | null => {
  if (!value) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(value);
  if (!m) return null;
  const [, y, mo, d, hh, mm, ss] = m;
  return _zonedWallClockToUtc(
    Number(y), Number(mo), Number(d), Number(hh), Number(mm), Number(ss ?? 0), 0, _userTz,
  ).toISOString();
};

/**
 * Convert a stored UTC instant to the `datetime-local` input value ("YYYY-MM-
 * DDTHH:mm") in the user's zone — so editing a saved time shows the user's
 * wall-clock. Returns '' for empty/invalid.
 */
export const utcToLocalInput = (input: string | Date | null | undefined): string => {
  if (!input) return '';
  const d = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(d.getTime())) return '';
  const p: Record<string, string> = {};
  for (const part of new Intl.DateTimeFormat('en-US', {
    timeZone: _userTz, hourCycle: 'h23', // h23 = 00–23; never '24' at midnight
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  }).formatToParts(d)) p[part.type] = part.value;
  const hh = p.hour === '24' ? '00' : p.hour; // belt-and-suspenders
  return `${p.year}-${p.month}-${p.day}T${hh}:${p.minute}`;
};

// ─── Date formatting ────────────────────────────────────────────────────────
// One canonical format for the whole app. `formatDate` → "March 5, 2026";
// `formatDateTime` → "March 5, 2026 at 2:30 PM". `formatDate` leaves a
// calendar-date string unshifted and localizes an instant's date to the
// preference zone; `formatDateTime` always localizes the instant.

const _DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const _DATE_OPTS: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'long', day: 'numeric' };
const _DATE_SHORT_OPTS: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'short', day: 'numeric' };
const _TIME_OPTS: Intl.DateTimeFormatOptions = { hour: 'numeric', minute: '2-digit' };
const _TIME_SEC_OPTS: Intl.DateTimeFormatOptions = {
  hour: 'numeric', minute: '2-digit', second: '2-digit',
};

/** Format a date input as "March 5, 2026". Returns '—' on missing/invalid. */
export const formatDate = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    // Calendar date (Bucket B) — render the given day, never tz-shift it.
    if (typeof input === 'string' && _DATE_ONLY.test(input)) {
      const d = new Date(`${input}T00:00:00Z`);
      if (Number.isNaN(d.getTime())) return '—';
      return new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', ..._DATE_OPTS }).format(d);
    }
    // Instant (Bucket A) — the calendar date it falls on IN the user's zone.
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._DATE_OPTS }).format(d);
  } catch {
    return '—';
  }
};

/** Compact date — "Mar 5, 2026". Same date-only/instant + tz handling as
 * `formatDate`; for narrow surfaces (metric tiles) where the long month name
 * overflows. Returns '—' on missing/invalid. */
export const formatDateShort = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    if (typeof input === 'string' && _DATE_ONLY.test(input)) {
      const d = new Date(`${input}T00:00:00Z`);
      if (Number.isNaN(d.getTime())) return '—';
      return new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', ..._DATE_SHORT_OPTS }).format(d);
    }
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._DATE_SHORT_OPTS }).format(d);
  } catch {
    return '—';
  }
};

/**
 * Like formatDateTime but appends the zone abbreviation — "March 5, 2026 at
 * 2:30 PM IST". For AUDIT / provenance / cross-timezone surfaces where the zone
 * must be explicit. Pair with `utcLabel` (below) for a "UTC alongside" tooltip.
 */
export const formatDateTimeWithZone = (input: string | Date | number | null | undefined): string => {
  const base = formatDateTime(input);
  if (base === '—') return base;
  try {
    const d = input instanceof Date ? input : new Date(input as string | number);
    const zone = new Intl.DateTimeFormat('en-US', { timeZone: _userTz, timeZoneName: 'short' })
      .formatToParts(d).find((p) => p.type === 'timeZoneName')?.value;
    return zone ? `${base} ${zone}` : base;
  } catch {
    return base;
  }
};

/** The canonical UTC label for an instant — "2026-03-05 13:00 UTC". For the
 *  "UTC available alongside" affordance on audit views (e.g. a title tooltip). */
export const utcLabel = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '';
  try {
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '';
    return `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
  } catch {
    return '';
  }
};

/** Format just the time of an instant as "2:30 PM" in the user's zone. */
export const formatTime = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    // A calendar-date string (Bucket B) carries no time — don't fabricate one.
    if (typeof input === 'string' && _DATE_ONLY.test(input)) return '—';
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._TIME_OPTS }).format(d);
  } catch {
    return '—';
  }
};

/** Format a time to the SECOND — "2:30:07 PM" — in the user's zone.
 *
 *  Same timezone + Bucket-A/B discipline as `formatTime`; only the precision
 *  differs. Use where the exact instant matters (a live clock, a data-freshness
 *  stamp), not for ordinary times where seconds are noise. */
export const formatTimeWithSeconds = (
  input: string | Date | number | null | undefined,
): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    // A calendar-date string (Bucket B) carries no time — don't fabricate one.
    if (typeof input === 'string' && _DATE_ONLY.test(input)) return '—';
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._TIME_SEC_OPTS }).format(d);
  } catch {
    return '—';
  }
};

/** Format a datetime as "March 5, 2026 at 2:30 PM" in the user's zone. */
export const formatDateTime = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    // A calendar date (Bucket B) has no time — render it unshifted, no "12:00 AM".
    if (typeof input === 'string' && _DATE_ONLY.test(input)) return formatDate(input);
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    const date = new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._DATE_OPTS }).format(d);
    const time = new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._TIME_OPTS }).format(d);
    return `${date} at ${time}`;
  } catch {
    return '—';
  }
};
