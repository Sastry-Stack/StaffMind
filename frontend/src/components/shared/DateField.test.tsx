/**
 * DateField — the ONE date input (rule 12).
 *
 * The bugs this component exists to kill, asserted so they cannot come back:
 *
 *  1. A native `<input type="date">` anywhere in a form we own. Its popup is
 *     drawn by the browser, so it can match neither the theme nor the viewport
 *     — that is what put the calendar off the bottom of the screen on the
 *     opportunity create forms (UAT 2026-08-26).
 *  2. Placement left to Radix's defaults. `side`/`sideOffset`/`collisionPadding`
 *     are pinned, and a source-level check keeps them pinned, because a popover
 *     that opens off screen is not something a unit test can see in jsdom.
 *  3. A local ISO conversion via `toISOString()`, which shifts the day backwards
 *     for anyone east of UTC.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { DateField } from './DateField';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { toast } from 'sonner';

const errorToast = (toast as unknown as { error: ReturnType<typeof vi.fn> }).error;

const SRC = fs.readFileSync(
  path.resolve(__dirname, 'DateField.tsx'),
  'utf8',
);
/** Comments quote the very strings under test, so strip them first — asserting
 *  on our own prose proves nothing about the markup. */
const CODE = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

describe('DateField — rendering', () => {
  it('shows the placeholder when empty and the formatted date when set', () => {
    const { rerender } = render(
      <DateField value="" onChange={() => {}} placeholder="Pick a date" />,
    );
    expect(screen.getByRole('button', { name: /pick a date/i })).toBeInTheDocument();

    rerender(<DateField value="2026-12-31" onChange={() => {}} />);
    // date-fns 'PPP' — the exact wording is locale-shaped, so assert the parts.
    const trigger = screen.getAllByRole('button')[0];
    expect(trigger.textContent).toMatch(/2026/);
    expect(trigger.textContent).toMatch(/December|Dec/);
  });

  it('is NOT a native date input — the browser must not draw this calendar', () => {
    const { container } = render(<DateField value="" onChange={() => {}} />);
    expect(container.querySelector('input[type="date"]')).toBeNull();
  });

  it('offers a clear affordance only when a value is set', () => {
    const { rerender } = render(<DateField value="" onChange={() => {}} />);
    expect(screen.queryByLabelText(/clear date/i)).toBeNull();

    rerender(<DateField value="2026-12-31" onChange={() => {}} />);
    expect(screen.getByLabelText(/clear date/i)).toBeInTheDocument();
  });

  it('clears to an empty string, not null or undefined', () => {
    const onChange = vi.fn();
    render(<DateField value="2026-12-31" onChange={onChange} />);
    fireEvent.click(screen.getByLabelText(/clear date/i));
    expect(onChange).toHaveBeenCalledWith('');
  });

  it('hides the clear affordance when allowClear is off', () => {
    render(<DateField value="2026-12-31" onChange={() => {}} allowClear={false} />);
    expect(screen.queryByLabelText(/clear date/i)).toBeNull();
  });
});

describe('DateField — refusals ride the shared guard', () => {
  beforeEach(() => { errorToast.mockReset(); });

  /** A host that blocks the field on submit, the way a real form does. */
  const Guarded = () => {
    const guard = useFieldGuard<'close'>();
    return (
      <div>
        <DateField value="" onChange={() => {}} guard={guard} field="close" />
        <button type="button" onClick={() => guard.block('close', 'Set the expected close date.')}>
          Submit
        </button>
      </div>
    );
  };

  it('marks the trigger aria-invalid and announces the reason', async () => {
    render(<Guarded />);
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));

    await waitFor(() => {
      expect(screen.getAllByRole('button')[0]).toHaveAttribute('aria-invalid', 'true');
    });
    // The sentence is sr-only but present — a screen-reader user gets neither
    // the colour nor the scroll position.
    expect(screen.getByRole('alert')).toHaveTextContent(/expected close date/i);
    expect(errorToast).toHaveBeenCalledWith('Set the expected close date.');
  });

  it('renders no error slot at all when given no guard', () => {
    render(<DateField value="" onChange={() => {}} />);
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('DateField — the placement contract (source-level)', () => {
  // jsdom has no layout, so "does it open off screen" is unobservable here.
  // These pin the props that decide it; the visual proof is the live check.
  it('pins side, offset and collision padding rather than defaulting', () => {
    expect(CODE).toMatch(/side="bottom"/);
    expect(CODE).toMatch(/sideOffset=\{\d+\}/);
    expect(CODE).toMatch(/collisionPadding=\{\d+\}/);
  });

  it('sets modal on the Popover so it works inside a Dialog', () => {
    // PopoverContent is portaled to body — outside the Dialog's subtree, where
    // react-remove-scroll blocks wheel events.
    expect(CODE).toMatch(/<Popover[^>]*\smodal\b/);
  });

  it('builds the ISO string from local date parts, never toISOString', () => {
    expect(CODE).not.toMatch(/toISOString/);
    expect(CODE).toMatch(/getFullYear\(\)/);
  });

  it('offers month AND year dropdowns, not just month arrows', () => {
    // A close date is routinely a year out. With arrows alone that is twelve
    // clicks, which is why this was reported as "cannot select year and month
    // in a hierarchical way".
    expect(CODE).toMatch(/captionLayout="dropdown-buttons"/);
    expect(CODE).toMatch(/fromYear=/);
    expect(CODE).toMatch(/toYear=/);
  });
});

describe('the caption is drawn by us, not by the browser', () => {
  // Three attempts got here. (1) A native <input type="date"> — browser-drawn
  // popup, off screen, unthemeable. (2) captionLayout="dropdown" — fixed the
  // calendar but left two native <select>s whose OPTION LISTS the browser draws,
  // with the OS blue highlight and square corners. (3) our own Select, below.
  const CAL = fs.readFileSync(
    path.resolve(__dirname, '../ui/calendar.tsx'), 'utf8',
  ).replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

  it('overrides the library Dropdown with our themed one', () => {
    expect(CAL).toMatch(/Dropdown:\s*CalendarDropdown/);
    expect(CAL).toContain('calendar-dropdown');
  });

  it('groups month and year in ONE bordered control', () => {
    // Two separately-bordered boxes read as two floating pills.
    const m = /caption_dropdowns:\s*cn\(([\s\S]*?)\)/.exec(CAL);
    expect(m, 'no caption_dropdowns group found').not.toBeNull();
    expect(m![1]).toMatch(/border/);
    expect(m![1]).toMatch(/divide-x/);
    expect(CAL).toMatch(/dropdown_month:\s*"relative"/);
  });

  it('keeps the caption label inline so the chevron cannot wrap', () => {
    // As a block it wrapped under the text, which is what made the control look
    // tall and lopsided.
    const m = /caption_label:\s*"([^"]*)"/.exec(CAL);
    expect(m![1]).toMatch(/inline-flex/);
    expect(m![1]).toMatch(/whitespace-nowrap/);
  });

  it('hides the screen-reader-only Month:/Year: labels', () => {
    expect(CAL).toMatch(/vhidden:\s*"sr-only"/);
  });

  it('keeps a visible dropdown chevron', () => {
    // Broken once: the trigger was given `[&>svg]:hidden` to suppress the
    // shared chevron so a smaller one could be added beside it — but that
    // selector matches EVERY direct svg child, so it hid the replacement too
    // and the caption lost its affordance entirely. The built-in icon is
    // resized in place instead; never hide it.
    const DD = fs.readFileSync(
      path.resolve(__dirname, '../ui/calendar-dropdown.tsx'), 'utf8',
    ).replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    expect(DD).not.toMatch(/\[&>svg\]:hidden/);
    expect(DD).toMatch(/\[&>svg\]:h-3/);
  });
});

describe('DateField — the year/month caption renders', () => {
  it('shows two labelled dropdowns once the calendar is open', async () => {
    render(<DateField value="2026-12-31" onChange={() => {}} />);
    fireEvent.click(screen.getAllByRole('button')[0]);
    await waitFor(() => {
      expect(screen.getByRole('combobox', { name: /month/i })).toBeInTheDocument();
    });
    expect(screen.getByRole('combobox', { name: /year/i })).toBeInTheDocument();
  });

  it('draws no native select — the browser must not render the option list', async () => {
    const { container } = render(<DateField value="2026-12-31" onChange={() => {}} />);
    fireEvent.click(screen.getAllByRole('button')[0]);
    await waitFor(() => {
      expect(screen.getByRole('combobox', { name: /month/i })).toBeInTheDocument();
    });
    expect(container.ownerDocument.querySelectorAll('select')).toHaveLength(0);
  });
});
