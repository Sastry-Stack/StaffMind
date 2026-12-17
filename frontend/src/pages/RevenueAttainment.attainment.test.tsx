import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AxisTable, attainmentOf } from './RevenueAttainment';

const row = (over: Record<string, unknown> = {}) => ({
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

describe('Revenue Attainment — Coverage vs Attainment cannot be mislabeled', () => {
  it('attainmentOf is firm Won ÷ Target (percent)', () => {
    expect(attainmentOf(row({ won: '50000', target: '100000' }) as never)).toBe(50);
    expect(attainmentOf(row({ won: '30000', target: '0' }) as never)).toBe(0);
  });

  it('the detail table labels the Won÷Target column "Attainment", never "Coverage"', () => {
    render(
      <AxisTable
        rows={[row() as never]}
        currency="USD"
        axisHeader="Salesperson"
        idKey="salesperson_user_id"
      />,
    );
    expect(screen.getByRole('columnheader', { name: /attainment/i })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^coverage$/i })).not.toBeInTheDocument();
    expect(screen.getByText('50%')).toBeInTheDocument();
  });

  it('hides the undefined Delivery "BoB" column from the executive table', () => {
    render(
      <AxisTable
        rows={[row() as never]}
        currency="USD"
        axisHeader="Salesperson"
        idKey="salesperson_user_id"
      />,
    );
    expect(screen.queryByRole('columnheader', { name: /^bob$/i })).not.toBeInTheDocument();
  });
});
