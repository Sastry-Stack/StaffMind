import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render as rtlRender, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import type { BriefRow } from '@/lib/api/endpoints';
import { AboutCompanyCard } from './AboutCompanyCard';

const render = (ui: React.ReactElement) => rtlRender(<MemoryRouter>{ui}</MemoryRouter>);

const fact = {
  id: 'f-2', field: 'revenue', value: '£640 million', value_number: 640000000, run_id: 'run-1',
  source: { title: 'Annual report', url: 'https://x.test/annual-report', quote: 'Turnover £640.3m.', published_at: '2026-04-30' },
};
const rows: BriefRow[] = [
  { field: 'revenue', label: 'Revenue', record_value: null, record_by: null, research: fact, same: false, use_this: true },
  { field: 'with_us', label: 'With us', record_value: 'Active customer', record_by: null, research: null, same: false, use_this: false },
];

describe('AboutCompanyCard', () => {
  it('lists the rows, the Use this note and what was looked for and not found', () => {
    const onUse = vi.fn();
    render(
      <AboutCompanyCard
        kind="accounts"
        recordId="a1"
        about={{ rows, not_found: ['Profit', 'Leadership'] }}
        onUseThis={onUse}
      />,
    );
    expect(screen.getByText('About the company')).toBeInTheDocument();
    // No sentence explaining how the card works (owner, 2026-11-05).
    expect(screen.queryByText(/says first|Use this copies/)).toBeNull();
    expect(screen.getByText('Active customer')).toBeInTheDocument();
    expect(screen.getByText(/Looked for, not found:/)).toBeInTheDocument();
    expect(screen.getByText(/Profit · Leadership/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the account' })).toHaveAttribute('href', '/accounts?account_id=a1');
    fireEvent.click(screen.getByRole('button', { name: /Use this/ }));
    expect(onUse).toHaveBeenCalledWith(fact);
  });

  it('says nothing about "not found" when nothing was looked for', () => {
    const { container } = render(
      <AboutCompanyCard kind="accounts" recordId="a1" onUseThis={vi.fn()}
        about={{ rows, not_found: [] }} />,
    );
    expect(container.textContent).not.toMatch(/not found/i);
  });
});
