import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';

import type { BriefSlot } from '@/lib/api/endpoints';
import { AtAGlanceStrip } from './AtAGlanceStrip';

const slot = (over: Partial<BriefSlot>): BriefSlot => ({
  key: 'k', label: 'L', value: null, source: null, likely: false, new: false, looked_for: null, ...over,
});

const SLOTS: BriefSlot[] = [
  slot({ key: 'whats_new', label: "What's new", value: 'Preferred supplier for Harrow', new: true,
    source: { title: 'Grocery Trade News', url: 'https://x.test/g', quote: 'Named preferred supplier.', published_at: '2026-10-30' } }),
  slot({ key: 'who_we_know', label: 'Who we know there', value: 'Tomás Herrera, CFO' }),
  slot({ key: 'size', label: 'Company size and results', looked_for: 'Looked for, not found: staff numbers, revenue and profit.' }),
  slot({ key: 'worth_knowing', label: 'Worth knowing', value: 'Likely a reorganisation', likely: true }),
  slot({ key: 'competitors', label: 'Competitor activity' }),
];

describe('AtAGlanceStrip', () => {
  it('always shows the five slots, each with its value, source or what was looked for', () => {
    render(<AtAGlanceStrip slots={SLOTS} />);
    expect(screen.getByText('At a glance')).toBeInTheDocument();
    const labels = screen.getAllByTestId('glance-slot').map((n) => n.getAttribute('data-key'));
    expect(labels).toEqual(['whats_new', 'who_we_know', 'size', 'worth_knowing', 'competitors']);
    const fresh = screen.getAllByTestId('glance-slot')[0];
    expect(within(fresh).getByText('New')).toBeInTheDocument();
    expect(within(fresh).getByRole('link', { name: 'Grocery Trade News' })).toBeInTheDocument();
    expect(screen.getByText('Looked for, not found: staff numbers, revenue and profit.')).toBeInTheDocument();
    expect(within(screen.getAllByTestId('glance-slot')[3]).getByText('Likely')).toBeInTheDocument();
  });

  it('never says "not found" for a slot nothing has looked for yet', () => {
    render(<AtAGlanceStrip slots={SLOTS} />);
    const empty = screen.getAllByTestId('glance-slot')[4];
    expect(empty.textContent).not.toMatch(/not found/i);
    expect(within(empty).getByText('Not checked yet')).toBeInTheDocument();
  });
});
