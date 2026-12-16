/**
 * Central API client — single axios instance.
 *
 * Contract:
 *   - baseURL '/api/v1' so nginx proxies it
 *   - Bearer token from sessionStorage
 *   - 5xx / network / timeout → BackendDownError
 *   - 401 → logout + redirect '/'
 *   - 403 → PermissionDeniedError (toast)
 *   - 404 → NotFoundError
 */
import axios, { AxiosError, AxiosInstance, AxiosRequestConfig } from 'axios';
import { toast } from 'sonner';

export const TOKEN_KEY = 'pinacca_access_token';
export const API_TIMEOUT_MS = 15_000;
/** IMPORT calls only. 15 s is right for a page load and wrong for work that
 *  is inherently long: analysing a 3,000-row spreadsheet takes seconds and
 *  writing one takes tens of them (~12-18 ms per row, three inserts and two
 *  guard reads each). The org hit this on a real migration — the accounts
 *  import reported a failure in the browser while all 1,001 rows landed, and
 *  the obvious next move after that is to import the file again.
 *
 *  The commit is CHUNKED (`BulkImportApi.commitAll`), so this is headroom for
 *  one chunk rather than a licence for an unbounded request — and the analyse
 *  and upload steps, which cannot be chunked, need it outright. */
export const IMPORT_TIMEOUT_MS = 120_000;

// ─── Session hint ────────────────────────────────────────────────────────────
//
// The access token lives in sessionStorage: short-lived and per-TAB, so it is
// gone after a tab close, a browser restore, or in a duplicated tab. The
// durable credential is the httpOnly `pinacca_refresh` cookie (7 days) -- and
// JavaScript cannot read it, by design.
//
// So boot has no way to distinguish "this browser had a session, its access
// token just is not in THIS tab" from "nobody is signed in", and it used to
// assume the second. This flag answers that one question. It is NOT a
// credential: it holds no token, authorises nothing, and is trusted by nothing
// except our own decision to ATTEMPT a refresh. The refresh cookie remains the
// only authority and the server validates it. Forging this flag buys an
// attacker exactly one 401.
//
// localStorage rather than sessionStorage precisely because it must outlive the
// tab -- that is the signal.
const SESSION_HINT_KEY = 'pinacca_has_session';

/** Record that this browser has an established session (login / refresh). */
export const markSessionActive = (): void => {
  try {
    localStorage.setItem(SESSION_HINT_KEY, '1');
  } catch {
    /* private mode / storage disabled — restore just falls back to "no hint" */
  }
};

/** Forget it: explicit logout, or a refresh token the server refused. */
export const clearSessionHint = (): void => {
  try {
    localStorage.removeItem(SESSION_HINT_KEY);
  } catch {
    /* ignore */
  }
};

/** Is a cookie-based restore worth attempting? */
export const hasSessionHint = (): boolean => {
  try {
    return localStorage.getItem(SESSION_HINT_KEY) === '1';
  } catch {
    return false;
  }
};

// ─── Typed error classes ─────────────────────────────────────────────────────

export class BackendDownError extends Error {
  readonly kind = 'backend_down' as const;
  constructor(message = 'Backend unavailable', readonly cause?: unknown) {
    super(message);
    this.name = 'BackendDownError';
  }
}

export class NotFoundError extends Error {
  readonly kind = 'not_found' as const;
  constructor(message = 'Resource not found') {
    super(message);
    this.name = 'NotFoundError';
  }
}

export class PermissionDeniedError extends Error {
  readonly kind = 'permission_denied' as const;
  constructor(message = 'Permission denied') {
    super(message);
    this.name = 'PermissionDeniedError';
  }
}

/**
 * Request-config extension for the one opt-out this client supports: a
 * caller that already treats a 403 as an ANTICIPATED, gracefully-degraded
 * outcome (not a real error — e.g. a best-effort facet fetch a lower-privileged
 * role is correctly denied) can set `suppressErrorToast` to skip the global
 * toast. Every other 403 (the default) still shows it — this is an opt-in
 * exception, not a loosening of the general rule.
 */
export interface RequestOptions extends AxiosRequestConfig {
  suppressErrorToast?: boolean;
}

export class PartialDataError extends Error {
  readonly kind = 'partial' as const;
  constructor(readonly reason: string) {
    super(`Partial data: ${reason}`);
    this.name = 'PartialDataError';
  }
}

// ─── Logout hook (set by AuthContext on mount) ───────────────────────────────

type LogoutFn = () => void;
let onUnauthenticated: LogoutFn | null = null;
export const setUnauthenticatedHandler = (fn: LogoutFn) => {
  onUnauthenticated = fn;
};

// ─── Silent token refresh ─────────────────────────────────────────────────────
// The access token is short-lived (15 min); the backend issues a long-lived,
// rotating refresh token as an httpOnly cookie on login (POST /auth/refresh
// reads it — no body needed, the browser attaches the cookie automatically).
// On every use the backend ROTATES the refresh token, so two concurrent
// refresh calls would make the second look like reuse — `refreshPromise`
// ensures only one is ever in flight.
let refreshPromise: Promise<string> | null = null;

export async function refreshAccessToken(
  post: (url: string) => Promise<{ data: { access_token: string } }> = (url) => api.post(url),
): Promise<string> {
  if (!refreshPromise) {
    refreshPromise = post('/auth/refresh')
      .then((r) => {
        const token = r.data.access_token;
        sessionStorage.setItem(TOKEN_KEY, token);
        // The cookie just proved itself, so the hint is earned rather than
        // assumed. Also back-fills sessions that predate the hint existing.
        markSessionActive();
        return token;
      })
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

/** Test-only: clears the module-level in-flight-refresh cache between tests. */
export const __resetRefreshStateForTests = () => {
  refreshPromise = null;
};

// ─── Axios instance ──────────────────────────────────────────────────────────

export const api: AxiosInstance = axios.create({
  baseURL: '/api/v1',
  timeout: API_TIMEOUT_MS,
  headers: { 'Content-Type': 'application/json' },
});

// Bearer token interceptor — pulls fresh from sessionStorage each call.
api.interceptors.request.use((config) => {
  const token = typeof window !== 'undefined' ? sessionStorage.getItem(TOKEN_KEY) : null;
  if (token && config.headers) {
    // AxiosHeaders has a .set() helper; fall back to bracket access for plain objects.
    if (typeof (config.headers as { set?: (k: string, v: string) => void }).set === 'function') {
      (config.headers as { set: (k: string, v: string) => void }).set('Authorization', `Bearer ${token}`);
    } else {
      (config.headers as Record<string, string>).Authorization = `Bearer ${token}`;
    }
  }
  // Administrator's division view (lib/division.ts). Sent whenever chosen; the
  // SERVER honours it for org_admin / super_admin only, so for anyone else it
  // is inert. Read inline (not imported) to keep this module free of React.
  try {
    const view = typeof window !== 'undefined' ? localStorage.getItem('staffmind.viewDivision') : null;
    if ((view === 'services' || view === 'staffing') && config.headers) {
      if (typeof (config.headers as { set?: (k: string, v: string) => void }).set === 'function') {
        (config.headers as { set: (k: string, v: string) => void }).set('X-StaffMind-Division', view);
      } else {
        (config.headers as Record<string, string>)['X-StaffMind-Division'] = view;
      }
    }
  } catch {
    /* storage unavailable — no view chosen */
  }
  return config;
});

// V&R §3.2 SC #10 — emit `mutation.<name>` adoption telemetry on
// successful POST/PUT/PATCH/DELETE responses. Skips the telemetry
// endpoint itself (prevents recursion) and the auth endpoints (those
// are emitted separately by AuthContext as auth.login/auth.logout).
const _MUTATION_METHODS = new Set(['post', 'put', 'patch', 'delete']);
const _emitMutationTelemetry = (config: { method?: string; url?: string }) => {
  const method = (config.method || '').toLowerCase();
  const url = config.url || '';
  if (!_MUTATION_METHODS.has(method)) return;
  if (url.includes('/telemetry/event')) return;
  if (url.includes('/auth/')) return;
  // Lazy import to avoid a static cycle with telemetry.ts (which imports
  // this client). The hook lives in a separate module loaded at startup.
  import('../telemetry')
    .then(({ telemetry }) => {
      // Derive a stable name from the URL: strip leading slash + query,
      // collapse uuid-like segments into ':id' to keep cardinality low.
      const path = url.split('?')[0].replace(/^\/+/, '');
      const compact = path
        .split('/')
        .map((seg) => (/^[0-9a-f-]{8,}$/i.test(seg) ? ':id' : seg))
        .join('.');
      telemetry.emit(`mutation.${method}.${compact}`);
    })
    .catch(() => {
      // If the telemetry module fails to load, drop silently.
    });
};

type ApiErrorResponse = {
  error?: { code?: string; message?: string; details?: Record<string, unknown> };
  detail?: string;
  message?: string;
};

const errorDetail = (error: AxiosError<ApiErrorResponse>): string => {
  const data = error.response?.data;
  return String(
    (data && data.error && data.error.message) ||
    (data && data.detail) ||
    (data && data.message) ||
    error.message,
  );
};

/**
 * 401 handling, extracted so it's unit-testable without a real network.
 * Non-auth-route 401 (an already-authenticated request whose 15-min access
 * token expired) → silently refresh via the httpOnly refresh cookie and
 * retry the ORIGINAL request once with the new token. Only a request that's
 * already been retried once (`_retriedAfterRefresh`), or a refresh call that
 * itself fails (refresh token expired/revoked), falls back to a real logout.
 */
export async function handleResponseRejected(
  error: AxiosError<ApiErrorResponse>,
  deps: {
    refresh?: (post?: (url: string) => Promise<{ data: { access_token: string } }>) => Promise<string>;
    retry?: (cfg: AxiosRequestConfig) => Promise<unknown>;
  } = {},
): Promise<unknown> {
  const refresh = deps.refresh ?? refreshAccessToken;
  const retry = deps.retry ?? ((cfg: AxiosRequestConfig) => api(cfg));

  const url = error.config?.url ?? '';
  const isAuthRoute =
    url.includes('/auth/local-login') ||
    url.includes('/auth/sso/') ||
    url.includes('/auth/refresh');

  if (isAuthRoute) {
    // Auth-route 401 (e.g. a bad login attempt) — surface the real message.
    return Promise.reject(new Error(errorDetail(error) || 'Authentication failed'));
  }

  const original = error.config as (AxiosRequestConfig & { _retriedAfterRefresh?: boolean }) | undefined;
  if (original && !original._retriedAfterRefresh) {
    original._retriedAfterRefresh = true;
    try {
      const newToken = await refresh();
      const headers = (original.headers ?? {}) as Record<string, string>;
      headers.Authorization = `Bearer ${newToken}`;
      original.headers = headers;
      return await retry(original);
    } catch (refreshErr) {
      // A refresh that could not REACH the server is not a dead session.
      //
      // This `catch` used to be bare, with the comment "refresh token itself is
      // invalid/expired/revoked" — an assumption, not a fact. The response
      // interceptor turns a timeout, a network drop and any 5xx into a
      // BackendDownError, so all three landed here and were read as "the
      // server refused you". The session was cleared, the hint dropped and the
      // browser hard-redirected to '/'.
      //
      // Observed in prod (2026-08-31): the api had minReplicas 0, so the first
      // request after an idle period hit a cold start, exceeded the 15s client
      // timeout, and anyone whose access token happened to be due for refresh
      // in that window was signed out — while their refresh cookie was still
      // perfectly valid for days.
      //
      // Same distinction the BOOT path already makes (AuthContext, 2b12f58):
      // TRANSPORT failure keeps the session, REJECTION ends it. That fix was
      // applied to boot only; this is the other half, and the one users hit
      // while already working.
      if (refreshErr instanceof BackendDownError) {
        // Surface the transport failure so the page shows its own retryable
        // state. Nothing is cleared: the token stays, the cookie stays, and the
        // next request once the API is back succeeds without a re-login.
        return Promise.reject(refreshErr);
      }
      // Anything else means the server actually answered and refused —
      // expired, revoked, or reused refresh token. That IS the end of the
      // session; fall through to logout.
    }
  }

  try {
    sessionStorage.removeItem(TOKEN_KEY);
    // The refresh token is gone/expired/revoked, so there is nothing left to
    // restore from. Drop the hint too, or the next boot would spend a doomed
    // /auth/refresh rediscovering that.
    clearSessionHint();
    onUnauthenticated?.();
  } finally {
    if (typeof window !== 'undefined' && window.location.pathname !== '/') {
      window.location.href = '/';
    }
  }
  return Promise.reject(error);
}

/**
 * 403 handling, extracted so the toast-suppression behavior is unit
 * testable without a real network (mirrors `handleResponseRejected` above).
 * Shows the global "Permission denied" toast unless the request opted out
 * via `suppressErrorToast`.
 */
export async function handlePermissionDenied(
  error: AxiosError<ApiErrorResponse>,
  notify: (message: string, opts: { description: string }) => void = toast.error,
): Promise<never> {
  const detail = errorDetail(error);
  const suppressed = (error.config as RequestOptions | undefined)?.suppressErrorToast;
  if (!suppressed) {
    notify('Permission denied', { description: detail });
  }
  throw new PermissionDeniedError(detail);
}

// Response interceptor — classify errors.
api.interceptors.response.use(
  (resp) => {
    try {
      _emitMutationTelemetry(resp.config ?? {});
    } catch {
      // Never let telemetry break a successful response.
    }
    return resp;
  },
  (error: AxiosError<ApiErrorResponse>) => {
    // Network / timeout / CORS — no response from server.
    if (!error.response) {
      const isTimeout = error.code === 'ECONNABORTED';
      const msg = isTimeout ? 'Backend timed out' : 'Backend is unreachable';
      // Global toast — visible once. Pages also render in-page state via useRemoteData.
      toast.error('Service unavailable', { description: msg });
      return Promise.reject(new BackendDownError(msg, error));
    }

    const { status } = error.response;
    const detail = errorDetail(error);

    if (status >= 500) {
      toast.error('Service unavailable', { description: `Server error ${status}` });
      return Promise.reject(new BackendDownError(`Server error ${status}: ${detail}`, error));
    }

    if (status === 401) {
      return handleResponseRejected(error);
    }

    if (status === 403) {
      return handlePermissionDenied(error);
    }

    if (status === 404) {
      return Promise.reject(new NotFoundError(String(detail)));
    }

    return Promise.reject(error);
  },
);

// ─── Convenience unwrappers ──────────────────────────────────────────────────
// Endpoints return AxiosResponse — unwrap to data for the useRemoteData fetcher.

export const unwrap = <T,>(p: Promise<{ data: T }>): Promise<T> => p.then((r) => r.data);
export type Paginated<T> = { items: T[]; total: number; page?: number; page_size?: number };
export type { AxiosRequestConfig };
