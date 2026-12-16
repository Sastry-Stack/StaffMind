/**
 * TimeRangePicker — the rolling window selector on the Agent Ops pages.
 * Distinct from FiscalPeriodPicker (which selects a fiscal YEAR for revenue
 * reads); this is an operational rolling window mapping to `window_days`.
 *
 * The offered ranges changed (2026-08-26): short windows are buttons, long ones
 * moved behind "More" so the header stays a header rather than a toolbar. The
 * one behaviour worth protecting is the PROMOTION — a window chosen from More
 * must appear as a visible active button, or picking 90 days leaves every button
 * unselected and the control silently misstates what is on screen.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import {
  TimeRangePicker, TIME_RANGES, TIME_RANGES_MORE, ALL_TIME_RANGES,
} from './TimeRangePicker';

// Radix's DropdownMenu ignores a synthetic pointerdown here (the trigger stays
// data-state="closed"), but opens on Enter — and the keyboard path is the one
// worth exercising anyway, since it is how the menu is reached without a mouse.
const openMore = async () => {
  fireEvent.keyDown(
    screen.getByRole('button', { name: /More time ranges/i }),
    { key: 'Enter' },
  );
  await screen.findByRole('menuitem', { name: '30 days' });
};

describe('TimeRangePicker — the visible ranges', () => {
  it('renders a button per short range and marks the active one', () => {
    render(<TimeRangePicker value={7} onChange={() => {}} />);
    for (const r of TIME_RANGES) {
      expect(screen.getByRole('button', { name: r.label })).toBeInTheDocument();
    }
    expect(
      screen.getByRole('button', { name: '7 days' }).getAttribute('aria-pressed'),
    ).toBe('true');
  });

  it('reports the window_days of a clicked range', () => {
    const onChange = vi.fn();
    render(<TimeRangePicker value={30} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: '1 day' }));
    expect(onChange).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByRole('button', { name: '15 days' }));
    expect(onChange).toHaveBeenCalledWith(15);
  });

  it('marks exactly one range active', () => {
    render(<TimeRangePicker value={15} onChange={() => {}} />);
    const pressed = ALL_TIME_RANGES.filter((r) => {
      const b = screen.queryByRole('button', { name: r.label });
      return b?.getAttribute('aria-pressed') === 'true';
    });
    expect(pressed).toHaveLength(1);
    expect(pressed[0].days).toBe(15);
  });

  it('keeps the strip short — long windows are not buttons', () => {
    render(<TimeRangePicker value={7} onChange={() => {}} />);
    expect(screen.queryByRole('button', { name: '90 days' })).toBeNull();
    expect(screen.queryByRole('button', { name: '12 months' })).toBeNull();
  });
});

describe('TimeRangePicker — the More menu', () => {
  it('offers the long windows and reports the chosen one', async () => {
    const onChange = vi.fn();
    render(<TimeRangePicker value={7} onChange={onChange} />);
    await openMore();
    for (const r of TIME_RANGES_MORE) {
      expect(screen.getByRole('menuitem', { name: r.label })).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole('menuitem', { name: '12 months' }));
    expect(onChange).toHaveBeenCalledWith(365);
  });

  it('PROMOTES the chosen long window to a visible active button', () => {
    // Without this, choosing 90 days left every button unselected and the
    // header said nothing about what it was actually showing.
    render(<TimeRangePicker value={90} onChange={() => {}} />);
    const b = screen.getByRole('button', { name: '90 days' });
    expect(b.getAttribute('aria-pressed')).toBe('true');
  });

  it('drops the active window from the menu, since it is already a button', async () => {
    render(<TimeRangePicker value={90} onChange={() => {}} />);
    await openMore();
    expect(screen.queryByRole('menuitem', { name: '90 days' })).toBeNull();
    expect(screen.getByRole('menuitem', { name: '30 days' })).toBeInTheDocument();
  });

  it('hides the menu entirely when there is no overflow to offer', () => {
    render(<TimeRangePicker value={7} onChange={() => {}} moreRanges={[]} />);
    expect(screen.queryByRole('button', { name: /More time ranges/i })).toBeNull();
  });
});
