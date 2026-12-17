import { describe, it, expect, vi, beforeEach } from 'vitest';
import type { AxiosError } from 'axios';
import {
  BackendDownError,
  TOKEN_KEY,
  clearSessionHint,
  handleResponseRejected,
  hasSessionHint,
  markSessionActive,
  refreshAccessToken,
  setUnauthenticatedHandler,
  __resetRefreshStateForTests,
} from './client';

const make401 = (url: string, retried = false): AxiosError =>
  ({
    response: { status: 401, data: {} },
    config: { url, headers: {}, _retriedAfterRefresh: retried },
    message: 'Request failed with status code 401',
    isAxiosError: true,
    toJSON: () => ({}),
  } as unknown as AxiosError);

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
  __resetRefreshStateForTests();
  setUnauthenticatedHandler(() => {});
});

describe('refreshAccessToken', () => {
  it('shares a single in-flight refresh call across concurrent callers', async () => {
    let resolvePost: (v: { data: { access_token: string } }) => void = () => {};
    const post = vi.fn(() => new Promise<{ data: { access_token: string } }>((res) => { resolvePost = res; }));

    const p1 = refreshAccessToken(post);
    const p2 = refreshAccessToken(post);
    resolvePost({ data: { access_token: 'new-token' } });

    const [t1, t2] = await Promise.all([p1, p2]);
    expect(t1).toBe('new-token');
    expect(t2).toBe('new-token');
    expect(post).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe('new-token');
  });

  it('allows a fresh refresh call once the prior one has settled', async () => {
    const post = vi.fn()
      .mockResolvedValueOnce({ data: { access_token: 'first' } })
      .mockResolvedValueOnce({ data: { access_token: 'second' } });

    const t1 = await refreshAccessToken(post);
    const t2 = await refreshAccessToken(post);

    expect(t1).toBe('first');
    expect(t2).toBe('second');
    expect(post).toHaveBeenCalledTimes(2);
  });
});

describe('handleResponseRejected', () => {
  it('silently refreshes and retries the original request on a 401 from a real route', async () => {
    const refresh = vi.fn().mockResolvedValue('fresh-token');
    const retry = vi.fn().mockResolvedValue({ data: 'ok' });
    const error = make401('/opportunities');

    const result = await handleResponseRejected(error, { refresh, retry });

    expect(result).toEqual({ data: 'ok' });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(retry).toHaveBeenCalledWith(expect.objectContaining({
      url: '/opportunities',
      headers: expect.objectContaining({ Authorization: 'Bearer fresh-token' }),
    }));
  });

  it('does not attempt a refresh a second time on an already-retried request — falls back to logout', async () => {
    const refresh = vi.fn().mockResolvedValue('fresh-token');
    const retry = vi.fn();
    const onUnauthenticated = vi.fn();
    setUnauthenticatedHandler(onUnauthenticated);
    sessionStorage.setItem(TOKEN_KEY, 'stale-token');
    const error = make401('/opportunities', true);

    await expect(handleResponseRejected(error, { refresh, retry })).rejects.toBe(error);

    expect(refresh).not.toHaveBeenCalled();
    expect(retry).not.toHaveBeenCalled();
    expect(onUnauthenticated).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('falls back to a real logout when the refresh token itself is invalid/expired', async () => {
    const refresh = vi.fn().mockRejectedValue(new Error('refresh token invalid'));
    const retry = vi.fn();
    const onUnauthenticated = vi.fn();
    setUnauthenticatedHandler(onUnauthenticated);
    sessionStorage.setItem(TOKEN_KEY, 'stale-token');
    const error = make401('/opportunities');

    await expect(handleResponseRejected(error, { refresh, retry })).rejects.toBe(error);

    expect(retry).not.toHaveBeenCalled();
    expect(onUnauthenticated).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('leaves auth-route 401s (e.g. a bad login attempt) untouched — no refresh attempted', async () => {
    const refresh = vi.fn();
    const retry = vi.fn();
    const error = make401('/auth/local-login');

    await expect(handleResponseRejected(error, { refresh, retry })).rejects.toThrow();

    expect(refresh).not.toHaveBeenCalled();
    expect(retry).not.toHaveBeenCalled();
  });
});


describe('session hint lifecycle', () => {
  it('a successful refresh arms it — the cookie just proved itself', async () => {
    expect(hasSessionHint()).toBe(false);
    await refreshAccessToken(vi.fn().mockResolvedValue({ data: { access_token: 't' } }));
    expect(hasSessionHint()).toBe(true);
  });

  it('a definitive 401 clears it, so the next boot does not retry a dead session', async () => {
    markSessionActive();
    const refresh = vi.fn().mockRejectedValue(new Error('refresh token reuse'));
    await handleResponseRejected(make401('/opportunities'), { refresh, retry: vi.fn() })
      .catch(() => { });

    expect(hasSessionHint()).toBe(false);
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('a SUCCESSFUL silent refresh leaves the session intact', async () => {
    markSessionActive();
    sessionStorage.setItem(TOKEN_KEY, 'old');
    const refresh = vi.fn().mockResolvedValue('fresh-token');
    await handleResponseRejected(make401('/accounts'), { refresh, retry: vi.fn().mockResolvedValue({}) });
    expect(hasSessionHint()).toBe(true);
  });

  it('never holds a token — it is a flag, not a credential', () => {
    sessionStorage.setItem(TOKEN_KEY, 'super-secret-token');
    markSessionActive();
    expect(JSON.stringify(localStorage)).not.toContain('super-secret-token');
  });

  it('survives storage being unavailable (private mode) without throwing', () => {
    const getItem = Storage.prototype.getItem;
    const setItem = Storage.prototype.setItem;
    Storage.prototype.getItem = () => { throw new Error('denied'); };
    Storage.prototype.setItem = () => { throw new Error('denied'); };
    try {
      expect(() => markSessionActive()).not.toThrow();
      expect(() => clearSessionHint()).not.toThrow();
      expect(hasSessionHint()).toBe(false);
    } finally {
      Storage.prototype.getItem = getItem;
      Storage.prototype.setItem = setItem;
    }
  });
});


describe('a refresh that cannot reach the server', () => {
  it('does NOT log the user out when the refresh times out', async () => {
    markSessionActive();
    sessionStorage.setItem(TOKEN_KEY, 'still-valid');
    const onLogout = vi.fn();
    setUnauthenticatedHandler(onLogout);

    const refresh = vi.fn().mockRejectedValue(new BackendDownError('Backend timed out'));
    await expect(
      handleResponseRejected(make401('/accounts'), { refresh, retry: vi.fn() }),
    ).rejects.toBeInstanceOf(BackendDownError);

    expect(sessionStorage.getItem(TOKEN_KEY)).toBe('still-valid');
    expect(hasSessionHint()).toBe(true);
    expect(onLogout).not.toHaveBeenCalled();
  });

  it('does NOT log the user out when refresh returns a 5xx', async () => {
    markSessionActive();
    sessionStorage.setItem(TOKEN_KEY, 'still-valid');
    const onLogout = vi.fn();
    setUnauthenticatedHandler(onLogout);

    const refresh = vi.fn().mockRejectedValue(new BackendDownError('Server error 503'));
    await expect(
      handleResponseRejected(make401('/opportunities'), { refresh, retry: vi.fn() }),
    ).rejects.toBeInstanceOf(BackendDownError);

    expect(sessionStorage.getItem(TOKEN_KEY)).toBe('still-valid');
    expect(hasSessionHint()).toBe(true);
    expect(onLogout).not.toHaveBeenCalled();
  });

  it('STILL logs out when the server actually refuses the refresh token', async () => {
    markSessionActive();
    sessionStorage.setItem(TOKEN_KEY, 'stale');
    const onLogout = vi.fn();
    setUnauthenticatedHandler(onLogout);

    const refresh = vi.fn().mockRejectedValue(new Error('refresh token reuse detected'));
    await handleResponseRejected(make401('/accounts'), { refresh, retry: vi.fn() })
      .catch(() => { });

    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
    expect(hasSessionHint()).toBe(false);
    expect(onLogout).toHaveBeenCalled();
  });

  it('a recovered 401 is still not a logout', async () => {
    markSessionActive();
    sessionStorage.setItem(TOKEN_KEY, 'old');
    const onLogout = vi.fn();
    setUnauthenticatedHandler(onLogout);

    const refresh = vi.fn().mockResolvedValue('fresh');
    const retry = vi.fn().mockResolvedValue({ data: 'ok' });
    await expect(
      handleResponseRejected(make401('/accounts'), { refresh, retry }),
    ).resolves.toEqual({ data: 'ok' });

    expect(hasSessionHint()).toBe(true);
    expect(onLogout).not.toHaveBeenCalled();
  });
});
