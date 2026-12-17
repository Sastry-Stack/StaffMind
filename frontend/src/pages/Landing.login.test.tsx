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
    let reject!: (e: Error) => void;
    localLogin.mockReturnValue(new Promise((_res, rej) => { reject = rej; }));
    render(<AuthProvider><Harness /></AuthProvider>);

    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    await waitFor(() => expect(localLogin).toHaveBeenCalled());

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
