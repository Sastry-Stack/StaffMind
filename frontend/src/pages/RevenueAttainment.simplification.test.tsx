import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { TooltipProvider } from '@/components/ui/tooltip';
import {
  AttainmentBody,
  RevenueRiskPanel,
  AxisTable,
  attainmentOf,
} from './RevenueAttainment';

const renderUI = (ui: React.ReactNode) =>
  render(<TooltipProvider>{ui}</TooltipProvider>);

const renderBody = (payload: unknown, canManageTargets = false) =>
  render(
    <MemoryRouter>
      <TooltipProvider>
        <AttainmentBody payload={payload as never} canManageTargets={canManageTargets} />
      </TooltipProvider>
    </MemoryRouter>,
  );

const axisRow = (over: Record<string, unknown> = {}) => ({
  salesperson_user_id: 's1',
  service_offering_id: null,
  region_id: null,
  name: 'Alex Rivera',
  target: '100000',
  bob: '90000',
  forecast: '10000',
  won: '50000',
  won_provisional: '0',
  gap: '50000',
  currency: 'USD',
  pre_sales_pair_name: null,
  ...over,
});

const payload = (over: Record<string, unknown> = {}) => ({
  fiscal_year: 2026,
  currency: 'USD',
  target_total: '100000',
  bob_total: '90000',
  forecast_total: '10000',
  won_to_date_total: '50000',
  actuals_total: '40000',
  actuals_variance: '-60000',
  actuals_attainment_pct: 40,
  actuals_is_indicative: false,
  gap: '50000',
  attainment_pct: 50,
  coverage_x: '0.20',
  won_provisional_total: '0',
  forecast_basis: 'weighted open pipeline',
  fx_indicative: false,
  is_indicative: false,
  bob_snapshot_at: null,
  bob_source_note: 'Delivery PMO snapshot',
  monthly_runrate: [
    { month: '2026-01', won: '20000' },
    { month: '2026-02', won: '30000' },
  ],
  by_salesperson: [
    axisRow(),
    axisRow({ salesperson_user_id: 's2', name: 'Dana Cole', won: '10000', target: '80000', gap: '70000' }),
  ],
  by_service_offering: [],
  by_region: [],
  ...over,
});

describe('Revenue Attainment — Section 1: five KPI cards', () => {
  it('renders the five executive KPI cards and no sixth', () => {
    renderBody(payload());
    for (const label of [
      'Annual Target',
      'Sales Forecast',
      'Won to Date',
      'Revenue Recognized',
      'Gap to Target',
    ]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.queryByText('Book of Business')).not.toBeInTheDocument();
  });

  it('Revenue Recognized carries a Read-only badge and no "Actuals" wording', () => {
    renderBody(payload());
    expect(screen.getByText('Revenue Recognized')).toBeInTheDocument();
    expect(screen.getByText('Read-only')).toBeInTheDocument();
    expect(screen.queryByText(/^Actuals/i)).not.toBeInTheDocument();
  });
});

describe('Revenue Attainment — Section 2: hero chart', () => {
  it('titles the hero chart "Bookings by month"', () => {
    renderBody(payload());
    expect(screen.getByText('Bookings by month')).toBeInTheDocument();
  });

  it('never calls the chart a "run-rate" (it shows full Closed-Won TCV by month)', () => {
    renderBody(payload());
    expect(screen.queryByText(/run-rate/i)).not.toBeInTheDocument();
  });
});

describe('Revenue Attainment — Section 3: Revenue Risk & Performance', () => {
  it('renders the single Revenue Risk & Performance panel', () => {
    renderBody(payload());
    expect(screen.getByText('Revenue Risk & Performance')).toBeInTheDocument();
  });

  it('the status pill reflects the org attainment PASSED IN — never a naive recompute', () => {
    renderUI(
      <RevenueRiskPanel
        rows={[axisRow() as never]}
        currency="USD"
        groupLabel="Salesperson"
        orgAttainment={50}
      />,
    );
    expect(screen.getByText(/High risk/i)).toBeInTheDocument();
    expect(screen.getByText(/50\.0% attained/i)).toBeInTheDocument();
  });

  it('renders an honest "No target set" status when attainment is null', () => {
    renderUI(
      <RevenueRiskPanel
        rows={[axisRow({ target: '0', gap: '0' }) as never]}
        currency="USD"
        groupLabel="Salesperson"
        orgAttainment={null}
      />,
    );
    expect(screen.getByText(/No target set/i)).toBeInTheDocument();
  });
});

describe('Revenue Attainment — Section 4: Sales Performance table', () => {
  it('renders the Sales Performance detail table', () => {
    renderBody(payload());
    expect(screen.getByText(/Sales Performance/i)).toBeInTheDocument();
  });
});

describe('Revenue Attainment — removed sections stay removed', () => {
  it('shows no Performance Leaderboard and no target-setting grid on the dashboard', () => {
    renderBody(payload());
    expect(screen.queryByText(/Leaderboard/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Set Targets/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Clone from prior/i)).not.toBeInTheDocument();
  });
});

describe('Revenue Attainment — Coverage vs Attainment & no BoB snapshot', () => {
  it('attainmentOf is firm Won ÷ Target (a percent), never coverage', () => {
    expect(attainmentOf(axisRow({ won: '50000', target: '100000' }) as never)).toBe(50);
    expect(attainmentOf(axisRow({ won: '30000', target: '0' }) as never)).toBe(0);
  });

  it('the detail table names the Won÷Target column "Attainment" and hides the "BoB" column', () => {
    render(
      <AxisTable
        rows={[axisRow() as never]}
        currency="USD"
        axisHeader="Salesperson"
        idKey="salesperson_user_id"
      />,
    );
    expect(screen.getByRole('columnheader', { name: /attainment/i })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^coverage$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^bob$/i })).not.toBeInTheDocument();
    expect(screen.getByText('50%')).toBeInTheDocument();
  });
});

describe('Revenue Attainment — KPI drill-throughs', () => {
  const linkFor = (label: string) =>
    screen.queryByRole('link', { name: new RegExp(`${label} — open details`, 'i') });

  it('renders each headline figure as a link, not an inert div', () => {
    renderBody(payload(), true);
    for (const label of ['Annual Target', 'Sales Forecast', 'Won to Date', 'Gap to Target']) {
      expect(linkFor(label)).toBeInTheDocument();
    }
  });

  it('sends Annual Target where targets are SET, not to /reports', () => {
    renderBody(payload(), true);
    expect(linkFor('Annual Target')).toHaveAttribute('href', '/revenue-attainment/targets');
  });

  it('withholds the Annual Target link from a viewer who cannot reach that page', () => {
    renderBody(payload(), false);
    expect(linkFor('Annual Target')).not.toBeInTheDocument();
    expect(screen.getByText('Annual Target')).toBeInTheDocument();
  });

  it('filters Won to Date with the param Opportunities actually reads', () => {
    renderBody(payload(), true);
    const href = linkFor('Won to Date')?.getAttribute('href') ?? '';
    expect(href).toContain('filter=closed_won');
    expect(href).not.toContain('stage=');
    expect(href).not.toContain('close_date_from');
  });

  it('sends Gap to Target to the OPEN pipeline that has to close it', () => {
    renderBody(payload(), true);
    const href = linkFor('Gap to Target')?.getAttribute('href') ?? '';
    expect(href).toContain('open_only=true');
    expect(href).not.toContain('has_promise');
  });

  it('sends Sales Forecast to the DEALS behind it, never to /forecasting', () => {
    renderBody(payload(), true);
    const href = linkFor('Sales Forecast')?.getAttribute('href') ?? '';
    expect(href).not.toContain('/forecasting');
    expect(href).toContain('open_only=true');
    expect(href).toContain('has_promise=true');
  });

  it('degrades to a windowless link when the payload carries no period', () => {
    renderBody(payload(), true);
    for (const label of ['Sales Forecast', 'Won to Date', 'Gap to Target']) {
      const href = linkFor(label)?.getAttribute('href') ?? '';
      expect(href).not.toContain('undefined');
      expect(href).not.toContain('null');
    }
  });
});
