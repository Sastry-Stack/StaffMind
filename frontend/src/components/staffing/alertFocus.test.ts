/**
 * The alert link and the page that reads it are ONE module (alertFocus), so
 * the link an alert writes is exactly what the opportunity page outlines.
 */
import { describe, expect, it } from 'vitest';
import type { StaffingAttentionItem } from '@/lib/api/endpoints';
import { alertHref, daysUntil, endsInLabel, readAlertFocus, waitingLabel } from './alertFocus';

const item = (over: Partial<StaffingAttentionItem>): StaffingAttentionItem => ({
  kind: 'rolloff', label: 'Roll-off < 30 d', severity: 'medium', detail: '1 person ends 2026-12-30', days: 19,
  money: null, step: '', owner_user_id: 'u1', owner_name: 'Arjun Kumar', owner_cohort: null,
  requirement_id: 'req-8', role_id: 'role-2', position_ids: ['p1'], ...over,
});

describe('alertFocus', () => {
  it('a roll-off opens the opportunity at its role and ending positions, and reads back the same', () => {
    const href = alertHref(item({}))!;
    expect(href).toBe('/requirements?requirement_id=req-8&focus=rolloff&role=role-2&positions=p1&days=19');
    const f = readAlertFocus(new URL(href, 'http://x').searchParams)!;
    expect(f.kind).toBe('rolloff');
    expect(f.roleId).toBe('role-2');
    expect([...f.positionIds]).toEqual(['p1']);
    expect(f.days).toBe(19);
  });

  it('an alert with no opportunity links nowhere (no person alerts since 2026-12-14)', () => {
    expect(alertHref(item({ kind: 'role_aging', requirement_id: undefined }))).toBeNull();
  });

  it('an ordinary opportunity link has no focus, and an unknown focus is ignored', () => {
    expect(readAlertFocus(new URLSearchParams('requirement_id=r'))).toBeNull();
    expect(readAlertFocus(new URLSearchParams('requirement_id=r&focus=whatever'))).toBeNull();
  });

  it('says how long, in words', () => {
    const today = new Date(2026, 11, 11);
    expect(daysUntil('2026-12-30', today)).toBe(19);
    expect(endsInLabel('2026-12-12', today)).toBe('Ends in 1 day');
    expect(endsInLabel('2026-12-11', today)).toBe('Ends today');
    expect(waitingLabel(8)).toBe('Waiting 8 days for feedback');
  });
});
