/**
 * Everything the product lets you SET on a contact, it must let you CHANGE.
 *
 * Reported 2026-11-23. Two fields were write-once by accident: the account
 * page's own "Add contact" form posts `linkedin_url` and `is_primary`, and
 * neither appeared in this form — the one component behind both the Contacts
 * create modal and the edit drawer. So a LinkedIn URL typed on the account
 * page could never afterwards be corrected, and a primary flag could never be
 * moved. Not a missing feature: a field with an entrance and no exit.
 *
 * The third test is the one worth keeping. `is_primary` is a CHECKBOX, and an
 * unchecked box contributes nothing to FormData — so "unticked" and "field not
 * on the form" look identical to the handler, and clearing the flag would do
 * nothing at all. A hidden "false" posted ahead of it makes the absence
 * explicit.
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import type { ComponentProps } from 'react';

import type { Contact } from '@/lib/types';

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

const contact = (over: Partial<Contact> = {}): Contact => ({
  id: 'c-1',
  name: 'Jane Doe',
  title: 'CTO',
  company: 'Ridgeline',
  email: 'jane@ridgeline.com',
  phone: '555',
  avatar: 'JD',
  role: 'user',
  lastInteraction: '',
  opportunities: 0,
  region: 'Global',
  ...over,
});

/** The form posts through a native submit, so the payload IS the FormData. */
const captureSubmit = () => {
  const seen: { fd?: FormData } = {};
  const onSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    seen.fd = new FormData(e.currentTarget);
  };
  return { seen, onSubmit };
};

describe('contact form — create and edit offer the same fields', () => {
  it('offers LinkedIn and primary-contact when CREATING', () => {
    render(<CreateContactModal {...base} />);
    expect(screen.getByLabelText(/LinkedIn URL/i)).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /Primary contact/i })).toBeInTheDocument();
  });

  it('pre-fills both from the record when EDITING', () => {
    render(
      <CreateContactModal
        {...base}
        isEdit
        source={contact({ linkedinUrl: 'https://linkedin.com/in/jane', isPrimary: true })}
      />,
    );
    expect(screen.getByLabelText(/LinkedIn URL/i)).toHaveValue('https://linkedin.com/in/jane');
    expect(screen.getByRole('checkbox', { name: /Primary contact/i })).toBeChecked();
  });

  it('posts is_primary=false when the box is UNTICKED, not nothing at all', () => {
    const { seen, onSubmit } = captureSubmit();
    render(
      <CreateContactModal
        {...base}
        isEdit
        onSubmit={onSubmit}
        source={contact({ isPrimary: true })}
      />,
    );

    fireEvent.click(screen.getByRole('checkbox', { name: /Primary contact/i }));
    fireEvent.submit(screen.getByRole('checkbox', { name: /Primary contact/i }).closest('form')!);

    const posted = seen.fd!.getAll('is_primary');
    expect(posted.length).toBeGreaterThan(0);
    expect(posted.includes('true')).toBe(false);
  });

  it('posts is_primary=true when the box IS ticked', () => {
    const { seen, onSubmit } = captureSubmit();
    render(<CreateContactModal {...base} onSubmit={onSubmit} />);

    const box = screen.getByRole('checkbox', { name: /Primary contact/i });
    fireEvent.click(box);
    fireEvent.submit(box.closest('form')!);

    expect(seen.fd!.getAll('is_primary').includes('true')).toBe(true);
  });

  it('carries an edited LinkedIn URL into the payload', () => {
    const { seen, onSubmit } = captureSubmit();
    render(
      <CreateContactModal
        {...base}
        isEdit
        onSubmit={onSubmit}
        source={contact({ linkedinUrl: 'https://linkedin.com/in/old' })}
      />,
    );

    const input = screen.getByLabelText(/LinkedIn URL/i);
    fireEvent.change(input, { target: { value: 'https://linkedin.com/in/new' } });
    fireEvent.submit(input.closest('form')!);

    expect(seen.fd!.get('linkedin_url')).toBe('https://linkedin.com/in/new');
  });
});
