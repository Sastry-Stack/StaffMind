import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  formatDate,
  formatDateTime,
  formatDateTimeWithZone,
  formatTime,
  formatTimeWithSeconds,
  getUserTimeZone,
  instantRangeToUtc,
  localDayISO,
  localInputToUtc,
  localTodayISO,
  setUserTimeZone,
  subscribeUserTimeZone,
  utcLabel,
  utcToLocalInput,
} from './format';


afterEach(() => setUserTimeZone(null));

describe('formatDate — calendar dates are NEVER tz-shifted (Bucket B)', () => {
  it('renders a date-only string as the same calendar day in every zone', () => {
    setUserTimeZone('Asia/Kolkata');
    expect(formatDate('2026-03-05')).toBe('March 5, 2026');
    setUserTimeZone('America/New_York');
    expect(formatDate('2026-03-05')).toBe('March 5, 2026');
    setUserTimeZone('Pacific/Kiritimati');
    expect(formatDate('2026-03-05')).toBe('March 5, 2026');
  });
});

describe('formatDate — an INSTANT localizes to the preference zone (Bucket A)', () => {
  it('resolves the date in the user zone at a boundary instant', () => {
    const instant = '2026-07-01T02:00:00Z';
    setUserTimeZone('America/New_York');
    expect(formatDate(instant)).toBe('June 30, 2026');
    setUserTimeZone('Asia/Kolkata');
    expect(formatDate(instant)).toBe('July 1, 2026');
  });
});

describe('formatDateTime — instants render in the preference zone', () => {
  it('shows the same instant as each zone wall-clock', () => {
    const instant = '2026-07-01T09:00:00Z';
    setUserTimeZone('Asia/Kolkata');
    expect(formatDateTime(instant)).toBe('July 1, 2026 at 2:30 PM');
    setUserTimeZone('America/New_York');
    expect(formatDateTime(instant)).toBe('July 1, 2026 at 5:00 AM');
  });

  it('applies DST (winter EST vs summer EDT)', () => {
    setUserTimeZone('America/New_York');
    expect(formatDateTime('2026-01-15T15:00:00Z')).toBe('January 15, 2026 at 10:00 AM');
    expect(formatDateTime('2026-07-15T15:00:00Z')).toBe('July 15, 2026 at 11:00 AM');
  });
});

describe('formatters — robustness + default', () => {
  it('returns em-dash for missing/invalid', () => {
    expect(formatDate(null)).toBe('—');
    expect(formatDate('')).toBe('—');
    expect(formatDateTime(undefined)).toBe('—');
    expect(formatDateTime('not-a-date')).toBe('—');
  });

  it('setUserTimeZone(null) reverts to the device zone', () => {
    setUserTimeZone('Asia/Kolkata');
    expect(getUserTimeZone()).toBe('Asia/Kolkata');
    setUserTimeZone(null);
    expect(getUserTimeZone()).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
  });

  it('ignores an invalid zone and keeps the last good one', () => {
    setUserTimeZone('Asia/Kolkata');
    setUserTimeZone('Not/AZone');
    expect(getUserTimeZone()).toBe('Asia/Kolkata');
  });
});

describe('instantRangeToUtc — local day range → UTC instant bounds (filters)', () => {
  it('maps an IST day to the correct UTC bounds', () => {
    setUserTimeZone('Asia/Kolkata');
    const { from, to } = instantRangeToUtc('2026-07-19', '2026-07-19');
    expect(from).toBe('2026-07-18T18:30:00.000Z');
    expect(to).toBe('2026-07-19T18:29:59.999Z');
  });

  it('applies DST for the start bound (EST vs EDT)', () => {
    setUserTimeZone('America/New_York');
    expect(instantRangeToUtc('2026-01-15', null).from).toBe('2026-01-15T05:00:00.000Z');
    expect(instantRangeToUtc('2026-07-15', null).from).toBe('2026-07-15T04:00:00.000Z');
  });

  it('passes null through', () => {
    setUserTimeZone('UTC');
    expect(instantRangeToUtc(null, null)).toEqual({ from: null, to: null });
  });
});

describe('localInputToUtc / utcToLocalInput — datetime-local round-trip', () => {
  it('interprets a typed local time in the user zone and stores UTC', () => {
    setUserTimeZone('Asia/Kolkata');
    expect(localInputToUtc('2026-07-01T14:30')).toBe('2026-07-01T09:00:00.000Z');
  });

  it('round-trips UTC → local input → UTC without drift', () => {
    setUserTimeZone('America/New_York');
    const utc = '2026-07-01T18:30:00.000Z';
    const local = utcToLocalInput(utc);
    expect(local).toBe('2026-07-01T14:30');
    expect(localInputToUtc(local)).toBe(utc);
  });

  it('handles empty/invalid', () => {
    expect(localInputToUtc('')).toBeNull();
    expect(localInputToUtc('nope')).toBeNull();
    expect(utcToLocalInput(null)).toBe('');
  });
});

describe('localDayISO — an instant\'s calendar day IN the preference zone', () => {
  it('resolves the in-zone day at a boundary instant (bucketing frame)', () => {
    const instant = '2026-07-18T20:00:00Z';
    setUserTimeZone('Asia/Kolkata');
    expect(localDayISO(instant)).toBe('2026-07-19');
    setUserTimeZone('UTC');
    expect(localDayISO(instant)).toBe('2026-07-18');
  });

  it('agrees with localTodayISO for "now" so Today/Yesterday cannot contradict', () => {
    setUserTimeZone('America/New_York');
    expect(localDayISO(new Date())).toBe(localTodayISO());
  });
});

describe('formatDateTime / formatTime — calendar-date guard (no day-shift)', () => {
  it('does not day-shift a date-only string in a behind-UTC zone', () => {
    setUserTimeZone('America/New_York');
    expect(formatDateTime('2026-07-18')).toBe('July 18, 2026');
    expect(formatTime('2026-07-18')).toBe('—');
  });
});

describe('formatTimeWithSeconds — second precision, same zone discipline', () => {
  it('renders the instant to the second in the user zone', () => {
    setUserTimeZone('America/New_York');
    expect(formatTimeWithSeconds('2026-07-18T18:30:07Z')).toBe('2:30:07 PM');
    setUserTimeZone('Asia/Kolkata');
    expect(formatTimeWithSeconds('2026-07-18T18:30:07Z')).toBe('12:00:07 AM');
  });

  it('keeps the calendar-date guard — a day has no time to show', () => {
    setUserTimeZone('America/New_York');
    expect(formatTimeWithSeconds('2026-07-18')).toBe('—');
  });

  it('returns the shared placeholder for missing/invalid input', () => {
    expect(formatTimeWithSeconds(null)).toBe('—');
    expect(formatTimeWithSeconds('')).toBe('—');
    expect(formatTimeWithSeconds('not-a-date')).toBe('—');
  });
});

describe('subscribeUserTimeZone — notifies views on a real change', () => {
  it('fires only when the effective zone changes', () => {
    const cb = vi.fn();
    const unsub = subscribeUserTimeZone(cb);
    setUserTimeZone('Asia/Kolkata');
    setUserTimeZone('Asia/Kolkata');
    setUserTimeZone('America/New_York');
    unsub();
    setUserTimeZone('UTC');
    expect(cb).toHaveBeenCalledTimes(2);
  });
});

describe('midnight boundary is stable (hourCycle h23, no \'24\' skew)', () => {
  it('round-trips a local midnight without a day slip', () => {
    setUserTimeZone('America/New_York');
    const utc = localInputToUtc('2026-07-18T00:00');
    expect(utc).toBe('2026-07-18T04:00:00.000Z');
    expect(utcToLocalInput(utc)).toBe('2026-07-18T00:00');
  });
});

describe('audit display — local + zone + UTC alongside', () => {
  it('formatDateTimeWithZone appends the DST-correct zone abbrev', () => {
    setUserTimeZone('America/New_York');
    expect(formatDateTimeWithZone('2026-07-01T18:30:00Z')).toBe('July 1, 2026 at 2:30 PM EDT');
    expect(formatDateTimeWithZone('2026-01-15T15:00:00Z')).toBe('January 15, 2026 at 10:00 AM EST');
  });

  it('formatDateTimeWithZone appends a zone label for non-US zones', () => {
    setUserTimeZone('Asia/Kolkata');
    const instant = '2026-07-01T09:00:00Z';
    const withZone = formatDateTimeWithZone(instant);
    expect(withZone.startsWith(formatDateTime(instant))).toBe(true);
    expect(withZone.length).toBeGreaterThan(formatDateTime(instant).length);
  });

  it('utcLabel gives the canonical UTC alongside', () => {
    expect(utcLabel('2026-07-01T18:30:00Z')).toBe('2026-07-01 18:30 UTC');
    expect(utcLabel(null)).toBe('');
  });

  it('formatDateTimeWithZone is em-dash for missing', () => {
    expect(formatDateTimeWithZone(null)).toBe('—');
  });
});
