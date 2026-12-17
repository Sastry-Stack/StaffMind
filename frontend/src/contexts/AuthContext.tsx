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

const toAppUser = (me: UserMe): AppUser => ({
  ...me,
  name: [me.first_name, me.last_name].filter(Boolean).join(' ') || me.email,
  roles: [me.role],
});

const applyUser = (
  setUser: (u: AppUser | null) => void,
  me: UserMe | null,
): void => {
  setUser(me ? toAppUser(me) : null);
  setUserTimeZone(me?.timezone ?? null);
};

const ME_RETRY_DELAYS_MS = [1_000, 3_000, 8_000];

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
    void (async () => {
      for (const delay of ME_RETRY_DELAYS_MS) {
        await new Promise((r) => setTimeout(r, delay));
        if (isCancelled()) return;
        try {
          const me = await Auth.me();
          if (!isCancelled()) applyUser(setUser, me);
          return;
        } catch {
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
  completeSso: (token: string) => Promise<boolean>;
  lastAuthError: () => string | null;
  logout: () => Promise<void>;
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
  const [isLoading, setIsLoading] = useState<boolean>(() => !!token || hasSessionHint());
  const [error, setError] = useState<string | null>(null);

  const lastErrorRef = useRef<string | null>(null);

  useEffect(() => {
    setUnauthenticatedHandler(() => {
      setToken(null);
      applyUser(setUser, null);
    });
  }, []);

  useEffect(() => {
    let cancelled = false;

    (async () => {
      const stored = sessionStorage.getItem(TOKEN_KEY);

      if (stored) {
        const { ok, transient } = await hydrateUser(setUser, () => cancelled);
        if (!cancelled) {
          if (ok || transient) {
            setToken(stored);
            if (ok) markSessionActive();
          } else {
            sessionStorage.removeItem(TOKEN_KEY);
            clearSessionHint();
            setToken(null);
            applyUser(setUser, null);
          }
          setIsLoading(false);
        }
        return;
      }

      if (!hasSessionHint()) {
        setIsLoading(false);
        return;
      }
      try {
        const fresh = await refreshAccessToken();
        if (!cancelled) setToken(fresh);
        await hydrateUser(setUser, () => cancelled);
      } catch (err) {
        if (cancelled) return;
        if (!(err instanceof BackendDownError)) {
          clearSessionHint();
          sessionStorage.removeItem(TOKEN_KEY);
          setToken(null);
          applyUser(setUser, null);
        }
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
    try {
      const resp = await Auth.localLogin({ email, password });
      sessionStorage.setItem(TOKEN_KEY, resp.access_token);
      setToken(resp.access_token);
      markSessionActive();
      telemetry.emit('auth.login');
      await hydrateUser(setUser, () => false);
      return true;
    } catch (err: unknown) {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Login failed')
          : 'Login failed';
      setError(msg);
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
    setUserTimeZone(tz);
    setUser((u) => (u ? { ...u, timezone: tz } : u));
  }, []);

  const logout = useCallback(async () => {
    try {
      telemetry.emit('auth.logout');
      await telemetry.flushNow();
      await Auth.logout();
    } catch {
    } finally {
      sessionStorage.removeItem(TOKEN_KEY);
      clearSessionHint();
      setToken(null);
      applyUser(setUser, null);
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
