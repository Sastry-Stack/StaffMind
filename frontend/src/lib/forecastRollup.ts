/**
 * Pure rules for the Forecast roll-up -- no React, no API, no formatting.
 *
 * They live here rather than in Forecasting.tsx for two reasons: the page is a
 * component file (exporting helpers from one breaks fast refresh), and these
 * are the parts worth testing on their own. Each carries the prod report it
 * came from.
 */

/** How one roll-up row is labelled. Three outcomes, three different facts:
 *  - the server resolved the owner            → their name;
 *  - the row has no owner (company plan)      → "Company plan" (this used to
 *    render as a literal "row-2" on a leadership chart);
 *  - the row HAS an owner the server could not resolve → "Unknown user".
 *
 * That last label now means what it says. It used to be what every row read
 * for a sales rep, because the page labelled rows from a second request to
 * the `sales_manager`+ user directory and swallowed the 403. Exported so the
 * rule is testable without mounting a page that makes 13 requests.
 */
export const rowLabel = (
  r: { name: string | null; salesperson_user_id: string | null },
): string =>
  r.name ?? (r.salesperson_user_id ? 'Unknown user' : 'Company plan');

/** How many bars the roll-up chart draws before it stops being a chart.
 *  A vertical bar chart with 100 categories is not a dense chart, it is a
 *  4,000px scroll with no way to compare two people — which is what this page
 *  rendered (`rows.length * 40`) until 2026-12-09. The rest of the population
 *  is not hidden: it moves to the table below, which holds EVERY row. */
export const ROLLUP_CHART_LIMIT = 15;

/** The measures a reader can rank the chart by. `gap` leads because the first
 *  question asked of a roll-up is "who is behind", not "who is biggest". */
export const ROLLUP_LENSES = [
  { key: 'gap', label: 'Gap to target' },
  { key: 'target', label: 'Target' },
  { key: 'achieved', label: 'Won (firm)' },
  { key: 'pipeline', label: 'In pipeline' },
] as const;
export type RollupLens = (typeof ROLLUP_LENSES)[number]['key'];

export type RollupRow = {
  name: string;
  /** null on the COMPANY-PLAN row, which is not a person. Carried so the
   *  roll-up can keep that row out of a ranking of people — see `splitRollup`. */
  salespersonUserId: string | null;
  target: number; achieved: number;
  provisional: number; pipeline: number; gap: number;
};

/**
 * Split the payload into the people and the company plan.
 *
 * The roll-up's rows are the UNION of several buckets: targets keyed by plan
 * level, and bookings/pipeline keyed by `owner_user_id`. So an org whose plan
 * sits at COMPANY level produces one owner-less row carrying the entire
 * organisation's target, alongside per-rep rows carrying bookings and no
 * target at all.
 *
 * Ranking those together is wrong twice over (reported 2026-12-09):
 *
 *  - RD §F.2 — levels reconcile, they never sum. The company plan is a
 *    DIFFERENT LEVEL, not the biggest salesperson. Put it in the same bar
 *    chart and its bar is the whole org, which flattens every real person's
 *    into a sliver.
 *  - Sorted by "Gap to target" it takes first place while the reps below it
 *    all read gap 0 — not because they are on plan, but because the target
 *    they are measured against is not held at their level.
 *
 * So it comes out of the ranking and is shown as its own labelled reference
 * line. It is NOT dropped: a panel that silently omitted the only row holding
 * a target would be a worse lie than the one it replaced.
 */
export const splitRollup = (rows: RollupRow[]): {
  people: RollupRow[]; companyPlan: RollupRow | null;
} => ({
  people: rows.filter((r) => r.salespersonUserId !== null),
  companyPlan: rows.find((r) => r.salespersonUserId === null) ?? null,
});

/** The chart's rows: ranked by the chosen lens, then cut to the cap.
 *  Ties break on name so the order is stable across renders — a chart whose
 *  bars reshuffle on every refetch is its own usability bug. */
export const topRollupRows = (
  rows: RollupRow[], lens: RollupLens, limit = ROLLUP_CHART_LIMIT,
): RollupRow[] =>
  [...rows]
    .sort((a, b) => (b[lens] - a[lens]) || a.name.localeCompare(b.name))
    .slice(0, limit);

/** The table's rows: every row that matches the search, in the chosen order.
 *  NEVER sliced — the table is what makes the chart's cap honest. */
export const filterRollupRows = (
  rows: RollupRow[], query: string, sort: RollupLens | 'name', desc: boolean,
): RollupRow[] => {
  const q = query.trim().toLowerCase();
  const matched = q ? rows.filter((r) => r.name.toLowerCase().includes(q)) : rows;
  return [...matched].sort((a, b) => {
    const d = sort === 'name'
      ? a.name.localeCompare(b.name)
      : (a[sort] - b[sort]) || a.name.localeCompare(b.name);
    return desc ? -d : d;
  });
};


/**
 * The lenses worth OFFERING for this population.
 *
 * Reported 2026-12-09: the roll-up offered "Target" and "Gap to target" on an
 * org whose plan sits at COMPANY level. No individual holds a target there, so
 * every per-person target and gap is 0 and both lenses rank by nothing -- the
 * chart just reordered itself alphabetically and looked broken.
 *
 * A control that cannot change what you see is worse than a missing one: it
 * says the data exists. So a lens is offered only when at least one person has
 * a non-zero value for it, which is the same "no evidence => no number" rule
 * the rest of this app follows, applied to a control instead of a metric.
 *
 * Returns [] when nobody has anything — the caller says so rather than
 * drawing an empty chart with a full legend.
 */
export const availableLenses = (
  rows: RollupRow[],
): readonly (typeof ROLLUP_LENSES)[number][] =>
  ROLLUP_LENSES.filter((l) => rows.some((r) => r[l.key] !== 0));

/** The lens to actually use: the asked-for one when it still has data, else
 *  the first that does. Keeps a selection from sticking on an empty measure
 *  when the period or region changes underneath it. */
export const resolveLens = (
  rows: RollupRow[], wanted: RollupLens,
): RollupLens | null => {
  const open = availableLenses(rows);
  if (open.some((l) => l.key === wanted)) return wanted;
  return open[0]?.key ?? null;
};
