import { useQueryClient } from '@tanstack/react-query';

/**
 * Every entity has TWO react-query caches: the grid's own paginated query
 * (['<entity>','grid',...]) and the page-level full-population query that
 * drives the header count / filter chips / Board view (['<entity>','list']).
 * A grid-local mutation (inline-edit, delete, deactivate, the row-action
 * Edit drawer, bulk owner-reassign) only ever refetches its OWN query —
 * found live (2026-07-09): every one of those mutations left the header/
 * chips/Board showing pre-mutation numbers until a full page reload.
 *
 * invalidateQueries matches by key PREFIX, so invalidating [entityKey]
 * catches both caches in one call. Call this alongside (not instead of)
 * the grid's own refetch/reloadKey bump after every mutation.
 */
export const useInvalidateEntity = (entityKey: string) => {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: [entityKey] });
};
