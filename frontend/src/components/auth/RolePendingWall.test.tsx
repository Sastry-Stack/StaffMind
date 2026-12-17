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
    expect(screen.getByText(/ask your administrator/i)).toBeInTheDocument();
    expect(screen.getByRole('heading')).toHaveTextContent(/needs a role/i);
  });

  it('names the account they are signed in as', () => {
    render(<RolePendingWall />);
    expect(screen.getByText('new.person@example.com')).toBeInTheDocument();
  });

  it('still renders when the email is missing', () => {
    user = {};
    render(<RolePendingWall />);
    expect(screen.getByText(/ask your administrator/i)).toBeInTheDocument();
  });

  it('offers a way out', () => {
    render(<RolePendingWall />);
    fireEvent.click(screen.getByRole('button', { name: /sign out/i }));
    expect(logout).toHaveBeenCalledTimes(1);
  });

  it('offers a way to re-check after an admin acts', () => {
    render(<RolePendingWall />);
    expect(screen.getByRole('button', { name: /check again/i })).toBeInTheDocument();
  });
});
