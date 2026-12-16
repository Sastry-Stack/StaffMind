import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { Auth, type UserMe, type AppUser } from '@/lib/api/endpoints';
import { queryClient } from '@/lib/queryClient';
import {
  BackendDownError,
  TOKEN_KEY,
  clearSessionHint,
  hasSessionHint,
  markSessionActive,
  refreshAccessToken,
  setUnauthenticatedHandler,
} from '@/lib/api/client';
import { setUserTimeZone } from '@/lib/format';
import { telemetry } from '@/lib/telemetry';

// Decorate the raw backend UserMe with derived display fields the prototype expects.
const toAppUser = (me: UserMe): AppUser => ({
  ...me,
  name: [me.first_name, me.last_name].filter(Boolean).join(' ') || me.email,
  roles: [me.role],
});

// Apply the signed-in user's timezone preference to the display layer. null
// (no preference) reverts to the device zone (User Timezone Capability).
const applyUser = (
  setUser: (u: AppUser | null) => void,
  me: UserMe | null,
): void => {
  setUser(me ? toAppUser(me) : null);
  setUserTimeZone(me?.timezone ?? null);
};

//: Background re-attempts when /auth/me is unreachable, and the gaps between
//: them. Short enough to cover a container cold start or a rolling deploy;
//: bounded so a sustained outage does not become a request loop.
const ME_RETRY_DELAYS_MS = [1_000, 3_000, 8_000];

/**
 * Load the signed-in user's profile, tolerating a briefly unreachable API.
 *
 * The token is not in question here — only our ability to reach /auth/me — so a
 * transport failure must never end the session. It does, however, leave `roles`
 * unknown, and ProtectedRoute gates on `user?.role`; hence the retries.
 *
 * Returns once the FIRST attempt settles so no caller waits on the retries.
 * Anything that is not a transport failure (a real 401, already through the
 * interceptor's silent refresh) is handed back for the caller to act on.
 */
const hydrateUser = async (
  setUser: (u: AppUser | null) => void,
  isCancelled: () => boolean,
): Promise<{ ok: boolean; transient: boolean }> => {
  try {
    const me = await Auth.me();
    if (!isCancelled()) applyUser(setUser, me);
    return { ok: true, transient: false };
  } catch (err) {
    if (!(err instanceof BackendDownError)) return { ok: false, transient: false };
    // Unreachable, not unauthorised. Keep trying quietly in the background so
    // role-gated pages start working again without the user reloading.
    void (async () => {
      for (const delay of ME_RETRY_DELAYS_MS) {
        await new Promise((r) => setTimeout(r, delay));
        if (isCancelled()) return;
        try {
          const me = await Auth.me();
          if (!isCancelled()) applyUser(setUser, me);
          return;
        } catch {
          /* still unreachable — fall through to the next delay */
        }
      }
    })();
    return { ok: false, transient: true };
  }
};

interface AuthContextType {
  isAuthenticated: boolean;
  isLoading: boolean;
  user: AppUser | null;
  login: (email: string, password: string) => Promise<boolean>;
  /** Organization SSO (Entra ID): the access token was already issued by
   *  /auth/sso/callback (delivered via the /sso/complete redirect's URL
   *  fragment) — this just hydrates the session from it, same as login()
   *  does after a password check. Returns false if the token turns out to
   *  be invalid (e.g. Auth.me() rejects it). */
  completeSso: (token: string) => Promise<boolean>;
  /** The reason the last login failed, readable synchronously right after
   *  awaiting login() — `error` below is state and lags by a render. */
  lastAuthError: () => string | null;
  logout: () => Promise<void>;
  /** Apply a saved timezone preference: update the display layer AND the cached
   *  user so the picker's baseline resets and views re-render (Timezone dialog). */
  updateTimeZonePref: (tz: string | null) => void;
  error: string | null;
}

const AuthContext = createContext<AuthContextType | null>(null);

export const useAuth = () => {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
};

export const AuthProvider = ({ children }: { children: ReactNode }) => {
  const [token, setToken] = useState<string | null>(() => sessionStorage.getItem(TOKEN_KEY));
  const [user, setUser] = useState<AppUser | null>(null);
  // True while the session is still being resolved, so ProtectedRoute and
  // RootRoute hold their spinner instead of concluding "logged out". It must
  // cover the cookie-only path too (no access token, but a hint that one can
  // be obtained) — otherwise the guard redirects to the login page during the
  // very restore that would have kept the user in.
  const [isLoading, setIsLoading] = useState<boolean>(() => !!token || hasSessionHint());
  const [error, setError] = useState<string | null>(null);

  //: The last auth failure, readable synchronously (state is not).
  const lastErrorRef = useRef<string | null>(null);

  // Make the 401-interceptor able to drive logout state.
  useEffect(() => {
    setUnauthenticatedHandler(() => {
      // The client already cleared the token and the hint before calling this;
      // this only mirrors it into React state.
      setToken(null);
      applyUser(setUser, null);
    });
  }, []);

  // Boot: restore the session. Runs once, and every protected route holds a
  // "Verifying session…" spinner until it settles (`isLoading`), so no guard
  // can decide "not authenticated" while this is still working.
  //
  // Two paths, because there are two credentials:
  //   * an access token in sessionStorage — per-TAB, 15 minutes;
  //   * the httpOnly `pinacca_refresh` cookie — 7 days, survives tab close.
  // Only the first was ever used, which is why a new tab or a browser restore
  // logged people out while a valid cookie sat there unused.
  useEffect(() => {
    let cancelled = false;

    (async () => {
      const stored = sessionStorage.getItem(TOKEN_KEY);

      // PATH A — this tab has an access token. Confirm it and load the profile.
      if (stored) {
        const { ok, transient } = await hydrateUser(setUser, () => cancelled);
        if (!cancelled) {
          if (ok || transient) {
            // `transient` = the API was unreachable (cold start, rolling
            // deploy, timeout), NOT a rejected token. The session may be
            // perfectly valid, so KEEP it — destroying it here was the
            // reported bug, and because it also wiped sessionStorage the only
            // way back was a re-login. hydrateUser is already retrying the
            // profile in the background.
            setToken(stored);
            if (ok) markSessionActive();
          } else {
            // A genuine rejection: a 401 has already been through the
            // interceptor's silent refresh and lost, so the session really is
            // over. The client cleared storage, the hint and redirected;
            // mirror that into React state.
            sessionStorage.removeItem(TOKEN_KEY);
            clearSessionHint();
            setToken(null);
            applyUser(setUser, null);
          }
          setIsLoading(false);
        }
        return;
      }

      // PATH B — no access token in THIS tab, but this browser has had a
      // session, so the refresh cookie may still be alive. Spend one
      // /auth/refresh to find out. This is the path the original design
      // called for and is why the mechanism exists; nothing new is added.
      if (!hasSessionHint()) {
        setIsLoading(false);   // genuinely anonymous — no request, no spinner
        return;
      }
      try {
        const fresh = await refreshAccessToken();
        if (!cancelled) setToken(fresh);
        await hydrateUser(setUser, () => cancelled);
      } catch (err) {
        if (cancelled) return;
        if (!(err instanceof BackendDownError)) {
          // The cookie is expired, revoked, or was never sent. Stop guessing —
          // otherwise every future boot repeats this doomed round trip.
          clearSessionHint();
          sessionStorage.removeItem(TOKEN_KEY);
          setToken(null);
          applyUser(setUser, null);
        }
        // A transport failure leaves the hint alone: the cookie was never
        // judged, so the next boot is entitled to try again.
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (email: string, password: string): Promise<boolean> => {
    setError(null);
    lastErrorRef.current = null;
    // Deliberately does NOT touch `isLoading`. That flag means "we are
    // verifying an EXISTING session on boot", and RootRoute swaps the whole
    // page for a "Verifying session…" spinner while it is true. Flipping it
    // here unmounted <Landing/> mid-request — taking the login modal, its
    // state and the error banner with it — and remounted a fresh Landing with
    // the modal closed. A rejected password looked exactly like "the app threw
    // me back to the landing page", which is what was reported twice. The form
    // owns its own submit-in-flight state for the button.
    try {
      const resp = await Auth.localLogin({ email, password });
      sessionStorage.setItem(TOKEN_KEY, resp.access_token);
      setToken(resp.access_token);
      // The server has just set the 7-day refresh cookie; record that a
      // session exists so a later tab/restore knows to try it.
      markSessionActive();
      // V&R §3.2 SC #10 — adoption telemetry on successful login.
      telemetry.emit('auth.login');
      // Fetch the profile. Non-fatal for `isAuthenticated`, but NOT for
      // `roles` — ProtectedRoute gates on user?.role, so a user whose me()
      // call lost a race with a restarting API used to land on /today from
      // every role-gated page until the next reload. hydrateUser retries in
      // the background instead.
      await hydrateUser(setUser, () => false);
      return true;
    } catch (err: unknown) {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Login failed')
          : 'Login failed';
      setError(msg);
      // Also hand the reason straight back. A caller that reads `error` from
      // context right after awaiting this sees the PREVIOUS render's value
      // (state updates are async), which is why a rejected password used to
      // surface as "check that the API is running" — the API was fine; the
      // password was wrong, and the form was reading a stale null.
      lastErrorRef.current = msg;
      return false;
    }
  }, []);

  const completeSso = useCallback(async (ssoToken: string): Promise<boolean> => {
    setError(null);
    lastErrorRef.current = null;
    try {
      sessionStorage.setItem(TOKEN_KEY, ssoToken);
      setToken(ssoToken);
      markSessionActive();
      telemetry.emit('auth.login');
      // SSO differs from password login: the token arrived in a URL fragment
      // and has not been proven yet, so a REJECTION here must still fail the
      // sign-in. Only a transport failure is tolerated.
      const { ok, transient } = await hydrateUser(setUser, () => false);
      if (!ok && !transient) throw new Error('Sign-in failed');
      return true;
    } catch (err: unknown) {
      sessionStorage.removeItem(TOKEN_KEY);
      clearSessionHint();
      setToken(null);
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Sign-in failed')
          : 'Sign-in failed';
      setError(msg);
      lastErrorRef.current = msg;
      return false;
    }
  }, []);

  const updateTimeZonePref = useCallback((tz: string | null) => {
    setUserTimeZone(tz); // display layer (notifies subscribers → views re-render)
    setUser((u) => (u ? { ...u, timezone: tz } : u)); // reset the picker's baseline
  }, []);

  const logout = useCallback(async () => {
    try {
      // V&R §3.2 SC #10 — emit + flush BEFORE token clears so the
      // ingest request still carries authentication.
      telemetry.emit('auth.logout');
      await telemetry.flushNow();
      await Auth.logout();
    } catch {
      // ignore — we're clearing client state regardless.
    } finally {
      sessionStorage.removeItem(TOKEN_KEY);
      // Without this, boot would find the hint, call /auth/refresh and sign the
      // user straight back in — the exact opposite of logging out. Auth.logout()
      // above also revokes the refresh token server-side and clears the cookie,
      // so both halves are gone; this is the client half.
      clearSessionHint();
      setToken(null);
      applyUser(setUser, null);
      // Drop every cached query. The QueryClient is a module-scope singleton
      // (App.tsx) and several keys carry no tenant — `['regions']` is read
      // verbatim by Forecasting, Revenue Attainment and the target grids — so
      // without this, signing in as a different org inside the same tab can be
      // served the previous org's rows for as long as they stay fresh.
      //
      // The redirect below usually reloads the page and would clear it anyway,
      // but only when the user is not already at '/'. Relying on that means
      // the cache survives exactly one path, which is not a property worth
      // depending on.
      queryClient.clear();
      if (typeof window !== 'undefined' && window.location.pathname !== '/') {
        window.location.href = '/';
      }
    }
  }, []);

  const value: AuthContextType = {
    isAuthenticated: !!token,
    isLoading,
    user,
    login,
    completeSso,
    lastAuthError: () => lastErrorRef.current,
    logout,
    updateTimeZonePref,
    error,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};
