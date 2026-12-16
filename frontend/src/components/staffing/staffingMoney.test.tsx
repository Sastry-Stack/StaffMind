/**
 * Staffing money — the form vocabulary and number printing (V2 screens).
 * The arithmetic is the server's (tests/test_staffing_money.py); these pin
 * which boxes each type shows, how a form turns them into a request, and how
 * a server figure is printed.
 */
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { LEAD_MONEY_INPUTS, MONEY_LABELS, LeadOneTimeLines, MONEY_INPUTS, MoneyCards, MoneyWorking, RateFields, billLabel, firstInvalid, firstMissing, fmtMoney, fmtPct, fmtRate, leadWorthLabel, moneyNote, moneyPayload, moneyValuesFromLead, previewLabel, profitLabel } from './staffingMoney';
import type { StaffingMoneyWithLeads } from '@/lib/api/endpoints';

describe('which rate fields each type has', () => {
  it('mirrors the server: hourly types bill/pay, Full-Time salary/fee, SOW value/cost', () => {
    const keys = (t: string) => MONEY_INPUTS[t].map((f) => f.key);
    expect(keys('tm_consulting')).toEqual(['bill_rate', 'pay_rate']);
    expect(keys('enterprise_account')).toEqual(['bill_rate', 'pay_rate', 'vms_fee_pct']);
    expect(keys('full_time')).toEqual(['salary', 'fee_pct']);
    expect(keys('sow_package')).toEqual(['project_value', 'project_cost']);
  });

  it('the VMS fee is optional; every other requirement rate is required', () => {
    expect(MONEY_INPUTS.enterprise_account.find((f) => f.key === 'vms_fee_pct')?.required).toBe(false);
    for (const t of ['tm_consulting', 'full_time', 'sow_package']) {
      expect(MONEY_INPUTS[t].every((f) => f.required)).toBe(true);
    }
  });

  it('a lead asks for estimates only — all optional, no VMS fee', () => {
    expect(LEAD_MONEY_INPUTS.enterprise_account.map((f) => f.key)).toEqual(['bill_rate', 'pay_rate']);
    expect(Object.values(LEAD_MONEY_INPUTS).flat().every((f) => !f.required)).toBe(true);
    expect(LEAD_MONEY_INPUTS.tm_consulting[0].label).toMatch(/^Est\. /);
  });
});

describe('form values → request', () => {
  it('keeps only the fields the type uses and turns blanks into null', () => {
    expect(moneyPayload('tm_consulting', { bill_rate: '95', pay_rate: '', salary: '120000' }))
      .toEqual({ bill_rate: 95, pay_rate: null });
    expect(moneyPayload('full_time', { bill_rate: '95', salary: '150000', fee_pct: '20' }))
      .toEqual({ salary: 150000, fee_pct: 20 });
  });

  it('finds the first required field still blank', () => {
    expect(firstMissing('tm_consulting', { bill_rate: '95' })?.key).toBe('pay_rate');
    expect(firstMissing('enterprise_account', { bill_rate: '80', pay_rate: '62' })).toBeNull();
    expect(firstMissing('sow_package', {})?.key).toBe('project_value');
  });

  it('refuses a negative or non-numeric value', () => {
    expect(firstInvalid('tm_consulting', { bill_rate: '-5', pay_rate: '1' })?.key).toBe('bill_rate');
    expect(firstInvalid('full_time', { salary: 'abc', fee_pct: '20' })?.key).toBe('salary');
    expect(firstInvalid('tm_consulting', { bill_rate: '0', pay_rate: '' })).toBeNull();
  });

  it('reads a lead’s est_* fields into the form', () => {
    const v = moneyValuesFromLead({ est_bill_rate: 115, est_pay_rate: null } as never);
    expect(v.bill_rate).toBe('115');
    expect(v.pay_rate).toBe('');
  });
});

describe('printing numbers the server computed', () => {
  it('money, rates and percentages', () => {
    expect(fmtMoney(null)).toBe('—');
    expect(fmtMoney(95)).toBe('$95');
    expect(fmtMoney(4000)).toBe('$4,000');
    expect(fmtMoney(11200)).toBe('$11.2K');
    expect(fmtMoney(1288400)).toBe('$1.29M');
    expect(fmtMoney(-10)).toBe('-$10');
    expect(fmtMoney(15.6)).toBe('$15.60');
    expect(fmtMoney(2541.67)).toBe('$2,542');
    expect(fmtRate(25)).toBe('$25 / hr');
    expect(fmtPct(0.2632)).toBe('26%');
    expect(fmtPct(null)).toBe('—');
  });

  it('each type in its own unit', () => {
    const base = { bill_rate: null, project_value: null, salary: null, profit_per_hour: null, margin: null, hiring_fee: null, project_profit: null };
    expect(billLabel({ ...base, staffing_type: 'tm_consulting', bill_rate: 95 })).toBe('$95');
    expect(billLabel({ ...base, staffing_type: 'full_time', salary: 150000 })).toBe('$150.0K salary');
    expect(billLabel({ ...base, staffing_type: 'sow_package', project_value: 640000 })).toBe('$640.0K fixed');
    expect(profitLabel({ ...base, staffing_type: 'tm_consulting', profit_per_hour: 25, margin: 0.2632 })).toBe('$25 · 26%');
    expect(profitLabel({ ...base, staffing_type: 'full_time', hiring_fee: 30000 })).toBe('$30.0K one-time');
    expect(profitLabel({ ...base, staffing_type: 'sow_package', project_profit: 118000, margin: 0.1844 })).toBe('$118.0K total · 18%');
    expect(profitLabel({ ...base, staffing_type: 'tm_consulting' })).toBe('—');
  });

  it('a lead’s worth and a form preview', () => {
    expect(leadWorthLabel({ staffing_type: 'tm_consulting', est_monthly_profit: 24000, est_hiring_fees: null, est_hiring_fee: null, est_project_profit: null }))
      .toBe('$24.0K / mo');
    expect(leadWorthLabel({ staffing_type: 'full_time', est_monthly_profit: null, est_hiring_fees: 24000, est_hiring_fee: 24000, est_project_profit: null }))
      .toBe('$24.0K fee');
    const p = { has_rates: true, profit_per_hour: 25, margin: 0.2632, hiring_fee: null, project_profit: null, monthly_profit: 16000, hiring_fees: null };
    expect(previewLabel('tm_consulting', p)).toBe('$25/hr · 26%');
    expect(previewLabel('tm_consulting', { ...p, has_rates: false })).toBe('—');
  });
});

describe('RateFields', () => {
  it('shows the boxes of the chosen type, and asks for a type first', () => {
    const { rerender } = render(<RateFields type="" values={{}} onChange={() => {}} preview={null} />);
    expect(screen.getByText(/Pick the type first/)).toBeTruthy();
    rerender(<RateFields type="full_time" values={{}} onChange={() => {}} preview={null} />);
    expect(screen.getByLabelText('Salary ($/year) *')).toBeTruthy();
    expect(screen.getByLabelText('Fee % *')).toBeTruthy();
    expect(screen.queryByLabelText(/Bill rate/)).toBeNull();
    expect(screen.getByText('Hiring fee (auto)')).toBeTruthy();
  });
});

describe('MoneyCards', () => {
  const money: StaffingMoneyWithLeads = {
    monthly_billing: 42400, monthly_profit: 11200, margin: 0.2642, hiring_fees: 30000,
    possible_monthly_profit: 4000, possible_hiring_fees: 0, roles_without_rates: 0,
    possible_total: 39040,
    leads: { est_monthly_profit: 35040, est_hiring_fees: 0, est_project_profit: 0, open_leads: 2, leads_without_estimate: 0 },
  };

  it('shows the four figures with their drill-downs', () => {
    render(<MemoryRouter><MoneyCards money={money} scope="account=a1" /></MemoryRouter>);
    expect(screen.getByText('$42.4K')).toBeTruthy();
    expect(screen.getByText('$11.2K')).toBeTruthy();
    expect(screen.getByText('$30.0K')).toBeTruthy();
    expect(screen.getByText('$39.0K')).toBeTruthy();
    expect(screen.getAllByTitle('Show the opportunities with placed positions')).toHaveLength(2);
    expect(screen.getByTitle('Show the full-time hires')).toBeTruthy();
    expect(screen.getByTitle('Show the open leads with an estimate')).toBeTruthy();
  });

  it('says when requirements have no rates rather than hiding them', () => {
    render(<MemoryRouter><MoneyCards money={{
      ...money, monthly_profit: null, roles_without_rates: 2,
      unpriced: { monthly_profit_won: 2 },
    }} scope="hm=c1" /></MemoryRouter>);
    expect(screen.getByText('2 reqs — no rates entered yet')).toBeTruthy();
  });

  it('caveats a PARTIAL total instead of letting it read as complete', () => {
    render(<MemoryRouter><MoneyCards money={{
      ...money, unpriced: { monthly_billing_won: 1 },
    }} scope="hm=c1" /></MemoryRouter>);
    expect(screen.getByText(/1 req not priced yet/)).toBeTruthy();
  });

  it('caveats the figure the gap belongs to, not every card', () => {
    // Two Full-Time requirements with no rates. They have no monthly billing
    // at all — that is the shape of the product, not a gap — so only the
    // hiring-fees card is affected. The old card drove its note from
    // `roles_without_rates`, which cannot tell those two apart and
    // would have blamed the monthly cards for a full-time pricing gap.
    render(<MemoryRouter><MoneyCards money={{
      ...money, hiring_fees: null, roles_without_rates: 2,
      unpriced: { hiring_fees_won: 2 },
    }} scope="hm=c1" /></MemoryRouter>);
    expect(screen.getByText('2 reqs — no rates entered yet')).toBeTruthy();
    expect(screen.getByText('what clients pay each month for the people placed')).toBeTruthy();
    expect(screen.getByText('revenue − consultant pay')).toBeTruthy();
  });
});

describe('LeadOneTimeLines', () => {
  it('shows the open leads’ hiring fees and SOW profit as separate totals', () => {
    render(<LeadOneTimeLines leads={{ est_hiring_fees: 120000, est_project_profit: 160000 }} />);
    expect(screen.getByText('+ $120.0K est. hiring fees (leads)')).toBeTruthy();
    expect(screen.getByText('+ $160.0K est. SOW profit (leads, total)')).toBeTruthy();
  });

  it('shows only the line that has money, and nothing when both are zero', () => {
    const { container, rerender } = render(<LeadOneTimeLines leads={{ est_hiring_fees: 0, est_project_profit: 100000 }} />);
    expect(screen.queryByText(/hiring fees/)).toBeNull();
    expect(screen.getByText('+ $100.0K est. SOW profit (leads, total)')).toBeTruthy();
    rerender(<LeadOneTimeLines leads={{ est_hiring_fees: 0, est_project_profit: 0 }} />);
    expect(container.textContent).toBe('');
  });
});

describe('MoneyWorking — the (i) popup behind a money card', () => {
  const working = {
    title: 'How profit is calculated',
    steps: [
      { label: 'Bill rate after VMS fee', how: '$95 − 10% VMS fee ($9.50)', result: '$85.50 / hr' },
      { label: 'Profit per hour', how: '$85.50 − $70 pay rate', result: '$15.50 / hr' },
      { label: 'Open, per month', how: '$2,480 × 2 open', result: '$4,960 / mo' },
    ],
    note: 'A month is 160 working hours (one full-time consultant).',
  };

  it('prints every server line as is — label, how, result and the note', () => {
    render(<MoneyWorking working={working} />);
    expect(screen.getByText('How profit is calculated')).toBeInTheDocument();
    expect(screen.getByText('$95 − 10% VMS fee ($9.50)')).toBeInTheDocument();
    expect(screen.getByText('$15.50 / hr')).toBeInTheDocument();
    expect(screen.getByText('$4,960 / mo')).toBeInTheDocument();
    expect(screen.getByText(/160 working hours/)).toBeInTheDocument();
  });

  it('opens on CLICK from the card\'s (i) icon, not before', async () => {
    const { MetricCard } = await import('@/components/enterprise');
    const { TooltipProvider } = await import('@/components/ui/tooltip');
    const { fireEvent } = await import('@testing-library/react');
    render(
      <TooltipProvider>
        <MetricCard label="Profit" value="$15.50 / hr" info={<MoneyWorking working={working} />} infoTrigger="click" />
      </TooltipProvider>,
    );
    expect(screen.queryByTestId('money-working')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'How is this calculated?' }));
    expect(await screen.findByTestId('money-working')).toBeInTheDocument();
  });
});

describe('moneyNote — unknown, partial and complete', () => {
  it('explains a dash instead of letting it look like $0', () => {
    expect(moneyNote(null, 3, 'billing − consultant pay')).toBe(
      '3 reqs — no rates entered yet',
    );
  });

  it('says a real total is only partial', () => {
    expect(moneyNote(40000, 1, 'billing − consultant pay')).toBe(
      'billing − consultant pay · 1 req not priced yet',
    );
  });

  it('leaves a complete figure alone', () => {
    expect(moneyNote(40000, 0, 'billing − consultant pay')).toBe('billing − consultant pay');
    expect(moneyNote(40000, undefined, 'billing − consultant pay')).toBe('billing − consultant pay');
  });

  it('keeps a genuine zero a zero', () => {
    // Priced, no won seats. Nothing is missing, so nothing is caveated — the
    // card reads "$0 · billing − consultant pay", which is a measurement.
    expect(moneyNote(0, 0, 'billing − consultant pay')).toBe('billing − consultant pay');
  });
});

describe('the money words (2026-12-14, Manny: industry terms)', () => {
  it('placed money is a run rate; pipeline is named as pipeline', () => {
    expect(MONEY_LABELS.revenueRunRate).toBe('Monthly revenue run rate');
    expect(MONEY_LABELS.profitRunRate).toBe('Monthly profit run rate');
    expect(MONEY_LABELS.hiringFees).toBe('One-time hiring fees');
    expect(MONEY_LABELS.pipelineProfit).toBe('Pipeline monthly profit');
  });
});
