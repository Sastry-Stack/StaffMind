/**
 * Session survives a refresh — and only a genuinely dead session logs you out.
 *
 * Reported: "in some instances, refreshing the page logs the user out". Two
 * causes, both in AuthProvider's boot effect.
 *
 * 1. ANY failure of Auth.me() cleared the token. `Auth.me()` throws
 *    BackendDownError for 5xx / network / timeout, so a refresh during a
 *    container cold start, a rolling deploy or a slow network destroyed a
 *    VALID session — and since it also removed the token from sessionStorage,
 *    re-login was the only way back. "Couldn't verify" was treated as
 *    "invalid", which is the whole bug.
 *
 * 2. Boot only tried when sessionStorage held an access token. That store is
 *    per-TAB; the refresh cookie lives 7 days (JWT_REFRESH_TOKEN_DAYS). New
 *    tab, duplicated tab, browser restore, crash recovery → instant logout
 *    with a valid credential sitting unused in a cookie. The silent-refresh
 *    mechanism already existed — added when in-app requests were logging reps
 *    out every 15 minutes (see client.refresh.test.ts) — boot just never used
 *    it. tests/test_phase15_closures.py still records the original intent:
 *    "AuthContext refreshUser must call /auth/refresh when sessionStorage has
 *    no token (cookie-only prod path)".
 *
 * The distinction these tests exist to hold: TRANSPORT failure keeps the
 * session, REJECTION ends it. Erase that and either the bug returns, or an
 * expired session stops logging out — one of which is a security hole.
 *
 * `isAuthenticated` is `!!token` while role gating reads `user?.role`, so the
 * profile is asserted too: a session restored without its roles silently
 * bounces every role-gated route to /today.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, act } from '@testing-library/react';

vi.mock('@/lib/telemetry', () => ({
  telemetry: { emit: vi.fn(), flushNow: vi.fn().mockResolvedValue(undefined) },
}));

const me = vi.fn();
const localLogin = vi.fn();
const logoutApi = vi.fn().mockResolvedValue(undefined);
vi.mock('@/lib/api/endpoints', () => ({
  Auth: {
    me: (...a: unknown[]) => me(...a),
    localLogin: (...a: unknown[]) => localLogin(...a),
    logout: (...a: unknown[]) => logoutApi(...a),
  },
}));

const refreshAccessToken = vi.fn();
vi.mock('@/lib/api/client', async () => {
  // Real hint helpers + real BackendDownError; only the network call is faked.
  const actual = await vi.importActual<typeof import('@/lib/api/client')>('@/lib/api/client');
  return {
    ...actual,
    refreshAccessToken: (...a: unknown[]) => refreshAccessToken(...a),
  };
});

import { AuthProvider, useAuth } from './AuthContext';
import { BackendDownError, TOKEN_KEY } from '@/lib/api/client';

const HINT_KEY = 'pinacca_has_session';

const USER = {
  id: 'u1', email: 'rep@example.com', first_name: 'Rae', last_name: 'Ortiz',
  role: 'sales_rep', org_id: 'o1', region_id: 'r1', timezone: null,
};

/** Mirrors what ProtectedRoute/RootRoute actually branch on. */
function Probe() {
  const { isAuthenticated, isLoading, user } = useAuth();
  if (isLoading) return <div>verifying</div>;
  if (!isAuthenticated) return <div>login-screen</div>;
  return <div>app:{user?.role ?? 'no-role'}</div>;
}

const mount = () => render(<AuthProvider><Probe /></AuthProvider>);

beforeEach(() => {
  vi.useRealTimers();
  sessionStorage.clear();
  localStorage.clear();
  me.mockReset();
  localLogin.mockReset();
  refreshAccessToken.mockReset();
  logoutApi.mockClear();
});

afterEach(() => { vi.useRealTimers(); });

describe('refresh with a live session', () => {
  it('stays logged in, with the role available for route gating', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'access-1');
    localStorage.setItem(HINT_KEY, '1');
    me.mockResolvedValue(USER);

    mount();
    // Never flashes the login screen on the way through.
    expect(screen.queryByText('login-screen')).toBeNull();
    await waitFor(() => expect(screen.getByText('app:sales_rep')).toBeInTheDocument());
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe('access-1');
  });

  it('holds "verifying" until the session is resolved — never a false logout', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'access-1');
    let release!: (v: unknown) => void;
    me.mockReturnValue(new Promise((r) => { release = r; }));

    mount();
    // The guard's own condition: this is what stops a redirect to /login mid-restore.
    expect(screen.getByText('verifying')).toBeInTheDocument();
    expect(screen.queryByText('login-screen')).toBeNull();
    await act(async () => { release(USER); });
    await waitFor(() => expect(screen.getByText('app:sales_rep')).toBeInTheDocument());
  });

  it('survives repeated refreshes', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'access-1');
    me.mockResolvedValue(USER);
    for (let i = 0; i < 3; i++) {
      const { unmount } = mount();          // each mount is one page load
      await waitFor(() => expect(screen.getByText('app:sales_rep')).toBeInTheDocument());
      expect(sessionStorage.getItem(TOKEN_KEY)).toBe('access-1');
      unmount();
    }
  });
});

describe('the reported bug: a transient API failure must NOT log you out', () => {
  it('keeps the session when /auth/me is unreachable', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'access-1');
    me.mockRejectedValue(new BackendDownError('api down'));

    mount();
    await waitFor(() => expect(screen.queryByText('verifying')).toBeNull());
    // Still signed in — the token was never in doubt, only reachability.
    expect(screen.queryByText('login-screen')).toBeNull();
    expect(screen.getByText(/^app:/)).toBeInTheDocument();
    // And crucially the token SURVIVES: wiping it made re-login the only way
    // back, so a two-second blip cost a full sign-in.
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe('access-1');
  });

  it('recovers the profile in the background, so role gating starts working', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'access-1');
    me.mockRejectedValueOnce(new BackendDownError('api down')).mockResolvedValue(USER);

    mount();
    await waitFor(() => expect(screen.getByText('app:no-role')).toBeInTheDocument());
    // Without the retry, `user` stays null until the next full page load and
    // every role-gated route bounces to /today.
    await waitFor(() => expect(screen.getByText('app:sales_rep')).toBeInTheDocument(),
                  { timeout: 4000 });
  });
});

describe('a genuinely invalid session still logs you out', () => {
  it('clears everything when /auth/me rejects the token', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'stale');
    localStorage.setItem(HINT_KEY, '1');
    // Not a BackendDownError: a 401 has already been through the interceptor's
    // silent refresh and lost, so the session really is over.
    me.mockRejectedValue(new Error('Unauthorized'));

    mount();
    await waitFor(() => expect(screen.getByText('login-screen')).toBeInTheDocument());
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(localStorage.getItem(HINT_KEY)).toBeNull();
  });

  it('does not attempt a cookie restore once the refresh token is refused', async () => {
    localStorage.setItem(HINT_KEY, '1');
    refreshAccessToken.mockRejectedValue(new Error('No refresh cookie present.'));

    mount();
    await waitFor(() => expect(screen.getByText('login-screen')).toBeInTheDocument());
    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
    // Hint dropped, so the next boot does not repeat a doomed round trip.
    expect(localStorage.getItem(HINT_KEY)).toBeNull();
    expect(me).not.toHaveBeenCalled();
  });
});

describe('a new tab / browser restore restores from the refresh cookie', () => {
  it('signs in from the cookie when this tab has no access token', async () => {
    // sessionStorage is per-tab and empty here; the 7-day httpOnly cookie is
    // the durable credential and boot never used to try it.
    localStorage.setItem(HINT_KEY, '1');
    refreshAccessToken.mockResolvedValue('access-fresh');
    me.mockResolvedValue(USER);

    mount();
    expect(screen.getByText('verifying')).toBeInTheDocument();   // waits, no flash
    await waitFor(() => expect(screen.getByText('app:sales_rep')).toBeInTheDocument());
    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
  });

  it('stays anonymous with no request at all when no session was ever had', async () => {
    mount();
    // No hint ⇒ a first-time visitor gets the landing page immediately: no
    // spinner flash and no doomed /auth/refresh on every anonymous page view.
    expect(screen.getByText('login-screen')).toBeInTheDocument();
    expect(refreshAccessToken).not.toHaveBeenCalled();
    expect(me).not.toHaveBeenCalled();
  });

  it('keeps the hint when the refresh call cannot reach the API', async () => {
    localStorage.setItem(HINT_KEY, '1');
    refreshAccessToken.mockRejectedValue(new BackendDownError('api down'));

    mount();
    await waitFor(() => expect(screen.queryByText('verifying')).toBeNull());
    // The cookie was never JUDGED — nothing reached the server — so the next
    // boot is still entitled to try. Dropping it here would turn an outage
    // into a forced re-login.
    expect(localStorage.getItem(HINT_KEY)).toBe('1');
  });
});

describe('explicit logout stays logged out', () => {
  it('clears the hint so boot cannot sign the user back in', async () => {
    sessionStorage.setItem(TOKEN_KEY, 'access-1');
    localStorage.setItem(HINT_KEY, '1');
    me.mockResolvedValue(USER);

    function WithLogout() {
      const { logout, isAuthenticated, isLoading } = useAuth();
      if (isLoading) return <div>verifying</div>;
      return (
        <div>
          <span>{isAuthenticated ? 'in' : 'out'}</span>
          <button onClick={() => void logout()}>sign out</button>
        </div>
      );
    }
    render(<AuthProvider><WithLogout /></AuthProvider>);
    await waitFor(() => expect(screen.getByText('in')).toBeInTheDocument());

    await act(async () => { screen.getByText('sign out').click(); });

    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    // The hint is the half that matters: leave it and the next boot calls
    // /auth/refresh and signs them straight back in — the opposite of logout.
    expect(localStorage.getItem(HINT_KEY)).toBeNull();
    expect(logoutApi).toHaveBeenCalled();   // server revokes + clears the cookie
  });
});

describe('login arms the restore path', () => {
  it('records the session so a later tab can restore it', async () => {
    localLogin.mockResolvedValue({ access_token: 'access-new' });
    me.mockResolvedValue(USER);

    function WithLogin() {
      const { login, isAuthenticated, isLoading } = useAuth();
      if (isLoading) return <div>verifying</div>;
      return (
        <div>
          <span>{isAuthenticated ? 'in' : 'out'}</span>
          <button onClick={() => void login('a@b.c', 'pw')}>sign in</button>
        </div>
      );
    }
    render(<AuthProvider><WithLogin /></AuthProvider>);
    await act(async () => { screen.getByText('sign in').click(); });

    await waitFor(() => expect(screen.getByText('in')).toBeInTheDocument());
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe('access-new');
    expect(localStorage.getItem(HINT_KEY)).toBe('1');
  });
});

describe('the hint is a hint, not a credential', () => {
  it('grants nothing on its own — the server still decides', async () => {
    // Forging it in devtools must buy exactly one 401. Authority is the
    // httpOnly cookie, which JS cannot read or write.
    localStorage.setItem(HINT_KEY, '1');
    refreshAccessToken.mockRejectedValue(new Error('No refresh cookie present.'));

    mount();
    await waitFor(() => expect(screen.getByText('login-screen')).toBeInTheDocument());
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('never holds a token', async () => {
    localLogin.mockResolvedValue({ access_token: 'super-secret-token' });
    me.mockResolvedValue(USER);
    function L() {
      const { login } = useAuth();
      return <button onClick={() => void login('a@b.c', 'pw')}>go</button>;
    }
    render(<AuthProvider><L /></AuthProvider>);
    await act(async () => { screen.getByText('go').click(); });
    await waitFor(() => expect(localStorage.getItem(HINT_KEY)).toBe('1'));
    expect(JSON.stringify(localStorage)).not.toContain('super-secret-token');
  });
});
