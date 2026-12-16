/**
 * Alert → the exact item (2026-12-11).
 *
 * "Needs your attention" alerts open the place they are about and outline it:
 *   roll-off       → the opportunity, at the role, the ENDING positions outlined,
 *                    "Ends in N days" on each;
 *   feedback stall → the opportunity, at the role, the INTERVIEWED positions
 *                    outlined, "Waiting N days for feedback";
 *   role aging     → the opportunity, the ROLE card outlined,
 *                    "No submittals in N days";
 *
 * ONE module writes the link (the alert) and reads it (the page), so the two
 * cannot drift apart. The positions an alert is about come from the server
 * (`position_ids` on the attention item) - the page never re-derives them.
 */
import { createContext, useContext } from 'react';
import type { StaffingAttentionItem } from '@/lib/api/endpoints';

export type FocusKind = 'rolloff' | 'feedback_stall' | 'role_aging';

export type AlertFocus = {
  kind: FocusKind;
  roleId: string | null;
  positionIds: Set<string>;
  /** The alert's day count (waiting / without submittals). */
  days: number | null;
};

const KINDS: FocusKind[] = ['rolloff', 'feedback_stall', 'role_aging'];

/** The link an attention alert opens: the opportunity, role and positions. */
export const alertHref = (i: StaffingAttentionItem): string | null => {
  if (!i.requirement_id) return null;
  const p = new URLSearchParams({ requirement_id: i.requirement_id, focus: i.kind });
  if (i.role_id) p.set('role', i.role_id);
  if (i.position_ids?.length) p.set('positions', i.position_ids.join(','));
  if (i.days != null) p.set('days', String(i.days));
  return `/requirements?${p.toString()}`;
};

/** What the opportunity page should outline, from its own URL. */
export const readAlertFocus = (params: URLSearchParams): AlertFocus | null => {
  const kind = params.get('focus') as FocusKind | null;
  if (!kind || !KINDS.includes(kind)) return null;
  const days = params.get('days');
  return {
    kind,
    roleId: params.get('role'),
    positionIds: new Set((params.get('positions') ?? '').split(',').filter(Boolean)),
    days: days != null && days !== '' && Number.isFinite(Number(days)) ? Number(days) : null,
  };
};

export const AlertFocusContext = createContext<AlertFocus | null>(null);
export const useAlertFocus = () => useContext(AlertFocusContext);

/** The outline an alerted item carries - like a selected row. */
export const FOCUS_RING = 'bg-primary/5 outline outline-2 -outline-offset-2 outline-primary';

const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`;

/** Whole days from today (local) to an ISO date; negative when past. */
export const daysUntil = (iso: string, today = new Date()): number => {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number);
  const end = Date.UTC(y, m - 1, d);
  const now = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.round((end - now) / 86_400_000);
};

export const endsInLabel = (iso: string, today?: Date): string => {
  const n = daysUntil(iso, today);
  return n <= 0 ? 'Ends today' : `Ends in ${plural(n, 'day')}`;
};

export const waitingLabel = (days: number | null): string =>
  days == null ? 'Waiting for feedback' : `Waiting ${plural(days, 'day')} for feedback`;

export const noSubmittalsLabel = (days: number | null): string =>
  days == null ? 'No submittals yet' : `No submittals in ${plural(days, 'day')}`;
