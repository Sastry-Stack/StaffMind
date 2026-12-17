import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { TooltipProvider } from '@/components/ui/tooltip';

import { LeadPipeline } from './LeadPipeline';
import type { Lead, LeadStatus } from '../lib/types';

const statusCfgFor = (s: LeadStatus) => ({ label: s, pillClass: '' });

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
    expect(screen.getAllByText('732').length).toBeGreaterThan(0);
    expect(screen.queryByText('200')).toBeNull();
  });

  it('falls back to the page when the server count is absent', () => {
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
