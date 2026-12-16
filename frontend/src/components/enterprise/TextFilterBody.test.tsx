/**
 * The per-column "contains" filter.
 *
 * Before this existed, a column could only have a header funnel if its facet
 * carried an enumerated `options` list, so every TEXT column in the product
 * (Opportunity name, Account, Lead subject) offered sort and nothing else.
 * That is what "all I see is sort A-Z / Z-A" meant.
 *
 * What is worth pinning here is the APPLY timing. Every applied filter is a
 * server round trip that remounts the table, so filtering per keystroke would
 * refetch on every letter and pull the popover out from under the cursor.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { TextFilterBody } from './TextFilterBody';

const setup = (value = '') => {
  const onChange = vi.fn();
  render(<TextFilterBody value={value} onChange={onChange} />);
  return { onChange, input: screen.getByRole('textbox') as HTMLInputElement };
};

describe('TextFilterBody', () => {
  it('does NOT filter on every keystroke', () => {
    const { onChange, input } = setup();
    fireEvent.change(input, { target: { value: 'acme' } });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('applies on Enter', () => {
    const { onChange, input } = setup();
    fireEvent.change(input, { target: { value: 'acme' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onChange).toHaveBeenCalledWith('acme');
  });

  it('applies on blur, so clicking away does not silently discard it', () => {
    const { onChange, input } = setup();
    fireEvent.change(input, { target: { value: 'contoso' } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenCalledWith('contoso');
  });

  it('does not re-apply an unchanged value', () => {
    // Reopening a funnel and clicking away must not trigger a refetch.
    const { onChange, input } = setup('acme');
    fireEvent.blur(input);
    expect(onChange).not.toHaveBeenCalled();
  });

  it('Escape abandons the draft rather than applying it', () => {
    const { onChange, input } = setup('acme');
    fireEvent.change(input, { target: { value: 'acme corp' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input.value).toBe('acme');
    expect(onChange).not.toHaveBeenCalled();
  });

  it('has an Apply button, because clicking away is not an affordance', () => {
    // The body buffers so a filter costs one refetch, not one per keystroke.
    // That is right, but with no footer the only way to commit was to click
    // outside — the one gesture a user reads as "cancel". Enter and blur
    // still work; the button is what SAYS so.
    const { onChange, input } = setup();
    fireEvent.change(input, { target: { value: 'acme' } });
    fireEvent.click(screen.getByRole('button', { name: /^apply$/i }));
    expect(onChange).toHaveBeenCalledWith('acme');
  });

  it('Clear removes the filter immediately', () => {
    const { onChange } = setup('acme');
    fireEvent.click(screen.getByRole('button', { name: /clear/i }));
    expect(onChange).toHaveBeenCalledWith('');
  });

  it('re-seeds when the applied value changes underneath it', () => {
    // "Clear filters" / applying a saved view / a KPI drill all change the
    // facet from outside. Without this the funnel would keep showing text
    // that is no longer in force.
    const onChange = vi.fn();
    const { rerender } = render(
      <TextFilterBody value="acme" onChange={onChange} />,
    );
    expect((screen.getByRole('textbox') as HTMLInputElement).value).toBe('acme');
    rerender(<TextFilterBody value="" onChange={onChange} />);
    expect((screen.getByRole('textbox') as HTMLInputElement).value).toBe('');
  });

  it('focuses itself, because the funnel exists to be typed into', () => {
    const { input } = setup();
    expect(document.activeElement).toBe(input);
  });
});
