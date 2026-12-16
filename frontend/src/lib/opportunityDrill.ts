/**
 * THE builder for `/opportunities?…` drill-through links (rule 12).
 *
 * Every such link in the app used to be a hand-rolled template literal. Three
 * conventions drifted apart that way (`filter=`, `open_only=`, `stage=`), and
 * `stage=` was found DEAD in Revenue Attainment — it had been landing readers on
 * the unfiltered list, because `/opportunities` silently ignores a param it does
 * not read. A link that quietly shows the wrong rows is worse than no link, so
 * the vocabulary lives here once and `Opportunities.tsx` imports the same
 * constant it reads by — the writer and the reader cannot drift.
 */

/**
 * The ONLY query params `/opportunities` reads (`Opportunities.tsx`). Anything
 * else is dropped on the floor there, so the builder must not be able to emit
 * it. Order is the emission order, which keeps hrefs stable and assertable.
 */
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

/** `filter` values that describe OPEN pipeline. */
export type OpenFilter =
  | 'qualifying' | 'developing' | 'proposing' | 'closing'
  | 'hot' | 'high_prob' | 'stale' | 'at_risk' | 'all';

/** `filter` values that describe CLOSED deals. */
export type ClosedFilter = 'closed_won' | 'closed_lost';

type Common = {
  accountId?: string | null;
  /**
   * One owner uuid (the grid's facet accepts a comma-list; a drill never needs
   * one). Added 2026-12-09 so the Forecast roll-up can hand a reader the deals
   * behind a salesperson's bar — before this, `/opportunities` read no owner
   * param at all, so such a link would have silently shown EVERYONE's deals,
   * which is the exact failure this module exists to prevent.
   */
  ownerUserId?: string | null;
  /**
   * A region uuid, or the literal `'unassigned'` for deals carrying no region.
   * The sentinel is legal on this one param of this one route; the backend
   * translates it to `IS NULL` in `region_filter_condition`.
   */
  regionId?: string | null;
  /** A service-offering uuid. No sentinel: an offering-less deal is not a
   *  bucket anyone reports on, unlike a region-less one. */
  serviceOfferingId?: string | null;
  heat?: string | null;
  /**
   * Expected-close window. ISO dates. `closeTo` is EXCLUSIVE — half-open
   * [from, to), matching `fiscal_year_bounds` and `_build_list_conditions`.
   */
  closeFrom?: string | null;
  closeTo?: string | null;
  /** Decision-date window for CLOSED deals. `outcomeTo` is EXCLUSIVE. */
  outcomeFrom?: string | null;
  outcomeTo?: string | null;
};

/**
 * Open pipeline. `hasPromise` narrows to promised deals — the population the
 * weighted forecast is built from.
 */
type OpenDrill = Common & {
  open: true;
  hasPromise?: boolean;
  filter?: OpenFilter;
};

/**
 * Closed deals. Deliberately CANNOT carry `open` — `filter=closed_won` together
 * with `open_only=true` returns ZERO rows, because the grid ANDs
 * `close_outcome = 'won'` with `close_outcome IS NULL`. Making the combination
 * unrepresentable is the point; a lint rule would not have caught it.
 */
type ClosedDrill = Common & {
  open?: never;
  hasPromise?: never;
  filter: ClosedFilter;
};

/** No stage/outcome narrowing at all. */
type PlainDrill = Common & {
  open?: never;
  hasPromise?: never;
  filter?: OpenFilter;
};

export type OppDrill = OpenDrill | ClosedDrill | PlainDrill;

const isSet = (v: unknown): boolean =>
  v !== undefined && v !== null && v !== '';

/**
 * Build an `/opportunities` href. Absent values are OMITTED, never emitted as
 * `key=undefined`.
 */
export function opportunitiesHref(d: OppDrill): string {
  const q = new URLSearchParams();
  const put = (k: OpportunityDrillParam, v: unknown) => {
    if (isSet(v)) q.set(k, String(v));
  };

  put('account_id', d.accountId);
  put('owner_user_id', d.ownerUserId);
  put('region_id', d.regionId);
  put('service_offering_id', d.serviceOfferingId);
  // `has_promise` reads `false` meaningfully (the grid compares === 'false'),
  // so it round-trips both ways — unlike `open_only` below.
  if (typeof (d as OpenDrill).hasPromise === 'boolean') {
    q.set('has_promise', String((d as OpenDrill).hasPromise));
  }
  // `open_only` is read for TRUTHINESS, so `open_only=false` would mean TRUE.
  // The param can only ever be present-and-true, or absent.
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
