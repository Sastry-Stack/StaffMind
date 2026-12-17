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

    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Email is required.');
    expect(email.getAttribute('aria-describedby')).toBe(alert.id);
  });

  it('does not print the message on screen — highlight and toast carry it', () => {
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = screen.getByRole('alert');
    expect(alert.className.split(/\s+/)).toContain('sr-only');
    expect(alert.className).not.toContain('text-destructive');
  });

  it('still ANNOUNCES it, so the refusal is not colour-only', () => {
    render(<Form />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = screen.getByRole('alert');
    expect(alert).toHaveAttribute('role', 'alert');
    expect(alert.id).toBeTruthy();
    expect(screen.getByLabelText('Email')).toHaveAttribute('aria-describedby', alert.id);
  });

  it('exposes no accessor for printing the message somewhere else', () => {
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
    expect(onChangeSpy).toHaveBeenCalledWith('a@b.com');
    expect(email).toHaveAttribute('aria-invalid', 'false');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('INVALID_FIELD wins over the resting border via cn()', () => {
    expect(cn('border border-input', INVALID_FIELD)).not.toContain('border-input');
  });

  it('INVALID_FIELD wins over the field\'s own FOCUS colours too', () => {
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
    expect(INVALID_FIELD).toContain('border-destructive');
    expect(INVALID_FIELD).toContain('ring-destructive/40');
    expect(INVALID_FIELD).toContain('ring-2');
  });
});

describe('nobody hand-rolls the invalid colours', () => {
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
