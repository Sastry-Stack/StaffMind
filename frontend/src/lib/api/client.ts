import axios, { AxiosError, AxiosInstance, AxiosRequestConfig } from 'axios';
import { toast } from 'sonner';

export const TOKEN_KEY = 'pinacca_access_token';
export const API_TIMEOUT_MS = 15_000;
export const IMPORT_TIMEOUT_MS = 120_000;

const SESSION_HINT_KEY = 'pinacca_has_session';

export const markSessionActive = (): void => {
  try {
    localStorage.setItem(SESSION_HINT_KEY, '1');
  } catch {
  }
};

export const clearSessionHint = (): void => {
  try {
    localStorage.removeItem(SESSION_HINT_KEY);
  } catch {
  }
};

export const hasSessionHint = (): boolean => {
  try {
    return localStorage.getItem(SESSION_HINT_KEY) === '1';
  } catch {
    return false;
  }
};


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


type LogoutFn = () => void;
let onUnauthenticated: LogoutFn | null = null;
export const setUnauthenticatedHandler = (fn: LogoutFn) => {
  onUnauthenticated = fn;
};

let refreshPromise: Promise<string> | null = null;

export async function refreshAccessToken(
  post: (url: string) => Promise<{ data: { access_token: string } }> = (url) => api.post(url),
): Promise<string> {
  if (!refreshPromise) {
    refreshPromise = post('/auth/refresh')
      .then((r) => {
        const token = r.data.access_token;
        sessionStorage.setItem(TOKEN_KEY, token);
        markSessionActive();
        return token;
      })
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

export const __resetRefreshStateForTests = () => {
  refreshPromise = null;
};


export const api: AxiosInstance = axios.create({
  baseURL: '/api/v1',
  timeout: API_TIMEOUT_MS,
  headers: { 'Content-Type': 'application/json' },
});

api.interceptors.request.use((config) => {
  const token = typeof window !== 'undefined' ? sessionStorage.getItem(TOKEN_KEY) : null;
  if (token && config.headers) {
    if (typeof (config.headers as { set?: (k: string, v: string) => void }).set === 'function') {
      (config.headers as { set: (k: string, v: string) => void }).set('Authorization', `Bearer ${token}`);
    } else {
      (config.headers as Record<string, string>).Authorization = `Bearer ${token}`;
    }
  }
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
  }
  return config;
});

const _MUTATION_METHODS = new Set(['post', 'put', 'patch', 'delete']);
const _emitMutationTelemetry = (config: { method?: string; url?: string }) => {
  const method = (config.method || '').toLowerCase();
  const url = config.url || '';
  if (!_MUTATION_METHODS.has(method)) return;
  if (url.includes('/telemetry/event')) return;
  if (url.includes('/auth/')) return;
  import('../telemetry')
    .then(({ telemetry }) => {
      const path = url.split('?')[0].replace(/^\/+/, '');
      const compact = path
        .split('/')
        .map((seg) => (/^[0-9a-f-]{8,}$/i.test(seg) ? ':id' : seg))
        .join('.');
      telemetry.emit(`mutation.${method}.${compact}`);
    })
    .catch(() => {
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
      if (refreshErr instanceof BackendDownError) {
        return Promise.reject(refreshErr);
      }
    }
  }

  try {
    sessionStorage.removeItem(TOKEN_KEY);
    clearSessionHint();
    onUnauthenticated?.();
  } finally {
    if (typeof window !== 'undefined' && window.location.pathname !== '/') {
      window.location.href = '/';
    }
  }
  return Promise.reject(error);
}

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

api.interceptors.response.use(
  (resp) => {
    try {
      _emitMutationTelemetry(resp.config ?? {});
    } catch {
    }
    return resp;
  },
  (error: AxiosError<ApiErrorResponse>) => {
    if (!error.response) {
      const isTimeout = error.code === 'ECONNABORTED';
      const msg = isTimeout ? 'Backend timed out' : 'Backend is unreachable';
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


export const unwrap = <T,>(p: Promise<{ data: T }>): Promise<T> => p.then((r) => r.data);
export type Paginated<T> = { items: T[]; total: number; page?: number; page_size?: number };
export type { AxiosRequestConfig };
