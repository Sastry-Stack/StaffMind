/**
 * useRemoteData — THE single 4-state data-fetching hook.
 *
 * Every page MUST use this. No raw axios, no raw useQuery.
 *
 * States:
 *   loading | down | empty | partial | ok
 */
import { keepPreviousData, useQuery, type QueryKey } from '@tanstack/react-query';
import { BackendDownError, NotFoundError, PermissionDeniedError } from './client';

/** Common to every state.
 *
 *  `refreshing` is REQUIRED for a usable refresh control: react-query's
 *  `isLoading` is true only on the FIRST load, so during a manual refetch of
 *  already-loaded data the status stays 'ok' and a spinner bound to
 *  `status === 'loading'` never moves. Surfaces that offer a Refresh button
 *  must bind to this instead, or the button looks broken. */
type RemoteCommon = { retry: () => Promise<unknown>; refreshing: boolean };

export type RemoteState<T> =
  | ({ status: 'loading' } & RemoteCommon)
  | ({ status: 'down'; error: Error } & RemoteCommon)
  // Distinct from `down`: the backend WAS reachable and answered 403.
  // Retrying never helps — the user simply lacks the role/scope. The
  // boundary renders an "access restricted" panel instead of the
  // transient "service unavailable, retry" card.
  | ({ status: 'forbidden'; error: Error } & RemoteCommon)
  | ({ status: 'empty' } & RemoteCommon)
  | ({ status: 'partial'; data: T; reason: string } & RemoteCommon)
  | ({ status: 'ok'; data: T } & RemoteCommon);

export interface UseRemoteDataOptions<T> {
  /** Override empty detection. Default: null/undefined, [], or {items:[]}. */
  isEmpty?: (d: T) => boolean;
  /** Return a reason string when data is partial; null when complete. */
  isPartial?: (d: T) => string | null;
  /** Override react-query retry. Default 1. */
  retries?: number;
  /** Disable polling. */
  enabled?: boolean;
  /**
   * Keep showing the PREVIOUS key's data while a new key loads, instead of
   * dropping to `status: "loading"`.
   *
   * Opt-in, because it changes what a page shows mid-flight. It is for
   * surfaces where the key encodes a FILTER the user just changed: without
   * it, RemoteBoundary swaps the whole body for a short skeleton, the
   * document collapses from tall to short, and the browser clamps scroll to
   * the top — so clicking a row far down the page throws you back up and you
   * have to scroll down again to see the result of your own click.
   *
   * The cost: for the duration of the fetch the page shows the PREVIOUS
   * filter's numbers. A caller that sets this MUST surface `refreshing`
   * (dim, spinner, something) — otherwise one filter's figures sit silently
   * under another filter's label.
   */
  keepPrevious?: boolean;
}

// Exported for unit tests — these are the heart of the 4-state classifier.
export const defaultIsEmpty = <T,>(d: T): boolean => {
  if (d == null) return true;
  if (Array.isArray(d)) return d.length === 0;
  if (typeof d === 'object') {
    const o = d as Record<string, unknown>;
    if (Array.isArray(o.items)) return (o.items as unknown[]).length === 0;
    if (Array.isArray(o.results)) return (o.results as unknown[]).length === 0;
    if (Array.isArray(o.data)) return (o.data as unknown[]).length === 0;
    if (Object.keys(o).length === 0) return true;
  }
  return false;
};

export const defaultIsPartial = <T,>(d: T): string | null => {
  if (d == null || typeof d !== 'object') return null;
  const o = d as Record<string, unknown>;
  if (o.is_indicative === true) return 'indicative values';
  if (o.is_stale === true) return 'stale data';
  if (o.is_partial === true) return typeof o.partial_reason === 'string' ? o.partial_reason : 'incomplete response';
  if (typeof o.partial_reason === 'string' && o.partial_reason.length > 0) return o.partial_reason;
  return null;
};

export function useRemoteData<T>(
  key: QueryKey,
  fetcher: () => Promise<T>,
  opts: UseRemoteDataOptions<T> = {},
): RemoteState<T> {
  const {
    isEmpty = defaultIsEmpty, isPartial = defaultIsPartial,
    retries = 1, enabled = true, keepPrevious = false,
  } = opts;

  const q = useQuery<T, Error>({
    queryKey: key,
    queryFn: fetcher,
    retry: (failureCount, error) => {
      if (error instanceof NotFoundError) return false;
      // A 403 won't change on retry — don't waste a round-trip.
      if (error instanceof PermissionDeniedError) return false;
      if (failureCount >= retries) return false;
      return true;
    },
    enabled,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
    placeholderData: keepPrevious ? keepPreviousData : undefined,
  });

  // Returns the refetch promise so a caller can await it and confirm to the
  // user that the refresh actually completed.
  const retry = () => q.refetch();
  const refreshing = q.isFetching;

  if (q.isLoading) return { status: 'loading', retry, refreshing };

  if (q.isError) {
    const err = q.error;
    // NotFound is "empty" — backend route exists but no data.
    if (err instanceof NotFoundError) return { status: 'empty', retry, refreshing };
    // 403 — reachable but not authorised. Its own state (no retry).
    if (err instanceof PermissionDeniedError) return { status: 'forbidden', error: err, retry, refreshing };
    // Backend down is the explicit fail state.
    if (err instanceof BackendDownError) return { status: 'down', error: err, retry, refreshing };
    // Anything else (validation, unexpected) — show as down so user retries.
    return { status: 'down', error: err, retry, refreshing };
  }

  const data = q.data as T;
  if (data === undefined) return { status: 'loading', retry, refreshing };

  if (isEmpty(data)) return { status: 'empty', retry, refreshing };

  const partialReason = isPartial(data);
  if (partialReason) return { status: 'partial', data, reason: partialReason, retry, refreshing };

  return { status: 'ok', data, retry, refreshing };
}
