/**
 * useFieldGuard + FieldError — the shared refusal contract every form relies on.
 *
 * These pin the four things a guarded refusal must do (toast, mark, name,
 * focus) and the one thing it must NOT do: swallow the caller's own onChange.
 * The clear-on-edit hook rides onChangeCapture precisely so both handlers run.
 *
 * "Name" changed shape on 2026-08-25 without changing meaning: the message is
 * still on the field and still announced, but it is no longer PRINTED there.
 * The toast says what is missing, the highlight says which field — a paragraph
 * repeating the toast under the input was a third copy of the same answer. It
 * stays in the DOM, clipped, because a screen-reader user gets neither the
 * toast position nor the colour and it is all they have.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { useState } from 'react';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { useFieldGuard, INVALID_FIELD } from './useFieldGuard';
import { FieldError } from '@/components/shared/FieldError';

const errorToast = (toast as unknown as { error: ReturnType<typeof vi.fn> }).error;
const onChangeSpy = vi.fn();

function Form() {
  const guard = useFieldGuard<'email' | 'region'>();
  const [email, setEmail] = useState('');
  return (
    <form>
      <label htmlFor="email">Email</label>
      <input
        id="email"
        value={email}
        onChange={(e) => { onChangeSpy(e.target.value); setEmail(e.target.value); }}
        {...guard.mark('email')}
        className={cn('h-10 border border-input', guard.bad('email'))}
      />
      <FieldError guard={guard} field="email" />

      <label htmlFor="region">Region</label>
      <select id="region" {...guard.mark('region')}
              className={cn('h-10 border border-input', guard.bad('region'))}>
        <option value="">—</option>
        <option value="eu">EU</option>
      </select>
      <FieldError guard={guard} field="region" />

      <button type="button" onClick={() => {
        if (!email.trim()) { guard.block('email', 'Email is required.'); return; }
        guard.clear();
      }}>Save</button>
    </form>
  );
}

beforeEach(() => { errorToast.mockReset(); onChangeSpy.mockReset(); });

describe('useFieldGuard', () => {
  it('toasts, marks, names and focuses the offending field', () => {
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    const email = screen.getByLabelText('Email');
    expect(errorToast).toHaveBeenCalledWith('Email is required.');
    expect(email).toHaveAttribute('aria-invalid', 'true');
    expect(email.className).toContain('border-destructive');
    expect(email).toHaveFocus();

    // The message is the SAME sentence, and the field points at it.
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Email is required.');
    expect(email.getAttribute('aria-describedby')).toBe(alert.id);
  });

  it('does not print the message on screen — highlight and toast carry it', () => {
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = screen.getByRole('alert');
    // `sr-only` clips it. Asserted on the class rather than with
    // toBeVisible(), because jsdom applies no Tailwind — the utility IS the
    // contract here, and the whole point is that it is not overridable by a
    // caller's className (see FieldError).
    expect(alert.className.split(/\s+/)).toContain('sr-only');
    expect(alert.className).not.toContain('text-destructive');
  });

  it('still ANNOUNCES it, so the refusal is not colour-only', () => {
    // The reason it is hidden and not deleted. Without this element a screen
    // reader user gets aria-invalid and nothing that says why.
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = screen.getByRole('alert');
    expect(alert).toHaveAttribute('role', 'alert');
    expect(alert.id).toBeTruthy();
    expect(screen.getByLabelText('Email')).toHaveAttribute('aria-describedby', alert.id);
  });

  it('exposes no accessor for printing the message somewhere else', () => {
    // `messageFor` was removed with the visible text. A control that wants the
    // highlight reads aria-invalid off mark(); an accessor handing out the
    // sentence is how the paragraph comes back, one form at a time.
    const seen: string[] = [];
    function Probe() {
      const guard = useFieldGuard<'x'>();
      seen.push(...Object.keys(guard));
      return null;
    }
    render(<Probe />);
    expect(seen).not.toContain('messageFor');
  });

  it('leaves other fields alone', () => {
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(screen.getByLabelText('Region')).toHaveAttribute('aria-invalid', 'false');
    expect(screen.getAllByRole('alert')).toHaveLength(1);
  });

  it('clears on edit WITHOUT eating the caller onChange', () => {
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const email = screen.getByLabelText('Email');
    expect(email).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(email, { target: { value: 'a@b.com' } });
    // The form's own handler still ran (this is what onChangeCapture buys us).
    expect(onChangeSpy).toHaveBeenCalledWith('a@b.com');
    expect(email).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('INVALID_FIELD wins over the resting border via cn()', () => {
    // twMerge must not leave both border-input and border-destructive on.
    expect(cn('border border-input', INVALID_FIELD)).not.toContain('border-input');
  });

  it('INVALID_FIELD wins over the field\'s own FOCUS colours too', () => {
    // Reported as "pink instead of red when the cursor is in the box".
    // `focus:border-primary` and the unprefixed `border-destructive` are
    // different tailwind-merge groups, so twMerge kept BOTH and the focus
    // variant won the moment the field had the cursor -- which is immediately,
    // because block() focuses what it refuses. Purple border over a red ring
    // reads pink. 44 of the 47 guarded inputs in the app carry a competing
    // focus: class, so this was very nearly all of them.
    const merged = cn(
      'border border-input outline-none focus:border-primary focus:ring-2 focus:ring-ring',
      INVALID_FIELD,
    );
    expect(merged).not.toContain('focus:border-primary');
    expect(merged).not.toContain('focus:ring-ring');
    expect(merged).toContain('focus:border-destructive');
    expect(merged).toContain('focus:ring-destructive/40');
  });

  it('still paints red at rest, not only on focus', () => {
    // The focus twins are an addition. A blocked field the user has tabbed
    // away from must stay red.
    expect(INVALID_FIELD).toContain('border-destructive');
    expect(INVALID_FIELD).toContain('ring-destructive/40');
    expect(INVALID_FIELD).toContain('ring-2');
  });
});

describe('nobody hand-rolls the invalid colours', () => {
  // This bug existed in THREE places because the class string was copy-pasted
  // instead of imported, and a pasted copy cannot inherit a fix to the
  // constant. Two of the three were wrong: InlineEditCell (an inline editor is
  // focused for its whole life, so its ring was never red) and AdminTextField
  // (right only because the stylesheet order happened to agree -- it pasted
  // the classes into a template literal, where nothing merges).
  const SRC_DIR = join(__dirname, '..', '..');
  const OWN = join('lib', 'forms', 'useFieldGuard.ts');

  function walk(dir: string): string[] {
    return readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
      const p = join(dir, e.name);
      if (e.isDirectory()) return walk(p);
      return /\.tsx?$/.test(e.name) && !e.name.includes('.test.') ? [p] : [];
    });
  }

  it('no file outside useFieldGuard.ts spells out border-destructive + ring', () => {
    const offenders = walk(SRC_DIR)
      .filter((p) => !p.endsWith(OWN))
      .filter((p) => /border-destructive ring-2 ring-destructive/.test(
        readFileSync(p, 'utf-8'),
      ))
      .map((p) => p.slice(SRC_DIR.length + 1));
    expect(offenders).toEqual([]);
  });
});
