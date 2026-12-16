import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const join = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return { ...real, Research: { ...real.Research, join: (...a: unknown[]) => join(...a) } };
});
const toastFn = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }));
vi.mock('sonner', () => ({ toast: toastFn }));
// The shared quick-create forms, reduced to "the record was created".
vi.mock('@/components/shared/AccountQuickCreateModal', () => ({
  AccountQuickCreateModal: ({ open, initialName, onCreated }: {
    open: boolean; initialName?: string; onCreated: (a: { id: string; name: string }) => void;
  }) => (open ? (
    <button type="button" onClick={() => onCreated({ id: 'acc-9', name: initialName ?? '' })}>
      Save account {initialName}
    </button>
  ) : null),
}));
vi.mock('@/components/shared/ContactQuickCreateModal', () => ({
  ContactQuickCreateModal: ({ open, initial, onCreated }: {
    open: boolean; initial?: { firstName?: string; lastName?: string };
    onCreated: (c: { id: string }) => void;
  }) => (open ? (
    <button type="button" onClick={() => onCreated({ id: 'con-3' })}>
      Save contact {initial?.firstName} {initial?.lastName}
    </button>
  ) : null),
}));
vi.mock('@/components/pickers', () => ({
  AccountPicker: ({ onChange }: { onChange: (id: string, opt: { id: string; label: string }) => void }) => (
    <button type="button" onClick={() => onChange('acc-1', { id: 'acc-1', label: 'Orinoco Foods' })}>
      Pick Orinoco
    </button>
  ),
}));

import { AddFollowedRecord } from './AddFollowedRecord';

describe('AddFollowedRecord', () => {
  beforeEach(() => { join.mockReset(); toastFn.mockReset(); });

  it('joins the followed company to the account the shared form created', async () => {
    join.mockResolvedValue({ joined: true, reason: null, subject: {} });
    const onAdded = vi.fn();
    render(<AddFollowedRecord subjectId="s-1" name="Brightwater Mutual" kind="company" onAdded={onAdded} />);
    fireEvent.click(screen.getByRole('button', { name: 'Add as an account' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save account Brightwater Mutual' }));
    await waitFor(() => expect(join).toHaveBeenCalledWith('s-1', { kind: 'accounts', record_id: 'acc-9' }));
    await waitFor(() => expect(onAdded).toHaveBeenCalledTimes(1));
    expect(toastFn).not.toHaveBeenCalled();
  });

  it('asks for the account, then joins the followed person to the new contact', async () => {
    join.mockResolvedValue({ joined: false, reason: 'That record already has research of its own.', subject: {} });
    render(<AddFollowedRecord subjectId="s-2" name="Nadia Olsen" kind="person" />);
    fireEvent.click(screen.getByRole('button', { name: 'Add as a contact' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pick Orinoco' }));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Save contact Nadia Olsen' }));
    await waitFor(() => expect(join).toHaveBeenCalledWith('s-2', { kind: 'contacts', record_id: 'con-3' }));
    // Not joining is said once, plainly — not as an error.
    await waitFor(() => expect(toastFn).toHaveBeenCalledWith('That record already has research of its own.'));
    expect(toastFn.error).not.toHaveBeenCalled();
  });
});
