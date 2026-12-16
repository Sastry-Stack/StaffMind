/**
 * LeadPipeline — the chips must count the POPULATION, not the fetched page.
 *
 * The page loads leads with page_size=200 (the server's hard maximum) and this
 * component used to count that array. With 732 leads every chip read "200"
 * beside a grid that said 732 — a wrong number wearing the clothes of a right
 * one. Server counts now arrive via `counts`; the array stays as a fallback.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { TooltipProvider } from '@/components/ui/tooltip';

import { LeadPipeline } from './LeadPipeline';
import type { Lead, LeadStatus } from '../lib/types';

const statusCfgFor = (s: LeadStatus) => ({ label: s, pillClass: '' });

/** A page of leads — deliberately fewer than the counts, like the real cap. */
const page = (n: number): Lead[] =>
  Array.from({ length: n }, (_, i) => ({
    id: `l${i}`,
    subject: `Lead ${i}`,
    status: 'new' as LeadStatus,
    mqlStatus: 'pending',
    sqlStatus: 'pending',
  }) as unknown as Lead);

describe('LeadPipeline counts', () => {
  it('prefers the server count over the length of the loaded page', () => {
    render(
      <LeadPipeline
        leads={page(200)}
        counts={{ all: 732, new: 732, mql_pending: 732 }}
        filter="all"
        onFilterChange={vi.fn()}
        statusCfgFor={statusCfgFor}
        compact
      />,
    );
    // The number the user complained about must not appear as a count.
    expect(screen.getAllByText('732').length).toBeGreaterThan(0);
    expect(screen.queryByText('200')).toBeNull();
  });

  it('falls back to the page when the server count is absent', () => {
    // Board view, an org with no KPI payload yet, or a load still in flight —
    // showing nothing would be worse than showing the page.
    render(
      <LeadPipeline
        leads={page(7)}
        filter="all"
        onFilterChange={vi.fn()}
        statusCfgFor={statusCfgFor}
        compact
      />,
    );
    expect(screen.getAllByText('7').length).toBeGreaterThan(0);
  });

  it('uses the server total for share percentages, not the page size', () => {
    // The per-stage share was dividing by the page length, so a stage with 100
    // of 732 leads rendered as 50% of 200 rather than 14% of 732.
    const { container } = render(
      <TooltipProvider>
        <LeadPipeline
          leads={page(200)}
          counts={{ all: 732, new: 100 }}
          filter="all"
          onFilterChange={vi.fn()}
          statusCfgFor={statusCfgFor}
          compact={false}
        />
      </TooltipProvider>,
    );
    expect(container.textContent).toContain('732');
    expect(container.textContent).not.toContain('50%');
  });

  it('does not mix a population count with a page count on one row', () => {
    // Every chip reads from the same source: if `counts` has the key it wins,
    // and a missing key falls back for THAT chip only — never a silent mix of
    // "732 total" beside "200 new".
    render(
      <LeadPipeline
        leads={page(200)}
        counts={{ all: 732, new: 500 }}
        filter="all"
        onFilterChange={vi.fn()}
        statusCfgFor={statusCfgFor}
        compact
      />,
    );
    expect(screen.getAllByText('732').length).toBeGreaterThan(0);
    expect(screen.getAllByText('500').length).toBeGreaterThan(0);
  });
});
