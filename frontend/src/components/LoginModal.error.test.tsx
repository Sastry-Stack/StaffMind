import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const login = vi.fn();
const lastAuthError = vi.fn();
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ login, error: null, lastAuthError }),
}));
const { ssoStart } = vi.hoisted(() => ({ ssoStart: vi.fn() }));
vi.mock('@/lib/api/endpoints', () => ({
  Auth: { register: vi.fn(), forgotPassword: vi.fn(), ssoStart },
}));

import LoginModal from './LoginModal';

vi.setConfig({ testTimeout: 20000 });

const onSuccess = vi.fn();

const openEmailSignIn = () =>
  fireEvent.click(screen.getByRole('button', { name: /sign in with email/i }));

const signIn = async (email: string, password: string) => {
  render(<LoginModal open onClose={() => {}} onSuccess={onSuccess} />);
  openEmailSignIn();
  fireEvent.change(screen.getByLabelText(/^email$/i), { target: { value: email } });
  fireEvent.change(screen.getByPlaceholderText(/enter password/i), { target: { value: password } });
  fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }));
};

beforeEach(() => {
  login.mockReset();
  lastAuthError.mockReset();
  onSuccess.mockReset();
  ssoStart.mockReset();
  localStorage.clear();
  delete window.__RUNTIME_ENV__;
});

describe('LoginModal — a refused sign-in', () => {
  it("shows the server's reason, not a guess about the API being down", async () => {
    login.mockResolvedValue(false);
    lastAuthError.mockReturnValue('Invalid email or password.');

    await signIn('org.admin.dev@pinacca.com', 'wrong-password');

    await waitFor(() =>
      expect(screen.getByText('Invalid email or password.')).toBeInTheDocument(),
    );
    expect(screen.queryByText(/check that the API is running/i)).toBeNull();
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it('marks the password field, not just a floating banner', async () => {
    login.mockResolvedValue(false);
    lastAuthError.mockReturnValue('Invalid email or password.');

    await signIn('org.admin.dev@pinacca.com', 'wrong-password');

    const pw = screen.getByPlaceholderText(/enter password/i);
    await waitFor(() => expect(pw).toHaveAttribute('aria-invalid', 'true'));
    fireEvent.change(pw, { target: { value: 'another-try' } });
    expect(pw).toHaveAttribute('aria-invalid', 'false');
  });

  it('still falls back when the failure carried no reason at all', async () => {
    login.mockResolvedValue(false);
    lastAuthError.mockReturnValue(null);

    await signIn('org.admin.dev@pinacca.com', 'wrong-password');

    await waitFor(() =>
      expect(screen.getByText(/check that the API is running/i)).toBeInTheDocument(),
    );
    expect(onSuccess).not.toHaveBeenCalled();
  });
});

describe('LoginModal - SSO leads, local login is secondary', () => {
  const draw = () =>
    render(<LoginModal open onClose={() => {}} onSuccess={onSuccess} />);

  it('opens on Microsoft alone, with no password field in sight', () => {
    draw();
    expect(screen.getByRole('button', { name: /sign in with microsoft/i })).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();
    expect(screen.queryByRole('button', { name: /^sign in$/i })).toBeNull();
  });

  it('reveals the email form when asked, and it still signs in', async () => {
    login.mockResolvedValue(true);
    draw();
    openEmailSignIn();

    fireEvent.change(screen.getByLabelText(/^email$/i), {
      target: { value: 'rep.dev@pinacca.com' },
    });
    fireEvent.change(screen.getByPlaceholderText(/enter password/i), { target: { value: 'pw' } });
    fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }));

    await waitFor(() => expect(login).toHaveBeenCalledWith('rep.dev@pinacca.com', 'pw'));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
  });

  it('keeps "Create an account" reachable, inside that same section', () => {
    draw();
    expect(screen.queryByRole('button', { name: /create an account/i })).toBeNull();
    openEmailSignIn();
    expect(screen.getByRole('button', { name: /create an account/i })).toBeInTheDocument();
  });

  it('SHOWS AN SSO FAILURE even while the email section is collapsed', async () => {
    window.__RUNTIME_ENV__ = { SHOW_DEMO_CREDENTIALS: 'true' };
    ssoStart.mockRejectedValue(new Error('Could not start Microsoft sign-in.'));
    draw();

    fireEvent.click(screen.getByRole('button', { name: /sign in with microsoft/i }));

    await waitFor(() =>
      expect(screen.getByText('Could not start Microsoft sign-in.')).toBeInTheDocument(),
    );
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();
  });

  it('ASKS FOR THE EMAIL before redirecting to Microsoft, and does not call the API', async () => {
    draw();

    fireEvent.click(screen.getByRole('button', { name: /sign in with microsoft/i }));

    await waitFor(() =>
      expect(screen.getByLabelText(/work email/i)).toBeInTheDocument(),
    );
    expect(ssoStart).not.toHaveBeenCalled();

    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();

    fireEvent.change(screen.getByLabelText(/work email/i), {
      target: { value: 'someone@pinacca.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: /continue/i }));
    await waitFor(() => expect(ssoStart).toHaveBeenCalledWith('someone@pinacca.com'));
  });

  it('stays closed even in a demo build', () => {
    window.__RUNTIME_ENV__ = { SHOW_DEMO_CREDENTIALS: 'true' };
    draw();
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();
  });

  it('stays closed for a returning remember-me user, but keeps their email', () => {
    localStorage.setItem('staffmind_remember_email', 'rep.dev@pinacca.com');
    draw();
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();

    openEmailSignIn();
    expect(screen.getByDisplayValue('rep.dev@pinacca.com')).toBeInTheDocument();
  });

  it('frames the trigger as a control, not a caption', () => {
    draw();
    const trigger = screen.getByRole('button', { name: /sign in with email/i });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
  });
});
