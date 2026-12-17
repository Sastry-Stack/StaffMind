
export const OPPORTUNITY_DRILL_PARAMS = [
  'account_id',
  'owner_user_id',
  'region_id',
  'service_offering_id',
  'has_promise',
  'open_only',
  'close_date_from',
  'close_date_to',
  'outcome_from',
  'outcome_to',
  'filter',
  'heat',
] as const;

export type OpportunityDrillParam = (typeof OPPORTUNITY_DRILL_PARAMS)[number];

export type OpenFilter =
  | 'qualifying' | 'developing' | 'proposing' | 'closing'
  | 'hot' | 'high_prob' | 'stale' | 'at_risk' | 'all';

export type ClosedFilter = 'closed_won' | 'closed_lost';

type Common = {
  accountId?: string | null;
  ownerUserId?: string | null;
  regionId?: string | null;
  serviceOfferingId?: string | null;
  heat?: string | null;
  closeFrom?: string | null;
  closeTo?: string | null;
  outcomeFrom?: string | null;
  outcomeTo?: string | null;
};

type OpenDrill = Common & {
  open: true;
  hasPromise?: boolean;
  filter?: OpenFilter;
};

type ClosedDrill = Common & {
  open?: never;
  hasPromise?: never;
  filter: ClosedFilter;
};

type PlainDrill = Common & {
  open?: never;
  hasPromise?: never;
  filter?: OpenFilter;
};

export type OppDrill = OpenDrill | ClosedDrill | PlainDrill;

const isSet = (v: unknown): boolean =>
  v !== undefined && v !== null && v !== '';

export function opportunitiesHref(d: OppDrill): string {
  const q = new URLSearchParams();
  const put = (k: OpportunityDrillParam, v: unknown) => {
    if (isSet(v)) q.set(k, String(v));
  };

  put('account_id', d.accountId);
  put('owner_user_id', d.ownerUserId);
  put('region_id', d.regionId);
  put('service_offering_id', d.serviceOfferingId);
  if (typeof (d as OpenDrill).hasPromise === 'boolean') {
    q.set('has_promise', String((d as OpenDrill).hasPromise));
  }
  if ((d as OpenDrill).open === true) q.set('open_only', 'true');
  put('close_date_from', d.closeFrom);
  put('close_date_to', d.closeTo);
  put('outcome_from', d.outcomeFrom);
  put('outcome_to', d.outcomeTo);
  put('filter', d.filter);
  put('heat', d.heat);

  const s = q.toString();
  return s ? `/opportunities?${s}` : '/opportunities';
}
