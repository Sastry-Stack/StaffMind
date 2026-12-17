import { keepPreviousData, useQuery, type QueryKey } from '@tanstack/react-query';
import { BackendDownError, NotFoundError, PermissionDeniedError } from './client';

type RemoteCommon = { retry: () => Promise<unknown>; refreshing: boolean };

export type RemoteState<T> =
  | ({ status: 'loading' } & RemoteCommon)
  | ({ status: 'down'; error: Error } & RemoteCommon)
  | ({ status: 'forbidden'; error: Error } & RemoteCommon)
  | ({ status: 'empty' } & RemoteCommon)
  | ({ status: 'partial'; data: T; reason: string } & RemoteCommon)
  | ({ status: 'ok'; data: T } & RemoteCommon);

export interface UseRemoteDataOptions<T> {
  isEmpty?: (d: T) => boolean;
  isPartial?: (d: T) => string | null;
  retries?: number;
  enabled?: boolean;
  keepPrevious?: boolean;
}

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
      if (error instanceof PermissionDeniedError) return false;
      if (failureCount >= retries) return false;
      return true;
    },
    enabled,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
    placeholderData: keepPrevious ? keepPreviousData : undefined,
  });

  const retry = () => q.refetch();
  const refreshing = q.isFetching;

  if (q.isLoading) return { status: 'loading', retry, refreshing };

  if (q.isError) {
    const err = q.error;
    if (err instanceof NotFoundError) return { status: 'empty', retry, refreshing };
    if (err instanceof PermissionDeniedError) return { status: 'forbidden', error: err, retry, refreshing };
    if (err instanceof BackendDownError) return { status: 'down', error: err, retry, refreshing };
    return { status: 'down', error: err, retry, refreshing };
  }

  const data = q.data as T;
  if (data === undefined) return { status: 'loading', retry, refreshing };

  if (isEmpty(data)) return { status: 'empty', retry, refreshing };

  const partialReason = isPartial(data);
  if (partialReason) return { status: 'partial', data, reason: partialReason, retry, refreshing };

  return { status: 'ok', data, retry, refreshing };
}
