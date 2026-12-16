/**
 * Today's Meetings cards open the Activities list filtered to the meetings
 * they count (2026-12-14, Manny's review). ONE module WRITES the link (the
 * cards) and READS it (the Activities page), so the two cannot drift - the
 * same pattern as alertFocus. The server applies the filters with the same
 * period rule the cards are counted by, so the list's total is the card's
 * number.
 */
/** The Today page's Period dropdown (item 3, 2026-12-14): the cards and the
 *  list they open use the same period. */
export type MeetingsPeriod = 'week' | 'month' | 'quarter' | 'year' | 'all';
const PERIODS: MeetingsPeriod[] = ['week', 'month', 'quarter', 'year', 'all'];

/** "this month", "all time" - how every Today card says its period. */
export const periodWords = (p: string): string => (p === 'all' ? 'all time' : `this ${p}`);

export interface MeetingsFilter {
  period: MeetingsPeriod;
  /** Net-new only: the AE scorecard's rule (source = net-new lead list). */
  newOnly: boolean;
  /** Only the viewer's own meetings (an Account Executive's cards). */
  mine: boolean;
}

export const NET_NEW_SOURCE = 'net_new_lead_list';

export const meetingsHref = (f: MeetingsFilter): string => {
  const p = new URLSearchParams({ meetings: f.period });
  if (f.newOnly) p.set('new', '1');
  if (f.mine) p.set('mine', '1');
  return `/activities?${p.toString()}`;
};

export const readMeetingsFilter = (params: URLSearchParams): MeetingsFilter | null => {
  const period = params.get('meetings') as MeetingsPeriod | null;
  if (!period || !PERIODS.includes(period)) return null;
  return { period, newOnly: params.get('new') === '1', mine: params.get('mine') === '1' };
};

/** The query the Activities list sends for a filter. */
export const meetingsQuery = (f: MeetingsFilter): Record<string, string | boolean> => ({
  activity_type: 'meeting',
  period: f.period,
  ...(f.newOnly ? { meeting_source: NET_NEW_SOURCE } : {}),
  ...(f.mine ? { mine: true } : {}),
});

/** "Your new meetings this week" - the chip over the filtered list. */
export const meetingsLabel = (f: MeetingsFilter): string =>
  `${f.mine ? 'Your ' : ''}${f.newOnly ? (f.mine ? 'new meetings' : 'New meetings') : (f.mine ? 'meetings' : 'Meetings')} ${periodWords(f.period)}`;
