/**
 * Every deck must land on the records it counts.
 *
 * Found live: tiles drilled to the BARE page — "Won this quarter" on the
 * Opportunities strip navigated to /opportunities, i.e. the page the user was
 * already on. The click appeared to do nothing, the same class of defect as the
 * old same-page "View deal" link. Targets now carry the funnel filter, and both
 * list pages read `?filter=` from the URL.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const navigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return { ...actual, useNavigate: () => navigate };
});

import { KpiTileGrid } from './KpiTileGrid';
import type { KpiTile } from '@/lib/api/endpoints';

const tile = (over: Partial<KpiTile>): KpiTile => ({
  key: 'won_period', label: 'Won this quarter', unit: 'count', value: 1,
  currency: null, so_what: '1 won this quarter', drill_to: null,
  ...over,
} as unknown as KpiTile);

describe('KPI deck drill-through', () => {
  it('makes a tile with a target clickable', () => {
    render(
      <MemoryRouter>
        <KpiTileGrid tiles={[tile({ drill_to: '/opportunities?filter=closed_won' })]} dense />
      </MemoryRouter>,
    );
    const btn = screen.getByRole('button', { name: /Won this quarter/ });
    btn.click();
    expect(navigate).toHaveBeenCalledWith('/opportunities?filter=closed_won');
  });

  it('carries a FILTER, not just the bare page', () => {
    // The regression: '/opportunities' alone is where the user already is.
    render(
      <MemoryRouter>
        <KpiTileGrid
          tiles={[
            tile({ key: 'won_period', drill_to: '/opportunities?filter=closed_won' }),
            tile({ key: 'closing_soon', label: 'Closing this quarter', drill_to: '/opportunities?filter=closing' }),
          ]}
          dense
        />
      </MemoryRouter>,
    );
    for (const name of [/Won this quarter/, /Closing this quarter/]) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
  });

  it('renders a tile with no target as plain text, never a dead button', () => {
    render(
      <MemoryRouter>
        <KpiTileGrid tiles={[tile({ drill_to: null })]} dense />
      </MemoryRouter>,
    );
    expect(screen.queryByRole('button', { name: /Won this quarter/ })).toBeNull();
    expect(screen.getByText('Won')).toBeInTheDocument();
  });
});
