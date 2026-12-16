import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import type { BriefRow } from '@/lib/api/endpoints';
import { RecordResearchRow } from './RecordResearchRow';

const fact = (value: string) => ({
  id: 'f-1', field: 'staff', value, value_number: 1340, run_id: 'run-1',
  source: { title: 'Annual report 2026', url: 'https://x.test/ar', quote: 'We employ 1,340 people.', published_at: '2026-08-14' },
});

const row = (over: Partial<BriefRow> = {}): BriefRow => ({
  field: 'staff', label: 'Staff', record_value: '1200', record_by: 'typed at intake',
  research: fact('About 1,340'), same: false, use_this: true, ...over,
});

describe('RecordResearchRow', () => {
  it('renders Record above Research and Use this only when they differ', () => {
    const onUse = vi.fn();
    const { container } = render(<RecordResearchRow row={row()} onUseThis={onUse} />);
    const order = Array.from(container.querySelectorAll('[data-line]')).map((n) => n.getAttribute('data-line'));
    expect(order).toEqual(['Record', 'Research']);
    expect(screen.getByText('typed at intake')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Use this/ }));
    expect(onUse).toHaveBeenCalledWith(row().research);
  });

  it('says they match in one line, with no Use this', () => {
    render(<RecordResearchRow row={row({ same: true, use_this: false, record_value: '1340' })} onUseThis={vi.fn()} />);
    expect(screen.getByText(/matches the research/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Use this/ })).toBeNull();
    expect(screen.queryByText('Research')).toBeNull();
  });

  it('shows Empty when the record has no value', () => {
    render(<RecordResearchRow row={row({ record_value: null, record_by: null })} onUseThis={vi.fn()} />);
    expect(screen.getByText('Empty')).toBeInTheDocument();
  });

  it('a research-only field shows no Use this', () => {
    render(<RecordResearchRow row={row({ field: 'profit', label: 'Profit', record_value: null, use_this: false })} onUseThis={vi.fn()} />);
    expect(screen.queryByRole('button', { name: /Use this/ })).toBeNull();
  });

  it('a fact from a page with no date of its own says "as of" the day it was read', () => {
    const read = { ...fact('About 1,340'), source: { ...fact('x').source, published_at: '2026-11-05', date_basis: 'read' as const } };
    render(<RecordResearchRow row={row({ research: read })} onUseThis={vi.fn()} />);
    expect(screen.getByText(/as of 5 Nov 2026/)).toBeInTheDocument();
  });
});
