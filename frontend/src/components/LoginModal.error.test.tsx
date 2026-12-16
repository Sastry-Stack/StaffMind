/**
 * A rejected password must say SO.
 *
 * The form read `error` from auth context immediately after awaiting login().
 * React state lags by a render, so on the first bad attempt that value was
 * still null and the fallback fired: "Login failed. Check that the API is
 * running." The API was running perfectly — the password was wrong — and the
 * message sent you to debug the wrong thing.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

const login = vi.fn();
const lastAuthError = vi.fn();
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ login, error: null, lastAuthError }),
}));
// vi.hoisted: `vi.mock` factories are lifted above the file's consts, and this
// one is read AT factory time (inside the object literal) rather than lazily
// through a closure the way `login` above is.
const { ssoStart } = vi.hoisted(() => ({ ssoStart: vi.fn() }));
vi.mock('@/lib/api/endpoints', () => ({
  Auth: { register: vi.fn(), forgotPassword: vi.fn(), ssoStart },
}));

import LoginModal from './LoginModal';

// The modal pulls in Radix Dialog, framer-motion and the collapsible section,
// and each test drives several real state transitions. That fits comfortably in
// vitest's 5s default alone, and not always when the whole suite runs in
// parallel — which showed as this file failing only in full runs.
vi.setConfig({ testTimeout: 20000 });

const onSuccess = vi.fn();

/** Expand the local email/password section.
 *
 *  Since 2026-09-17 the modal opens on "Sign in with Microsoft" alone and the
 *  password form is collapsed behind this trigger, so every test that types a
 *  password has to open it first. */
const openEmailSignIn = () =>
  fireEvent.click(screen.getByRole('button', { name: /sign in with email/i }));

const signIn = async (email: string, password: string) => {
  render(<LoginModal open onClose={() => {}} onSuccess={onSuccess} />);
  openEmailSignIn();
  // By LABEL, not placeholder. This used to match `@pinacca.com` — the
  // vendor's own domain, in the test of a product that is not
  // vendor-specific — so de-branding the placeholder to `you@company.com`
  // broke four tests that care nothing about placeholder copy. The label
  // is the field's NAME and is what a user (and a screen reader) goes by.
  // `^email$` anchors it away from the SSO form's "Work email" above.
  fireEvent.change(screen.getByLabelText(/^email$/i), { target: { value: email } });
  fireEvent.change(screen.getByPlaceholderText(/enter password/i), { target: { value: password } });
  fireEvent.click(screen.getByRole('button', { name: /^sign in$/i }));
};

beforeEach(() => {
  login.mockReset();
  lastAuthError.mockReset();
  onSuccess.mockReset();
  ssoStart.mockReset();
  // A stored remember-me email re-opens the section on mount, which would hide
  // whether it starts collapsed.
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
    // ...and it must NOT let the caller navigate away on a failure.
    expect(onSuccess).not.toHaveBeenCalled();
  });

  it('marks the password field, not just a floating banner', async () => {
    login.mockResolvedValue(false);
    lastAuthError.mockReturnValue('Invalid email or password.');

    await signIn('org.admin.dev@pinacca.com', 'wrong-password');

    const pw = screen.getByPlaceholderText(/enter password/i);
    await waitFor(() => expect(pw).toHaveAttribute('aria-invalid', 'true'));
    // ...and it clears the moment the user starts fixing it.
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


/**
 * SSO is the way in; local login still exists, one click away.
 *
 * UAT 2026-09-17: testers could not tell which of the two sign-in controls was
 * for them, because the local form came first AND wore the primary gradient
 * while "Sign in with Microsoft" sat below the divider as a plain outline. The
 * org asked for the local path to be HIDDEN, not removed.
 */
describe('LoginModal - SSO leads, local login is secondary', () => {
  const draw = () =>
    render(<LoginModal open onClose={() => {}} onSuccess={onSuccess} />);

  it('opens on Microsoft alone, with no password field in sight', () => {
    draw();
    expect(screen.getByRole('button', { name: /sign in with microsoft/i })).toBeInTheDocument();
    // The whole point: nothing to type, so nothing to choose between.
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
    // Registration creates a LOCAL account, so it moved in with the local path
    // rather than staying on a modal that now offers only SSO.
    expect(screen.queryByRole('button', { name: /create an account/i })).toBeNull();
    openEmailSignIn();
    expect(screen.getByRole('button', { name: /create an account/i })).toBeInTheDocument();
  });

  it('SHOWS AN SSO FAILURE even while the email section is collapsed', async () => {
    // The trap in this redesign. `startSso` writes into the SAME `error` state
    // the password form uses, and the banner used to render inside the form. As
    // soon as the form collapsed, every SSO failure — an unreachable API, a 503
    // from Entra — would have rendered inside a hidden region, and the user
    // would click the only button on the modal and watch nothing happen.
    // A demo build ONLY so the email field starts populated. Since per-org
    // Entra registrations (Phase 8) the Microsoft button needs an email — the
    // domain picks the organization — and with an empty field it now expands
    // the section to ask instead of calling `ssoStart` at all. A prefilled
    // email is the remaining way to reach `ssoStart` with the section still
    // CLOSED, which is the state this test is actually about.
    window.__RUNTIME_ENV__ = { SHOW_DEMO_CREDENTIALS: 'true' };
    ssoStart.mockRejectedValue(new Error('Could not start Microsoft sign-in.'));
    draw();

    fireEvent.click(screen.getByRole('button', { name: /sign in with microsoft/i }));

    await waitFor(() =>
      expect(screen.getByText('Could not start Microsoft sign-in.')).toBeInTheDocument(),
    );
    // Still collapsed — the message is not merely reachable, it is VISIBLE
    // without the user having to open anything.
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();
  });

  it('ASKS FOR THE EMAIL before redirecting to Microsoft, and does not call the API', async () => {
    // Phase 8: Entra app registrations are per organization, so the authority
    // and client id differ per tenant and the email's DOMAIN is what selects
    // which one. With no email there is no organization, and therefore no
    // authorize URL that could be built.
    //
    // The assertion that matters is `not.toHaveBeenCalled()`. Without it this
    // passes against a build that fires the request anyway and merely shows a
    // message — which would reach the server as a 422 and tell the user
    // nothing useful, because "field required" is not an instruction.
    draw();

    fireEvent.click(screen.getByRole('button', { name: /sign in with microsoft/i }));

    await waitFor(() =>
      expect(screen.getByLabelText(/work email/i)).toBeInTheDocument(),
    );
    expect(ssoStart).not.toHaveBeenCalled();

    // THE PASSWORD FORM MUST STAY CLOSED. An earlier cut asked for the email
    // by expanding it, which answered "sign in with Microsoft" by presenting
    // a password field — two different ways in, conflated at the one moment
    // the user has just chosen between them.
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();

    // Second click, now with an address: THIS is the one that redirects.
    fireEvent.change(screen.getByLabelText(/work email/i), {
      target: { value: 'someone@pinacca.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: /continue/i }));
    await waitFor(() => expect(ssoStart).toHaveBeenCalledWith('someone@pinacca.com'));
  });

  it('stays closed even in a demo build', () => {
    // An earlier cut auto-expanded here so the prefilled demo credentials were
    // visible. It was the wrong trade: a modal that is sometimes already open
    // is the same ambiguity this UAT was raised about, just less often. The
    // prefill still happens - it is simply behind the same one click, and the
    // one-click demo panel sits OUTSIDE this section, so nothing is buried.
    window.__RUNTIME_ENV__ = { SHOW_DEMO_CREDENTIALS: 'true' };
    draw();
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();
  });

  it('stays closed for a returning remember-me user, but keeps their email', () => {
    localStorage.setItem('staffmind_remember_email', 'rep.dev@pinacca.com');
    draw();
    expect(screen.queryByPlaceholderText(/enter password/i)).toBeNull();

    // Remember-me still did its job — the email is waiting behind the click.
    openEmailSignIn();
    expect(screen.getByDisplayValue('rep.dev@pinacca.com')).toBeInTheDocument();
  });

  it('frames the trigger as a control, not a caption', () => {
    // It was centred muted text with a small chevron, and read as a label
    // rather than something you could click. The accessible shape is what is
    // pinned here: a button that reports whether it is expanded.
    draw();
    const trigger = screen.getByRole('button', { name: /sign in with email/i });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
  });
});
