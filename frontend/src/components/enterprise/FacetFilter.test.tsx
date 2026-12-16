/**
 * The toolbar facet control.
 *
 * The defect this exists for: a facet that brings its OWN control (a text
 * "contains" box, a date range) carries a `headerBody` and no `options`. The
 * column-header funnel knew how to mount that body; the toolbar did not, and
 * fell through to the checklist — which builds itself from `options`. So
 * Opportunity, Account and Est. Close each opened a menu offering one dead
 * row ("All Opportunity") and no way to filter at all.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { FacetFilter, type FacetConfig } from './FacetFilter';

const withBody = (over: Partial<FacetConfig> = {}): FacetConfig => ({
  key: 'name_contains',
  label: 'Opportunity',
  options: [],
  headerBody: (v, on) => (
    <input
      aria-label="contains"
      value={v}
      onChange={(e) => on(e.target.value)}
    />
  ),
  summarize: (v) => `contains "${v}"`,
  ...over,
});

const enumerated = (): FacetConfig => ({
  key: 'stage',
  label: 'Stage',
  options: [
    { value: 'qualifying', label: 'Qualifying' },
    { value: 'proposing', label: 'Proposing' },
  ],
});

describe('FacetFilter with a custom body', () => {
  it('mounts the facet’s own control, not an empty checklist', () => {
    render(<FacetFilter config={withBody()} value="" onChange={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opportunity' }));

    expect(screen.getByLabelText('contains')).toBeInTheDocument();
    // The dead row the bug produced.
    expect(screen.queryByText('All Opportunity')).not.toBeInTheDocument();
  });

  it('passes changes straight through, without closing on each one', () => {
    // Closing on change looks tidier until "Custom…" on a date range emits a
    // change with no dates yet — the popover would shut before you could
    // type them.
    const onChange = vi.fn();
    render(<FacetFilter config={withBody()} value="" onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opportunity' }));

    fireEvent.change(screen.getByLabelText('contains'), { target: { value: 'acme' } });
    expect(onChange).toHaveBeenCalledWith('acme');
    // Still open, so a two-step control can finish what it started.
    expect(screen.getByLabelText('contains')).toBeInTheDocument();
  });

  it('shows the active value on the button', () => {
    // A filter whose effect you cannot see still has to be legible without
    // opening it.
    render(<FacetFilter config={withBody()} value="acme" onChange={vi.fn()} />);
    expect(screen.getByText('contains "acme"')).toBeInTheDocument();
  });
});

describe('FacetFilter with enumerated values', () => {
  it('still buffers its ticks behind Apply', () => {
    // Regression guard: applying per tick fired one request per checkbox,
    // which is what produced a burst of ~22 calls and timeout toasts.
    const onChange = vi.fn();
    render(<FacetFilter config={enumerated()} value="" onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Stage' }));

    fireEvent.click(screen.getByText('Qualifying'));
    fireEvent.click(screen.getByText('Proposing'));
    expect(onChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /^apply/i }));
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith('qualifying,proposing');
  });
});
