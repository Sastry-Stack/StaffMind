export type MeetingsPeriod = 'week' | 'month' | 'quarter' | 'year' | 'all';
const PERIODS: MeetingsPeriod[] = ['week', 'month', 'quarter', 'year', 'all'];

export const periodWords = (p: string): string => (p === 'all' ? 'all time' : `this ${p}`);

export interface MeetingsFilter {
  period: MeetingsPeriod;
  newOnly: boolean;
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

export const meetingsQuery = (f: MeetingsFilter): Record<string, string | boolean> => ({
  activity_type: 'meeting',
  period: f.period,
  ...(f.newOnly ? { meeting_source: NET_NEW_SOURCE } : {}),
  ...(f.mine ? { mine: true } : {}),
});

export const meetingsLabel = (f: MeetingsFilter): string =>
  `${f.mine ? 'Your ' : ''}${f.newOnly ? (f.mine ? 'new meetings' : 'New meetings') : (f.mine ? 'meetings' : 'Meetings')} ${periodWords(f.period)}`;
