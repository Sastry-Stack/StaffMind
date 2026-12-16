import { describe, expect, it } from 'vitest';

import { describeFreshness } from './freshness';

const HOUR = 3600;
const DAY = 86400;

describe('describeFreshness — the age of the data behind an AI narrative', () => {
  it('says "just now" for a review that has only just run', () => {
    const f = describeFreshness(20);
    expect(f.label).toBe('just now');
    expect(f.stale).toBe(false);
  });

  it('reads as current within the nightly cadence', () => {
    // The Revenue Controller snapshots nightly, so anything inside a day is
    // expected, not a problem worth shouting about.
    expect(describeFreshness(3 * HOUR).stale).toBe(false);
    expect(describeFreshness(3 * HOUR).label).toBe('3 hours ago');
    expect(describeFreshness(HOUR).label).toBe('1 hour ago');
    expect(describeFreshness(23 * HOUR).stale).toBe(false);
  });

  it('flags anything past a day as stale — the reported six-day case', () => {
    const f = describeFreshness(6 * DAY);
    expect(f.label).toBe('6 days ago');
    expect(f.stale).toBe(true);
  });

  it('singularises one day', () => {
    expect(describeFreshness(DAY + 60).label).toBe('1 day ago');
    expect(describeFreshness(DAY + 60).stale).toBe(true);
  });

  it('rounds minutes for a sub-hour age', () => {
    expect(describeFreshness(5 * 60).label).toBe('5 minutes ago');
    expect(describeFreshness(60).label).toBe('1 minute ago');
  });

  it('is honest when the age is unknown rather than claiming freshness', () => {
    // A missing age must never render as "just now" — that would assert
    // currency we cannot back.
    for (const v of [null, undefined, Number.NaN]) {
      const f = describeFreshness(v as number | null | undefined);
      expect(f.label).toBe('unknown');
      expect(f.stale).toBe(false);
      expect(f.unknown).toBe(true);
    }
  });

  it('treats a negative age (clock skew) as just now, never a negative label', () => {
    const f = describeFreshness(-30);
    expect(f.label).toBe('just now');
    expect(f.stale).toBe(false);
  });
});
