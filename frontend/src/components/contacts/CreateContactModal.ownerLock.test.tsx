/**
 * The contact owner field, for someone who may not change it.
 *
 * REPORTED TWICE (2026-10-28): a sales_rep opening the contact Edit drawer got
 * a red "Failed to load user directory" toast and an owner picker with nothing
 * in it. Both were *correct* behaviour expressed badly —
 * `GET /users/directory` is gated to manager-class roles, and
 * `ContactService.update` requires sales_manager+ to change `owner_user_id`,
 * so the rep could not have used the picker even if it had loaded.
 *
 * An error toast for a RULE reads as the product being broken. The drawer no
 * longer requests a directory the role may not read, and the field states the
 * rule instead.
 *
 * The second test is the one that keeps this honest: the lock must not leak
 * into the CREATE flow or into a manager's drawer, where the picker is the
 * whole point.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/components/shared/AccountQuickCreateModal', () => ({
  AccountQuickCreateModal: () => null,
}));

import { CreateContactModal } from './CreateContactModal';

/** Typed against the component, so a prop change breaks this test rather than
 *  being papered over by a cast. */
const base: ComponentProps<typeof CreateContactModal> = {
  submitting: false,
  accounts: [],
  loadingAccounts: false,
  users: [],
  loadingUsers: false,
  defaultOwnerId: '',
  onClose: () => {},
  onSubmit: () => {},
};

describe('Contact owner — when the actor may not reassign', () => {
  it('states the rule instead of rendering an unusable picker', () => {
    render(
      <CreateContactModal
        {...base}
        ownerLockedReason="Only a manager can change who owns a contact."
      />,
    );

    expect(screen.getByTestId('owner-locked')).toBeInTheDocument();
    expect(
      screen.getByText('Only a manager can change who owns a contact.'),
    ).toBeInTheDocument();
    // And no owner is submitted at all — the save carries no reassignment.
    expect(document.querySelector('input[name="owner_user_id"]')).toBeNull();
  });

  it('leaves the picker alone when there is no reason to lock it', () => {
    // The default. Create, and every manager's drawer, must be unaffected —
    // a lock that leaked here would quietly remove a capability.
    render(<CreateContactModal {...base} />);

    expect(screen.queryByTestId('owner-locked')).not.toBeInTheDocument();
    expect(document.querySelector('input[name="owner_user_id"]')).not.toBeNull();
  });
});
