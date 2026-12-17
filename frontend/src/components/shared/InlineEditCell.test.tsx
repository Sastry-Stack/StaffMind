import React from 'react';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { InlineEditCell } from './InlineEditCell';

beforeAll(() => {
  Element.prototype.scrollIntoView = () => {};
});

const OPTIONS = [
  { value: 'inbound_marketing', label: 'Inbound Marketing' },
  { value: 'partner_referral', label: 'Partner Referral' },
];

describe('InlineEditCell — text', () => {
  it('saves the new value on Enter', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<InlineEditCell value="Old" display="Old" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'New subject' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });

    await waitFor(() => expect(onSave).toHaveBeenCalledWith('New subject'));
  });

  it('does not save when the value is unchanged', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<InlineEditCell value="Same" display="Same" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });

    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument());
    expect(onSave).not.toHaveBeenCalled();
  });

  it('abandons the edit on Escape', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<InlineEditCell value="Old" display="Old" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Discarded' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape' });

    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByText('Old')).toBeInTheDocument();
  });
});

describe('InlineEditCell — select', () => {
  it('commits as soon as an option is picked', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineEditCell
        type="select" options={OPTIONS} value="inbound_marketing"
        display="Inbound Marketing" ariaLabel="source channel" onSave={onSave}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Edit source channel' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'partner_referral' } });

    await waitFor(() => expect(onSave).toHaveBeenCalledWith('partner_referral'));
  });

  it('renders every option and marks the current one', () => {
    render(
      <InlineEditCell
        type="select" options={OPTIONS} value="partner_referral"
        display="Partner Referral" ariaLabel="source channel" onSave={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit source channel' }));

    expect(screen.getByRole('combobox')).toHaveValue('partner_referral');
    expect(screen.getAllByRole('option')).toHaveLength(2);
  });

  it('re-picking the same option saves nothing', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineEditCell
        type="select" options={OPTIONS} value="inbound_marketing"
        display="Inbound Marketing" ariaLabel="source channel" onSave={onSave}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Edit source channel' }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'inbound_marketing' } });

    await waitFor(() => expect(screen.queryByRole('combobox')).not.toBeInTheDocument());
    expect(onSave).not.toHaveBeenCalled();
  });

  it('never renders an <input type="select">', () => {
    render(
      <InlineEditCell
        type="select" options={OPTIONS} value="inbound_marketing"
        display="Inbound Marketing" ariaLabel="source channel" onSave={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit source channel' }));
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });
});

describe('InlineEditCell — custom editor', () => {
  it('renders the caller\'s control and commits what it emits', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineEditCell
        value="acc-1"
        display="Acme Technologies"
        ariaLabel="account"
        editor={({ commit }) => (
          <button type="button" onClick={() => commit('acc-2')}>pick Globex</button>
        )}
        onSave={onSave}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Edit account' }));
    fireEvent.click(screen.getByRole('button', { name: 'pick Globex' }));

    await waitFor(() => expect(onSave).toHaveBeenCalledWith('acc-2'));
  });

  it('still saves nothing when the custom editor re-picks the same value', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineEditCell
        value="acc-1"
        display="Acme Technologies"
        ariaLabel="account"
        editor={({ commit }) => (
          <button type="button" onClick={() => commit('acc-1')}>pick Acme</button>
        )}
        onSave={onSave}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Edit account' }));
    fireEvent.click(screen.getByRole('button', { name: 'pick Acme' }));

    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'pick Acme' })).not.toBeInTheDocument());
    expect(onSave).not.toHaveBeenCalled();
  });
});

describe('InlineEditCell — a refused save', () => {
  const refuse = () => vi.fn().mockRejectedValue(new Error('409 duplicate'));

  it('keeps the editor OPEN with what was typed', async () => {
    const onSave = refuse();
    render(<InlineEditCell value="Old" display="Old" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'TEst 1' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });

    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(screen.getByRole('textbox')).toHaveValue('TEst 1');
  });

  it('marks the box invalid so the field to fix is obvious', async () => {
    const onSave = refuse();
    render(<InlineEditCell value="Old" display="Old" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'TEst 1' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });

    await waitFor(() =>
      expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true'));
    expect(screen.getByRole('textbox').className).toMatch(/border-destructive/);
  });

  it('lets the user retry immediately, without reopening the cell', async () => {
    const onSave = vi.fn()
      .mockRejectedValueOnce(new Error('409'))
      .mockResolvedValueOnce(undefined);
    render(<InlineEditCell value="Old" display="Old" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Taken' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true'));

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Free name' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });

    await waitFor(() => expect(onSave).toHaveBeenNthCalledWith(2, 'Free name'));
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument());
  });

  it('clicking away from a red cell abandons the edit instead of trapping it', async () => {
    const onSave = refuse();
    render(<InlineEditCell value="Old" display="Old" ariaLabel="lead subject" onSave={onSave} />);

    fireEvent.click(screen.getByRole('button', { name: 'Edit lead subject' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'TEst 1' } });
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' });
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true'));

    fireEvent.blur(screen.getByRole('textbox'));

    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument());
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Old')).toBeInTheDocument();
  });
});

describe('InlineEditCell — a stateful custom editor', () => {
  const TwoField = ({ value, commit }: { value: string; commit: (v: string) => void }) => {
    const parsed = JSON.parse(value) as { first: string; last: string };
    const [f, setF] = React.useState(parsed.first);
    return (
      <span>
        <input aria-label="first name" value={f} onChange={(e) => setF(e.target.value)} />
        <button
          type="button"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => commit(JSON.stringify({ first: f, last: parsed.last }))}
        >
          Save
        </button>
      </span>
    );
  };

  it('commits what was TYPED, not the value it opened with', async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(
      <InlineEditCell
        value={JSON.stringify({ first: 'TEst', last: 'Test' })}
        display="TEst Test"
        ariaLabel="contact name"
        editor={({ value, commit }) => <TwoField value={value} commit={commit} />}
        onSave={onSave}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Edit contact name' }));
    fireEvent.change(screen.getByLabelText('first name'), { target: { value: 'Renamed' } });
    fireEvent.mouseDown(screen.getByRole('button', { name: 'Save' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith(JSON.stringify({ first: 'Renamed', last: 'Test' })));
  });
});
