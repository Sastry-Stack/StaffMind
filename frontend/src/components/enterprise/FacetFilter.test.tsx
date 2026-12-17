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
    expect(screen.queryByText('All Opportunity')).not.toBeInTheDocument();
  });

  it('passes changes straight through, without closing on each one', () => {
    const onChange = vi.fn();
    render(<FacetFilter config={withBody()} value="" onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Opportunity' }));

    fireEvent.change(screen.getByLabelText('contains'), { target: { value: 'acme' } });
    expect(onChange).toHaveBeenCalledWith('acme');
    expect(screen.getByLabelText('contains')).toBeInTheDocument();
  });

  it('shows the active value on the button', () => {
    render(<FacetFilter config={withBody()} value="acme" onChange={vi.fn()} />);
    expect(screen.getByText('contains "acme"')).toBeInTheDocument();
  });
});

describe('FacetFilter with enumerated values', () => {
  it('still buffers its ticks behind Apply', () => {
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
