/**
 * OpportunityPipeline — chips must count the POPULATION, not the loaded page.
 *
 * The page loads deals with page_size=200. On a 483-deal book the strip read
 * "All 200", and Won/Lost read 55/69 against a real 143/262 — the closed deals
 * past the page boundary simply were not counted.
 *
 * The strip's lens matters too: Won and Lost are their OWN chips here, so the
 * stage chips must count OPEN deals only. Counting every deal by stage would
 * show "Closing 418" beside "Won 143" and double-count every closed deal.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { TooltipProvider } from '@/components/ui/tooltip';

import { OpportunityPipeline } from './OpportunityPipeline';
import type { Opportunity } from '../lib/types';

const page = (n: number): Opportunity[] =>
  Array.from({ length: n }, (_, i) => ({
    id: `o${i}`,
    name: `Deal ${i}`,
    stage: 'qualifying',
    probability: 10,
    daysInStage: 1,
    value: 1000,
  }) as unknown as Opportunity);

const counts = {
  all: 483,
  won: 143,
  lost: 262,
  hot: 0,
  high_prob: 0,
  open_stages: { qualifying: 53, developing: 10, proposing: 2, closing: 13 },
};

describe('OpportunityPipeline counts', () => {
  it('shows the population total, not the page size', () => {
    render(
      <OpportunityPipeline
        opps={page(200)} counts={counts} filter="all"
        onFilterChange={vi.fn()} compact
      />,
    );
    expect(screen.getAllByText('483').length).toBeGreaterThan(0);
    expect(screen.queryByText('200')).toBeNull();
  });

  it('counts Won and Lost across the whole book', () => {
    render(
      <OpportunityPipeline
        opps={page(200)} counts={counts} filter="all"
        onFilterChange={vi.fn()} compact
      />,
    );
    expect(screen.getAllByText('143').length).toBeGreaterThan(0);
    expect(screen.getAllByText('262').length).toBeGreaterThan(0);
  });

  it('uses the OPEN-only lens for stage chips', () => {
    // 13 open 'closing' deals, not the 418 that sit in that stage including
    // closed ones — otherwise the strip double-counts against Won/Lost.
    render(
      <OpportunityPipeline
        opps={page(200)} counts={counts} filter="all"
        onFilterChange={vi.fn()} compact
      />,
    );
    expect(screen.getAllByText('13').length).toBeGreaterThan(0);
    expect(screen.queryByText('418')).toBeNull();
  });

  it('falls back to the page when no server counts are supplied', () => {
    render(
      <TooltipProvider>
        <OpportunityPipeline
          opps={page(9)} filter="all" onFilterChange={vi.fn()} compact={false}
        />
      </TooltipProvider>,
    );
    expect(screen.getAllByText('9').length).toBeGreaterThan(0);
  });
});
