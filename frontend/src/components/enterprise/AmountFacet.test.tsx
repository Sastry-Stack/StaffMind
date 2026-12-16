/**
 * AmountFacet — the ONE money-range filter control (rule 12).
 *
 * What these tests hold:
 *
 *   • the encode/decode pair is the single translation between "what the user
 *     picked" and "the two INCLUSIVE bounds the API takes". Every grid's
 *     toApiParams calls `decodeAmount`, so if this pair is wrong, the list and
 *     its export are wrong together and silently.
 *   • an unreadable filter string means NO filter, never a guessed one — a
 *     stale saved view must show the unfiltered list, not a wrong subset.
 *   • Apply is never disabled for a value the user can see and fix, and an
 *     inverted range is ANSWERED rather than swallowed (rule 12 amendment: a
 *     grey button refuses silently).
 *   • the honest note is present: amounts are compared as stored (no FX), and
 *     rows with no amount are excluded.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { AmountFacet, encodeAmount, decodeAmount, summarizeAmount } from './AmountFacet';

describe('encodeAmount / decodeAmount', () => {
  it('maps each comparison onto the inclusive bounds the API takes', () => {
    expect(decodeAmount(encodeAmount('gte', '50000', ''))).toEqual({ min: '50000' });
    expect(decodeAmount(encodeAmount('lte', '250000', ''))).toEqual({ max: '250000' });
    expect(decodeAmount(encodeAmount('between', '50000', '250000')))
      .toEqual({ min: '50000', max: '250000' });
    // "=" is expressed as min == max rather than a separate operator on the
    // wire, which is why the server needs no operator enum to validate.
    expect(decodeAmount(encodeAmount('eq', '50000', '')))
      .toEqual({ min: '50000', max: '50000' });
  });

  it('sends NOTHING when there is nothing to send', () => {
    expect(encodeAmount('gte', '', '')).toBe('');
    // `between` with only one end is not half a filter -- it is no filter.
    expect(encodeAmount('between', '50000', '')).toBe('');
    expect(decodeAmount('')).toEqual({});
    expect(decodeAmount(undefined)).toEqual({});
    expect(decodeAmount(null)).toEqual({});
  });

  it('treats an unreadable string as NO filter, never a guess', () => {
    // The realistic source of these is a saved view written by an older build.
    // Inventing a bound from a string we cannot parse would hide rows the user
    // is entitled to see -- strictly worse than ignoring the filter.
    for (const junk of ['gte:', 'gte:abc', 'nonsense', ':50000', 'between:50000:x']) {
      expect(decodeAmount(junk)).toEqual({});
    }
  });

  it('normalises the number so one filter has one representation', () => {
    // '050000' and '50000' must not produce two different facet strings, or
    // the grid's query cache treats them as two different filters.
    expect(encodeAmount('gte', '050000', '')).toBe(encodeAmount('gte', '50000', ''));
  });
});

describe('summarizeAmount', () => {
  it('renders the active comparison through the shared money formatter', () => {
    expect(summarizeAmount('gte:50000')).toBe('≥ $50,000');
    expect(summarizeAmount('lte:250000')).toBe('≤ $250,000');
    expect(summarizeAmount('eq:50000')).toBe('= $50,000');
    expect(summarizeAmount('between:50000:250000')).toBe('$50,000 – $250,000');
  });

  it('is empty when no filter is applied, so the trigger shows no badge', () => {
    expect(summarizeAmount('')).toBe('');
    expect(summarizeAmount('gte:abc')).toBe('');
  });
});

const open = (props: Partial<Parameters<typeof AmountFacet>[0]> = {}) => {
  const onChange = vi.fn();
  render(
    <AmountFacet label="Expected TCV" value="" onChange={onChange} noun="Deals" {...props} />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Expected TCV' }));
  return onChange;
};

describe('AmountFacet', () => {
  it('applies the picked comparison as a single facet string', () => {
    const onChange = open();
    fireEvent.change(screen.getByLabelText('Expected TCV amount'), {
      target: { value: '50000' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onChange).toHaveBeenCalledWith('gte:50000');
  });

  it('reveals a second box for `between` and only for `between`', () => {
    open();
    expect(screen.queryByLabelText('Expected TCV to')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Expected TCV comparison'), {
      target: { value: 'between' },
    });
    expect(screen.getByLabelText('Expected TCV to')).toBeInTheDocument();
    // ...and it goes away again, so a leftover second value cannot be applied.
    fireEvent.change(screen.getByLabelText('Expected TCV comparison'), {
      target: { value: 'lte' },
    });
    expect(screen.queryByLabelText('Expected TCV to')).not.toBeInTheDocument();
  });

  it('ANSWERS an inverted range instead of applying it', () => {
    const onChange = open();
    fireEvent.change(screen.getByLabelText('Expected TCV comparison'), {
      target: { value: 'between' },
    });
    fireEvent.change(screen.getByLabelText('Expected TCV from'), {
      target: { value: '300000' },
    });
    fireEvent.change(screen.getByLabelText('Expected TCV to'), {
      target: { value: '100000' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      /second amount must be at least the first/i,
    );
  });

  it('never disables Apply for a value the user can see and fix', () => {
    // A grey button refuses silently and never says which box is the problem.
    // The click has to LAND so the control can answer it.
    const onChange = open();
    const apply = screen.getByRole('button', { name: 'Apply' });
    expect(apply).not.toBeDisabled();
    fireEvent.click(apply);
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(/enter an amount/i);
  });

  it('clears back to no filter', () => {
    const onChange = open({ value: 'gte:50000' });
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(onChange).toHaveBeenCalledWith('');
  });

  it('seeds its draft from the applied value, so reopening shows what is in force', () => {
    open({ value: 'between:50000:250000' });
    expect(screen.getByLabelText('Expected TCV comparison')).toHaveValue('between');
    expect(screen.getByLabelText('Expected TCV from')).toHaveValue(50000);
    expect(screen.getByLabelText('Expected TCV to')).toHaveValue(250000);
  });

  it('states that amounts are compared as stored and unvalued rows drop out', () => {
    open();
    expect(screen.getByText(/compared as entered/i)).toBeInTheDocument();
    expect(screen.getByText(/Deals with no amount are excluded/i)).toBeInTheDocument();
  });

  it('NAMES the currencies when the book holds more than one', () => {
    // tcv_amount is stored per deal in its own currency and nothing is
    // FX-converted in a WHERE clause, so a mixed book must not be described as
    // if it were single-currency.
    open({ currencyMix: { USD: 40, INR: 3, EUR: 1 } });
    expect(screen.getByText(/EUR, INR, USD/)).toBeInTheDocument();
  });

  it('states the single currency plainly when there is only one', () => {
    open({ currencyMix: { USD: 40 } });
    expect(screen.getByText(/Amounts in USD/)).toBeInTheDocument();
  });
});

describe('AmountFacet — percent mode', () => {
  const openPct = (props: Partial<Parameters<typeof AmountFacet>[0]> = {}) => {
    const onChange = vi.fn();
    render(
      <AmountFacet
        label="Probability" value="" onChange={onChange}
        format="percent" note="Won deals sit at 100% and lost at 0%."
        {...props}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Probability' }));
    return onChange;
  };

  it('renders the value as a percentage, not as money', () => {
    expect(summarizeAmount('gte:70', 'USD', 'percent')).toBe('≥ 70%');
    expect(summarizeAmount('between:60:80', 'USD', 'percent')).toBe('60% – 80%');
    // the same string in money mode must NOT read as a percentage
    expect(summarizeAmount('gte:70')).toBe('≥ $70');
  });

  it('encodes identically to money mode — the wire shape does not change', () => {
    // The format is a rendering concern only. If it leaked into the encoding,
    // a saved view would decode differently depending on the control's props.
    expect(encodeAmount('gte', '70', '')).toBe('gte:70');
    expect(decodeAmount('gte:70')).toEqual({ min: '70' });
  });

  it('refuses a value above 100 inline, before any request', () => {
    const onChange = openPct();
    fireEvent.change(screen.getByLabelText('Probability amount'), {
      target: { value: '150' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(/between 0 and 100/i);
  });

  it('accepts exactly 100 — the bound is inclusive', () => {
    const onChange = openPct();
    fireEvent.change(screen.getByLabelText('Probability amount'), {
      target: { value: '100' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onChange).toHaveBeenCalledWith('gte:100');
  });

  it("shows the caller note instead of the currency line", () => {
    // probability_pct is NOT NULL, so "rows with no amount are excluded" would
    // be false here. The honest caveat is that closed deals are pinned.
    openPct();
    expect(screen.getByText(/Won deals sit at 100%/)).toBeInTheDocument();
    expect(screen.queryByText(/compared as entered/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/no amount are excluded/i)).not.toBeInTheDocument();
  });

  it('still shows the currency line in money mode', () => {
    open();
    expect(screen.getByText(/compared as entered/i)).toBeInTheDocument();
  });
});
