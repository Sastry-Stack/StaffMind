/**
 * The wall renders, and says the one thing the person can act on.
 *
 * The predicate that DECIDES to show this is tested in
 * `lib/roleGates.roleAssignment.test.ts`. This covers the other half: that
 * what gets shown is actually useful. A wall that renders blank, or that
 * says "access denied" and stops, leaves somebody stuck with no idea what to
 * do — which is the failure mode the whole in-app-wall design was chosen to
 * avoid over a login error.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

const logout = vi.fn();
let user: { email?: string } | null = { email: 'new.person@example.com' };
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user, logout }),
}));

import { RolePendingWall } from './RolePendingWall';

beforeEach(() => {
  logout.mockReset();
  user = { email: 'new.person@example.com' };
});

describe('RolePendingWall', () => {
  it('tells the person to ask an administrator for a role', () => {
    render(<RolePendingWall />);
    // The actionable sentence — not merely "access denied".
    expect(screen.getByText(/ask your administrator/i)).toBeInTheDocument();
    expect(screen.getByRole('heading')).toHaveTextContent(/needs a role/i);
  });

  it('names the account they are signed in as', () => {
    // So they can tell an admin WHICH account to look for — and so they can
    // spot that they signed in with the wrong one, which is the most likely
    // innocent reason to be here.
    render(<RolePendingWall />);
    expect(screen.getByText('new.person@example.com')).toBeInTheDocument();
  });

  it('still renders when the email is missing', () => {
    user = {};
    render(<RolePendingWall />);
    expect(screen.getByText(/ask your administrator/i)).toBeInTheDocument();
  });

  it('offers a way out', () => {
    // Without this the person is stuck in a session they can neither use nor
    // end — there is no navigation on this screen to reach a sign-out.
    render(<RolePendingWall />);
    fireEvent.click(screen.getByRole('button', { name: /sign out/i }));
    expect(logout).toHaveBeenCalledTimes(1);
  });

  it('offers a way to re-check after an admin acts', () => {
    // Approval takes effect without a new token, so a reload is genuinely
    // enough — this button is not decorative.
    render(<RolePendingWall />);
    expect(screen.getByRole('button', { name: /check again/i })).toBeInTheDocument();
  });
});
