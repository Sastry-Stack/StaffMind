/**
 * Tombstone: a region row click sets the REAL filter, and the KPI cards drill
 * through carrying it.
 *
 * The defect this pins: clicking a region row used to run `setSearch(row.name)`
 * — a client-side text match. That narrowed the table and, through
 * `filterActive`, the KPI cards, so the numbers looked right; but the month
 * chart, the export and every drill-through link stayed org-wide. Clicking
 * "Won to Date" after picking a region therefore opened EVERY won deal in the
 * org. It was also a second way to narrow by region alongside the real
 * dropdown (rule 12 — one mechanism per capability).
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { TooltipProvider } from '@/components/ui/tooltip';

import { AttainmentBody } from './RevenueAttainment';

const region = (over: Record<string, unknown> = {}) => ({
  salesperson_user_id: null,
  service_offering_id: null,
  region_id: 'reg-emea',
  name: 'EMEA',
  target: '1000000',
  bob: '0',
  forecast: '250000',
  won: '400000',
  won_provisional: '0',
  gap: '600000',
  currency: 'USD',
  ...over,
});

const payload = (over: Record<string, unknown> = {}) => ({
  fiscal_year: 2026,
  currency: 'USD',
  period_start: '2026-04-01',
  period_end: '2027-04-01',
  target_total: '1000000',
  bob_total: '0',
  forecast_total: '250000',
  won_to_date_total: '400000',
  won_provisional_total: '0',
  gap: '600000',
  attainment_pct: 40,
  coverage_x: '0.42',
  actuals_total: '0',
  monthly_runrate: [],
  by_salesperson: [],
  by_service_offering: [
    { ...region(), region_id: null, service_offering_id: 'off-cloud', name: 'Cloud' },
  ],
  by_region: [region(), region({ region_id: 'unassigned', name: 'Global (Unassigned)' })],
  ...over,
});

const renderBody = ({ payload: over, ...props }: Record<string, unknown> = {}) =>
  render(
    <MemoryRouter>
      <TooltipProvider>
        <AttainmentBody
          payload={payload(over as never) as never}
          canManageTargets
          {...props}
        />
      </TooltipProvider>
    </MemoryRouter>,
  );

/** The table opens grouped by Salesperson, so region rows only exist once the
 *  Region slicer is picked. */
const groupByRegion = () =>
  fireEvent.click(screen.getByTitle('Group by Region'));

/** Row names also appear in the Risk panel's top-contributor list, so clicks
 *  are scoped to the detail table. */
const clickRow = (name: string) =>
  fireEvent.click(within(screen.getByRole('table')).getByText(name));

const linkFor = (label: string) =>
  screen.queryByRole('link', { name: new RegExp(`${label} — open details`, 'i') });

describe('region row click', () => {
  it('sets the real region filter, not the search box', () => {
    const onRegionChange = vi.fn();
    renderBody({ onRegionChange, regionOptions: [] });
    groupByRegion();

    clickRow('EMEA');

    expect(onRegionChange).toHaveBeenCalledWith('reg-emea');
    // If it had fallen back to search, the table header would show a match
    // count chip instead of narrowing server-side.
    expect(screen.queryByDisplayValue('EMEA')).not.toBeInTheDocument();
  });

  it('passes the unassigned sentinel like any other region', () => {
    // The biggest bucket on the production book. It must be selectable, not a
    // special case that silently does nothing.
    const onRegionChange = vi.fn();
    renderBody({ onRegionChange, regionOptions: [] });
    groupByRegion();

    clickRow('Global (Unassigned)');

    expect(onRegionChange).toHaveBeenCalledWith('unassigned');
  });

  it('never leaves a dead click when no handler is wired', () => {
    // AttainmentBody renders standalone in tests and could be reused without
    // the prop. A click that does nothing is the defect class being fixed, so
    // the search fallback stays.
    renderBody({ regionOptions: [] });
    groupByRegion();
    clickRow('EMEA');
    expect(screen.getByDisplayValue('EMEA')).toBeInTheDocument();
  });
});

describe('KPI drill-throughs carry the active region', () => {
  it('puts region_id on Forecast, Won and Gap — but never on Annual Target', () => {
    renderBody({ regionId: 'reg-emea', onRegionChange: vi.fn(), regionOptions: [] });

    for (const label of ['Sales Forecast', 'Won to Date', 'Gap to Target']) {
      expect(linkFor(label)?.getAttribute('href')).toContain('region_id=reg-emea');
    }
    // Targets are set on their own page, which has no region narrowing.
    expect(linkFor('Annual Target')?.getAttribute('href'))
      .toBe('/revenue-attainment/targets');
  });

  it('carries the unassigned sentinel through to the link', () => {
    renderBody({ regionId: 'unassigned', onRegionChange: vi.fn(), regionOptions: [] });
    expect(linkFor('Won to Date')?.getAttribute('href'))
      .toContain('region_id=unassigned');
  });

  it('omits region_id entirely when nothing is filtered', () => {
    renderBody({ onRegionChange: vi.fn(), regionOptions: [] });
    for (const label of ['Sales Forecast', 'Won to Date', 'Gap to Target']) {
      expect(linkFor(label)?.getAttribute('href')).not.toContain('region_id');
    }
  });

  it('windows Forecast and Gap on the SERVER-supplied fiscal period', () => {
    // Never a client-side re-derivation of the fiscal year (rule 5).
    renderBody({ onRegionChange: vi.fn(), regionOptions: [] });
    for (const label of ['Sales Forecast', 'Gap to Target']) {
      const href = linkFor(label)?.getAttribute('href') ?? '';
      expect(href).toContain('close_date_from=2026-04-01');
      expect(href).toContain('close_date_to=2027-04-01');
    }
    // A win is dated by its decision, so Won uses the outcome window instead.
    const won = linkFor('Won to Date')?.getAttribute('href') ?? '';
    expect(won).toContain('outcome_from=2026-04-01');
    expect(won).toContain('outcome_to=2027-04-01');
  });
});

describe('the Gap card states', () => {
  const gapCard = () => screen.getByText(/Gap to Target|Target Met|Target Exceeded/)
    .closest('a, div') as HTMLElement;

  it('shows how far PAST plan you are, not $0, when the target is beaten', () => {
    // `gap` is floored at 0 server-side, so beating plan used to make the
    // biggest text on the tile a zero — the overage was only recoverable by
    // mental arithmetic against the percentage.
    renderBody({
      payload: {
        target_total: '7026500',
        won_to_date_total: '7458805',
        gap: '0',
        attainment_pct: 106.2,
      },
      onRegionChange: vi.fn(),
      regionOptions: [],
    });

    expect(screen.getByText('Target Exceeded')).toBeInTheDocument();
    expect(within(gapCard()).getByText(/\+\$432,305/)).toBeInTheDocument();
    expect(screen.getByText('106.2% attained')).toBeInTheDocument();
  });

  it('still says Target Met — with no overage — on an exact match', () => {
    renderBody({
      payload: {
        target_total: '1000000',
        won_to_date_total: '1000000',
        gap: '0',
        attainment_pct: 100,
      },
      onRegionChange: vi.fn(),
      regionOptions: [],
    });
    expect(screen.getByText('Target Met')).toBeInTheDocument();
    expect(within(gapCard()).queryByText(/\+/)).not.toBeInTheDocument();
  });

  it('shows the shortfall when behind plan', () => {
    renderBody({
      payload: {
        target_total: '1000000',
        won_to_date_total: '400000',
        gap: '600000',
        attainment_pct: 40,
      },
      onRegionChange: vi.fn(),
      regionOptions: [],
    });
    expect(screen.getByText('Gap to Target')).toBeInTheDocument();
    expect(within(gapCard()).getByText(/\$600,000/)).toBeInTheDocument();
    // A shortfall is not an overage — no plus sign.
    expect(within(gapCard()).queryByText(/\+\$/)).not.toBeInTheDocument();
  });

  it('never claims "Target Met" when no target was ever set', () => {
    // gap(0, won) also floors to 0, so this card used to read
    // "Target Met · No target set" — a claim to have cleared a bar nobody set.
    renderBody({
      payload: {
        target_total: '0',
        won_to_date_total: '400000',
        gap: '0',
        attainment_pct: null,
      },
      onRegionChange: vi.fn(),
      regionOptions: [],
    });
    expect(screen.queryByText('Target Met')).not.toBeInTheDocument();
    expect(screen.queryByText('Target Exceeded')).not.toBeInTheDocument();
    expect(within(gapCard()).getByText('No target set')).toBeInTheDocument();
    // An honest absence, never a zero that reads as an achievement.
    expect(within(gapCard()).getByText('—')).toBeInTheDocument();
  });
});

describe('service-offering row click', () => {
  const groupByOffering = () =>
    fireEvent.click(screen.getByTitle('Group by Service offering'));

  it('narrows the page instead of trimming the table to that one row', () => {
    // It used to run setSearch(row.name): the table went to "1 of 4" and the
    // reward for clicking a row was that row. The chart and the drill-through
    // links did not follow, because a name match is not a filter.
    const onOfferingChange = vi.fn();
    renderBody({ onOfferingChange, onRegionChange: vi.fn(), regionOptions: [] });
    groupByOffering();

    clickRow('Cloud');

    expect(onOfferingChange).toHaveBeenCalledWith('off-cloud');
    expect(screen.queryByDisplayValue('Cloud')).not.toBeInTheDocument();
  });

  it('falls back to search when no handler is wired — never a dead click', () => {
    renderBody({ onRegionChange: vi.fn(), regionOptions: [] });
    groupByOffering();
    clickRow('Cloud');
    expect(screen.getByDisplayValue('Cloud')).toBeInTheDocument();
  });

  it('does not reroute a region row to the offering handler', () => {
    const onOfferingChange = vi.fn();
    const onRegionChange = vi.fn();
    renderBody({ onOfferingChange, onRegionChange, regionOptions: [] });
    groupByRegion();

    clickRow('EMEA');

    expect(onRegionChange).toHaveBeenCalledWith('reg-emea');
    expect(onOfferingChange).not.toHaveBeenCalled();
  });

  it('carries the offering into every drill-through link', () => {
    renderBody({
      offeringId: 'off-cloud', onOfferingChange: vi.fn(),
      onRegionChange: vi.fn(), regionOptions: [],
    });
    for (const label of ['Sales Forecast', 'Won to Date', 'Gap to Target']) {
      expect(linkFor(label)?.getAttribute('href'))
        .toContain('service_offering_id=off-cloud');
    }
    // Targets are set on their own page — no narrowing travels there.
    expect(linkFor('Annual Target')?.getAttribute('href'))
      .toBe('/revenue-attainment/targets');
  });

  it('composes with a region narrowing rather than replacing it', () => {
    renderBody({
      offeringId: 'off-cloud', regionId: 'reg-emea',
      onOfferingChange: vi.fn(), onRegionChange: vi.fn(), regionOptions: [],
    });
    const href = linkFor('Won to Date')?.getAttribute('href') ?? '';
    expect(href).toContain('service_offering_id=off-cloud');
    expect(href).toContain('region_id=reg-emea');
  });
});
