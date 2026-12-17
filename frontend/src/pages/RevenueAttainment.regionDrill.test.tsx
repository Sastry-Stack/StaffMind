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

const groupByRegion = () =>
  fireEvent.click(screen.getByTitle('Group by Region'));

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
    expect(screen.queryByDisplayValue('EMEA')).not.toBeInTheDocument();
  });

  it('passes the unassigned sentinel like any other region', () => {
    const onRegionChange = vi.fn();
    renderBody({ onRegionChange, regionOptions: [] });
    groupByRegion();

    clickRow('Global (Unassigned)');

    expect(onRegionChange).toHaveBeenCalledWith('unassigned');
  });

  it('never leaves a dead click when no handler is wired', () => {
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
    renderBody({ onRegionChange: vi.fn(), regionOptions: [] });
    for (const label of ['Sales Forecast', 'Gap to Target']) {
      const href = linkFor(label)?.getAttribute('href') ?? '';
      expect(href).toContain('close_date_from=2026-04-01');
      expect(href).toContain('close_date_to=2027-04-01');
    }
    const won = linkFor('Won to Date')?.getAttribute('href') ?? '';
    expect(won).toContain('outcome_from=2026-04-01');
    expect(won).toContain('outcome_to=2027-04-01');
  });
});

describe('the Gap card states', () => {
  const gapCard = () => screen.getByText(/Gap to Target|Target Met|Target Exceeded/)
    .closest('a, div') as HTMLElement;

  it('shows how far PAST plan you are, not $0, when the target is beaten', () => {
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
    expect(within(gapCard()).queryByText(/\+\$/)).not.toBeInTheDocument();
  });

  it('never claims "Target Met" when no target was ever set', () => {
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
    expect(within(gapCard()).getByText('—')).toBeInTheDocument();
  });
});

describe('service-offering row click', () => {
  const groupByOffering = () =>
    fireEvent.click(screen.getByTitle('Group by Service offering'));

  it('narrows the page instead of trimming the table to that one row', () => {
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
