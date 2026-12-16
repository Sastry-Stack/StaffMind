/**
 * A failed sign-in must not throw the user back to the landing page.
 *
 * Reported twice, and invisible in a LoginModal-only test: AuthContext.login()
 * flipped the GLOBAL `isLoading`, and RootRoute swaps the whole page for a
 * "Verifying session…" spinner while that is true. So clicking Sign In
 * unmounted <Landing/> — modal, local state and error banner with it — and
 * remounted a fresh Landing with the modal closed. The rejected password never
 * got to show its message; it just looked like a redirect.
 *
 * This mounts the REAL AuthProvider so the regression is caught where it lives.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';

const localLogin = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Auth: { localLogin: (b: unknown) => localLogin(b), me: vi.fn(), logout: vi.fn() },
}));
vi.mock('@/lib/telemetry', () => ({
  telemetry: { emit: vi.fn(), flushNow: vi.fn() },
}));

import { AuthProvider, useAuth } from '@/contexts/AuthContext';

/** The shape RootRoute uses: a spinner while the session is being verified. */
const RootLike = () => {
  const { isLoading, isAuthenticated } = useAuth();
  if (isLoading) return <div>Verifying session…</div>;
  if (isAuthenticated) return <div>authenticated</div>;
  return <div>landing page</div>;
};

const Harness = () => {
  const { login } = useAuth();
  return (
    <>
      <RootLike />
      <button onClick={() => { void login('org.admin.dev@pinacca.com', 'wrong'); }}>
        Sign In
      </button>
    </>
  );
};

beforeEach(() => {
  localLogin.mockReset();
  sessionStorage.clear();
});

describe('a rejected sign-in', () => {
  it('never swaps the page for the session-verifying spinner', async () => {
    // Hold the request OPEN: the unmount happened WHILE it was in flight, so
    // asserting after it settles proves nothing (an earlier version of this
    // test passed against the bug for exactly that reason).
    let reject!: (e: Error) => void;
    localLogin.mockReturnValue(new Promise((_res, rej) => { reject = rej; }));
    render(<AuthProvider><Harness /></AuthProvider>);

    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    await waitFor(() => expect(localLogin).toHaveBeenCalled());

    // MID-FLIGHT: the page must still be the landing page.
    expect(screen.queryByText('Verifying session…')).toBeNull();
    expect(screen.getByText('landing page')).toBeInTheDocument();

    await act(async () => { reject(new Error('Invalid email or password.')); });
    expect(screen.getByText('landing page')).toBeInTheDocument();
  });

  it('still reports the reason to the caller', async () => {
    localLogin.mockRejectedValue(new Error('Invalid email or password.'));
    let result: boolean | null = null;
    const Probe = () => {
      const { login, lastAuthError } = useAuth();
      return (
        <button onClick={async () => {
          result = await login('a@pinacca.com', 'wrong');
          (window as unknown as { _reason?: string | null })._reason = lastAuthError();
        }}>go</button>
      );
    };
    render(<AuthProvider><Probe /></AuthProvider>);
    fireEvent.click(screen.getByRole('button', { name: 'go' }));

    await waitFor(() => expect(result).toBe(false));
    expect((window as unknown as { _reason?: string })._reason)
      .toBe('Invalid email or password.');
  });
});
