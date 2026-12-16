/**
 * Prod report #3 (2026-12-09): every line of the Forecast roll-up read
 * "Unknown user" for a sales rep.
 *
 * The page resolved `salesperson_user_id` -> name with a second request to
 * `GET /api/v1/users`, which is `sales_manager`+ gated. The rep got a 403, an
 * empty `catch {}` swallowed it, and the whole table rendered anonymously --
 * while the report payload it had already loaded carried every name.
 *
 * The regression tombstone is the last test here: this page must never again
 * source row labels from the user directory.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import {
  rowLabel, topRollupRows, filterRollupRows, splitRollup,
  availableLenses, resolveLens, ROLLUP_CHART_LIMIT,
} from '@/lib/forecastRollup';

const here = dirname(fileURLToPath(import.meta.url));

describe('Forecast roll-up row labels', () => {
  it('uses the name the server sent', () => {
    expect(rowLabel({ name: 'Priya Nakamura', salesperson_user_id: 'u1' }))
      .toBe('Priya Nakamura');
  });

  it('labels the owner-less row "Company plan", not a missing name', () => {
    // A company plan has no owner, so a null name is CORRECT here. This must
    // not read as a failure to resolve someone.
    expect(rowLabel({ name: null, salesperson_user_id: null })).toBe('Company plan');
  });

  it('says "Unknown user" only when the server had an id it could not resolve', () => {
    expect(rowLabel({ name: null, salesperson_user_id: 'u-gone' })).toBe('Unknown user');
  });

  it('prefers the server name even on an owner-less row', () => {
    // Defensive: if the server ever labels the company row, that label wins.
    expect(rowLabel({ name: 'Company', salesperson_user_id: null })).toBe('Company');
  });

  it('never sources row names from the role-gated user directory', () => {
    // THE TOMBSTONE. A unit test on `rowLabel` alone cannot catch the actual
    // prod bug, because the bug was WHERE the name came from, not how it was
    // formatted. Mounting the page to prove a request is absent would mean
    // mocking 13 endpoints; reading the source proves the same thing and
    // fails the moment someone reintroduces the fetch.
    const src = readFileSync(join(here, 'Forecasting.tsx'), 'utf8');
    expect(src).not.toMatch(/Users\.directory/);
    expect(src).not.toMatch(/\bnameById\b/);
  });
});

const rep = (name: string, over: Partial<{
  salespersonUserId: string | null; target: number; achieved: number;
  provisional: number; pipeline: number; gap: number;
}> = {}) => ({
  name, salespersonUserId: `u-${name}`,
  target: 0, achieved: 0, provisional: 0, pipeline: 0, gap: 0, ...over,
});

/**
 * Reported 2026-12-09: with a hundred salespeople the roll-up was one vertical
 * bar chart sized `rows.length * 40` -- a 4,000px chart with no search and no
 * sort. The cap below is only defensible because the table shows every row, so
 * these pin BOTH halves: the chart narrows, the table never does.
 */
describe('Forecast roll-up at scale', () => {
  const hundred = Array.from({ length: 100 }, (_, i) =>
    rep(`Rep ${String(i).padStart(3, '0')}`, { gap: i * 1000, target: (100 - i) * 1000 }));

  it('caps the chart and ranks it by the chosen lens', () => {
    const top = topRollupRows(hundred, 'gap');
    expect(top).toHaveLength(ROLLUP_CHART_LIMIT);
    expect(top[0].name).toBe('Rep 099'); // the biggest gap, not the first row
    // A different lens is a different question, and must give a different answer.
    expect(topRollupRows(hundred, 'target')[0].name).toBe('Rep 000');
  });

  it('breaks ties on name so bars do not reshuffle between refetches', () => {
    const tied = [rep('Zoe', { gap: 5 }), rep('Adam', { gap: 5 }), rep('Mia', { gap: 5 })];
    expect(topRollupRows(tied, 'gap').map((r) => r.name)).toEqual(['Adam', 'Mia', 'Zoe']);
  });

  it('NEVER truncates the table — the cap is only honest because of this', () => {
    expect(filterRollupRows(hundred, '', 'gap', true)).toHaveLength(100);
  });

  it('searches by name, case-insensitively', () => {
    const rows = [rep('Priya Nakamura'), rep('Marc Aurel'), rep('Mia Chen')];
    expect(filterRollupRows(rows, 'mar', 'name', false).map((r) => r.name))
      .toEqual(['Marc Aurel']);
    expect(filterRollupRows(rows, 'NAKAMURA', 'name', false)).toHaveLength(1);
    expect(filterRollupRows(rows, 'nobody', 'name', false)).toEqual([]);
  });

  it('sorts by any column, both directions, without dropping rows', () => {
    const rows = [rep('Bo', { gap: 10 }), rep('Al', { gap: 30 }), rep('Cy', { gap: 20 })];
    expect(filterRollupRows(rows, '', 'gap', true).map((r) => r.name)).toEqual(['Al', 'Cy', 'Bo']);
    expect(filterRollupRows(rows, '', 'gap', false).map((r) => r.name)).toEqual(['Bo', 'Cy', 'Al']);
    expect(filterRollupRows(rows, '', 'name', false).map((r) => r.name)).toEqual(['Al', 'Bo', 'Cy']);
  });

  it('does not mutate the rows it is given', () => {
    // Both helpers run inside useMemo over the same array; one sorting in place
    // would silently reorder the other's input.
    const rows = [rep('Bo', { gap: 10 }), rep('Al', { gap: 30 })];
    topRollupRows(rows, 'gap');
    filterRollupRows(rows, '', 'gap', true);
    expect(rows.map((r) => r.name)).toEqual(['Bo', 'Al']);
  });
});

/**
 * Reported 2026-12-09: "Company plan" was charted and sorted as if it were a
 * salesperson. It is a different plan LEVEL (RD §F.2 — levels reconcile, never
 * sum), so it was both dwarfing every real bar and taking first place under
 * "Gap to target" while the reps below it read gap 0 — not because they were
 * on plan, but because the target is not held at their level.
 */
describe('the company plan is not a salesperson', () => {
  const company = rep('Company plan', { salespersonUserId: null, target: 9_000_000, gap: 9_000_000 });
  const people = [rep('Priya', { gap: 10 }), rep('Marc', { gap: 20 })];

  it('is separated out, not ranked with people', () => {
    const { people: only, companyPlan } = splitRollup([company, ...people]);
    expect(companyPlan?.name).toBe('Company plan');
    expect(only.map((r) => r.name)).toEqual(['Priya', 'Marc']);
  });

  it('is never the top bar of a per-salesperson chart', () => {
    // Before the split it won every lens by construction — it carries the
    // whole org's numbers.
    const { people: only } = splitRollup([company, ...people]);
    expect(topRollupRows(only, 'gap')[0].name).toBe('Marc');
    expect(topRollupRows(only, 'target').some((r) => r.name === 'Company plan')).toBe(false);
  });

  it('is not a row in the sortable table either', () => {
    const { people: only } = splitRollup([company, ...people]);
    expect(filterRollupRows(only, '', 'gap', true).some((r) => r.name === 'Company plan'))
      .toBe(false);
  });

  it('is absent, not invented, when the plan sits at another level', () => {
    expect(splitRollup(people).companyPlan).toBeNull();
  });

  it('keeps every person when there is no company row at all', () => {
    // The guard against "fixing" this by filtering on the LABEL: a real person
    // could be named anything.
    expect(splitRollup(people).people).toHaveLength(2);
  });
});

/**
 * Reported 2026-12-09, looking at a real org: every bar was pipeline-only, and
 * the chart still offered "Target" and "Gap to target" with a four-colour
 * legend. The plan sits at COMPANY level there, so no individual holds a
 * target — both lenses ranked by a column of zeroes, and three of the four
 * legend entries described series that were not drawn.
 */
describe('the roll-up only offers lenses that have data', () => {
  const pipelineOnly = [
    rep('Anita', { pipeline: 1_500_000 }),
    rep('Caleb', { pipeline: 3_800_000 }),
  ];

  it('drops a measure nobody has a value for', () => {
    expect(availableLenses(pipelineOnly).map((l) => l.key)).toEqual(['pipeline']);
  });

  it('offers a measure as soon as ONE person has it', () => {
    const rows = [...pipelineOnly, rep('Dylan', { achieved: 10 })];
    expect(availableLenses(rows).map((l) => l.key)).toEqual(['achieved', 'pipeline']);
  });

  it('falls back off a lens that has gone empty instead of charting zeroes', () => {
    // Switching period or region can empty the selected measure underneath a
    // sticky selection.
    expect(resolveLens(pipelineOnly, 'gap')).toBe('pipeline');
    expect(resolveLens(pipelineOnly, 'pipeline')).toBe('pipeline');
  });

  it('returns null when nobody has anything, so the page can say so', () => {
    expect(resolveLens([rep('Zero')], 'gap')).toBeNull();
    expect(availableLenses([rep('Zero')])).toEqual([]);
  });

  it('keeps gap and target when they ARE held per person', () => {
    // The lenses are not wrong, they were empty. An org that plans at rep
    // level must still get them.
    const planned = [rep('Mia', { target: 1_000_000, gap: 400_000 })];
    expect(availableLenses(planned).map((l) => l.key)).toEqual(['gap', 'target']);
  });
});

/**
 * Prod report #1 (2026-12-09): "when I select a region that does not have any
 * numbers, I can't get back to removing the filter."
 *
 * The region <select> rendered inside `ForecastingInner`, which only mounts in
 * the SUCCESS branch of `RemoteBoundary`. Picking an empty region made
 * `isEmpty` true, the boundary swapped in the empty state, and the one control
 * that could undo the choice unmounted with it. The filter trapped the page.
 *
 * These are source assertions for the same reason the directory tombstone
 * above is: the bug was WHERE the control rendered, and mounting this page to
 * prove placement would mean mocking 13 endpoints. They fail the moment the
 * control moves back inside the result it produces.
 */
describe('the region filter survives its own empty result', () => {
  const src = readFileSync(join(here, 'Forecasting.tsx'), 'utf8');

  it('renders the filter bar BEFORE the boundary that can hide the page', () => {
    const controls = src.indexOf('<ForecastControls');
    const boundary = src.indexOf('<RemoteBoundary');
    expect(controls).toBeGreaterThan(-1);
    expect(boundary).toBeGreaterThan(-1);
    // Strictly earlier in the tree = outside it, so no payload state can
    // unmount the way out.
    expect(controls).toBeLessThan(boundary);
  });

  it('keeps exactly ONE region select on the page (rule 12)', () => {
    const selects = src.match(/aria-label="Filter by region"/g) ?? [];
    expect(selects).toHaveLength(1);
  });

  it('does not rebuild the region picker inside the data branch', () => {
    const inner = src.slice(src.indexOf('const ForecastingInner'));
    expect(inner).not.toMatch(/aria-label="Filter by region"/);
    expect(inner).not.toMatch(/All regions/);
  });

  it('reads the header period from page state, not from the payload', () => {
    // `status: 'empty'` carries no data, so a header that reads
    // `data.fiscal_year` cannot render in the state we need it most.
    const header = src.slice(src.indexOf('<PageHeader'), src.indexOf('<RemoteBoundary'));
    expect(header).toMatch(/FY \{selFy\}/);
    expect(header).not.toMatch(/data\.fiscal_year/);
  });

  it('carries the region in the URL so a reload is recovery, not luck', () => {
    expect(src).toMatch(/useSearchParams/);
    expect(src).toMatch(/region_id/);
    // The old shape: filter held only in component state, invisible to the
    // address bar and unrecoverable except by accident.
    expect(src).not.toMatch(/useState<string>\(''\)/);
  });

  it('tells the user how to get out when a region comes back empty', () => {
    expect(src).toMatch(/No forecast in this region/);
    expect(src).toMatch(/All regions.*from the filter above|filter above/s);
  });
});
