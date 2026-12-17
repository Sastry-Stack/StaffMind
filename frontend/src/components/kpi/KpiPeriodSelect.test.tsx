import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { KpiPeriodSelect } from './KpiPeriodSelect';

const open = (onChange = vi.fn()) => {
  const utils = render(
    <KpiPeriodSelect value={{ period: 'quarter' }} onChange={onChange} />,
  );
  fireEvent.click(screen.getByLabelText('KPI period'));
  return { ...utils, onChange };
};

describe('KpiPeriodSelect — custom range fields', () => {
  it('labels the two dates visibly, so they are not two identical boxes', () => {
    open();
    expect(screen.getByLabelText('From')).toBeInTheDocument();
    expect(screen.getByLabelText('To')).toBeInTheDocument();
  });

  it('gives each date input the FULL width — never flex-1 sharing one row', () => {
    open();
    for (const name of ['From', 'To']) {
      const input = screen.getByLabelText(name);
      expect(input.className).toContain('w-full');
      expect(input.className).not.toContain('flex-1');
    }
  });

  it('keeps both as real date controls', () => {
    open();
    expect(screen.getByLabelText('From')).toHaveAttribute('type', 'date');
    expect(screen.getByLabelText('To')).toHaveAttribute('type', 'date');
  });

  it('guards against an inverted range via min/max', () => {
    open();
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-03-01' } });
    expect(screen.getByLabelText('To')).toHaveAttribute('min', '2026-03-01');
  });

  it('reports a custom range to the caller', () => {
    const { onChange } = open();
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-03-01' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-03-31' } });
    expect(onChange).toHaveBeenCalled();
    const last = onChange.mock.calls.at(-1)?.[0];
    expect(last).toMatchObject({ period: 'custom', start: '2026-03-01', end: '2026-03-31' });
  });
});

describe('KpiPeriodSelect — custom range label', () => {
  const trigger = (range: { period: 'custom'; start: string; end: string }) => {
    render(<KpiPeriodSelect value={range} onChange={vi.fn()} />);
    return screen.getByLabelText('KPI period').textContent ?? '';
  };

  it('shows the year when the range spans more than one year', () => {
    const label = trigger({ period: 'custom', start: '2023-01-28', end: '2026-07-28' });
    expect(label).toContain('2023');
    expect(label).toContain('2026');
  });

  it('shows the year when the range sits entirely in a PAST year', () => {
    const label = trigger({ period: 'custom', start: '2024-01-01', end: '2024-03-31' });
    expect(label).toContain('2024');
  });

  it('omits the year only when both ends are in the current year', () => {
    const y = new Date().getFullYear();
    const label = trigger({ period: 'custom', start: `${y}-01-01`, end: `${y}-03-31` });
    expect(label).not.toContain(String(y));
  });

  it('still shows the plain word for a named period', () => {
    render(<KpiPeriodSelect value={{ period: 'quarter' }} onChange={vi.fn()} />);
    expect(screen.getByLabelText('KPI period').textContent).toContain('Quarter');
  });
});

describe('KpiPeriodSelect — a long range must not widen the row', () => {
  it('caps the pill and truncates, keeping the full range in the title', () => {
    render(
      <KpiPeriodSelect
        value={{ period: 'custom', start: '2022-01-28', end: '2026-07-28' }}
        onChange={vi.fn()}
      />,
    );
    const trigger = screen.getByLabelText('KPI period');
    expect(trigger.className).toContain('max-w-[15rem]');
    expect(trigger).toHaveAttribute('title', expect.stringContaining('2022'));
    expect(trigger.querySelector('.truncate')).not.toBeNull();
  });
});
