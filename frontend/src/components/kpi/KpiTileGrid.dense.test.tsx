/**
 * Dense KPI row — fitting real content on ONE line.
 *
 * The API labels tiles as `Won {this quarter}` (entity_kpis_service), so a
 * four-tile row stated the period four times while the period selector beside
 * it stated it once. That redundancy pushed the evidence line — and even the
 * labels themselves — off the clipped edge.
 *
 * The period is dropped for DISPLAY only: it must survive in the tooltip and in
 * the accessible name, or the fix would be deleting information rather than
 * deduplicating it.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return { ...actual, useNavigate: () => vi.fn() };
});

import { KpiTileGrid, shortTileLabel } from './KpiTileGrid';
import type { KpiTile } from '@/lib/api/endpoints';

const TILES: KpiTile[] = [
  { key: 'won_period', label: 'Won this quarter', unit: 'count', value: 1, currency: null,
    so_what: '1 won this quarter (0 prior period)', drill_to: '/opportunities',
    delta: { value: '+1', direction: 'up', positive: true } },
  { key: 'win_rate', label: 'Win rate this quarter', unit: 'percent', value: 100, currency: null,
    so_what: '1 won of 1 decided this quarter', drill_to: null },
  { key: 'closing_soon', label: 'Closing this quarter', unit: 'count', value: 4, currency: null,
    so_what: '4 due to close this quarter — chase them', drill_to: null },
] as unknown as KpiTile[];

const renderDense = () =>
  render(<MemoryRouter><KpiTileGrid tiles={TILES} dense /></MemoryRouter>);

describe('shortTileLabel', () => {
  it('drops the period phrase the selector already shows', () => {
    expect(shortTileLabel('Won this quarter')).toBe('Won');
    expect(shortTileLabel('Win rate this quarter')).toBe('Win rate');
    expect(shortTileLabel('Closing this month')).toBe('Closing');
    expect(shortTileLabel('New this week')).toBe('New');
    expect(shortTileLabel('Won this year')).toBe('Won');
  });

  it('leaves labels that carry no period phrase alone', () => {
    expect(shortTileLabel('Open opportunities')).toBe('Open opportunities');
    expect(shortTileLabel('Conversion rate')).toBe('Conversion rate');
    expect(shortTileLabel('Qualified to convert')).toBe('Qualified to convert');
  });

  it('never returns an empty label', () => {
    // A label that is ONLY the period phrase would otherwise vanish entirely.
    expect(shortTileLabel('this quarter')).toBe('this quarter');
    expect(shortTileLabel('')).toBe('');
  });

  it('only strips a TRAILING phrase, never mid-label text', () => {
    expect(shortTileLabel('Won this quarter vs last')).toBe('Won this quarter vs last');
  });
});

describe('dense row', () => {
  it('shows the shortened label but keeps the full one for tooltip and a11y', () => {
    renderDense();
    expect(screen.getByText('Won')).toBeInTheDocument();
    expect(screen.getByText('Win rate')).toBeInTheDocument();
    // The period is not lost — it is on the label's title...
    expect(screen.getByTitle('Won this quarter')).toBeInTheDocument();
    // ...and in the drill-through's accessible name.
    expect(
      screen.getByRole('button', { name: 'Won this quarter — open details' }),
    ).toBeInTheDocument();
  });

  it('keeps the evidence line — a bare number is forbidden', () => {
    renderDense();
    for (const t of TILES) {
      expect(screen.getByText(t.so_what!)).toBeInTheDocument();
    }
  });

  it('renders every tile on one row that cannot break on desktop', () => {
    const { container } = renderDense();
    const row = container.querySelector('.lg\\:flex-nowrap');
    expect(row).not.toBeNull();
    expect(row!.children).toHaveLength(TILES.length);
    // Each tile may shrink below its content so the ROW never wraps; without
    // min-w-0 a long evidence line forces a second line instead of truncating.
    // lg:flex-1 supplies the `flex: 1 1 0%` that lets it shrink — a FIXED basis
    // is what once made tiles half the page wide, so none is asserted here.
    for (const child of Array.from(row!.children)) {
      expect(child.className).toContain('min-w-0');
      expect(child.className).toContain('lg:flex-1');
      expect(child.className).not.toContain('basis-');
    }
  });
});
