import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/components/shared/AccountQuickCreateModal', () => ({
  AccountQuickCreateModal: () => null,
}));

import { CreateContactModal } from './CreateContactModal';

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
    expect(document.querySelector('input[name="owner_user_id"]')).toBeNull();
  });

  it('leaves the picker alone when there is no reason to lock it', () => {
    render(<CreateContactModal {...base} />);

    expect(screen.queryByTestId('owner-locked')).not.toBeInTheDocument();
    expect(document.querySelector('input[name="owner_user_id"]')).not.toBeNull();
  });
});
