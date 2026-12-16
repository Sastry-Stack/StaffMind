/**
 * useBookmarks — the ONE bookmark data hook (CLAUDE.md rule 12). Wraps the
 * self-scoped /bookmarks feed in react-query so the top-nav menu and every
 * BookmarkToggle share one cache: toggling on a record updates the nav menu
 * instantly, and vice-versa.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Bookmarks, type BookmarkRecord } from './endpoints';

export type BookmarkEntityType = 'account' | 'contact' | 'lead' | 'opportunity';

const KEY = ['bookmarks', 'mine'] as const;

export const useBookmarks = () => {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: KEY,
    queryFn: () => Bookmarks.list().then((r) => r.items ?? []),
    staleTime: 30_000,
  });
  const items: BookmarkRecord[] = query.data ?? [];

  const isBookmarked = (entityType: string, entityId: string) =>
    items.some((b) => b.entity_type === entityType && b.entity_id === entityId);

  const toggle = async (
    entityType: BookmarkEntityType,
    entityId: string,
    label: string,
  ): Promise<boolean> => {
    const on = isBookmarked(entityType, entityId);
    if (on) await Bookmarks.remove(entityType, entityId);
    else await Bookmarks.add({ entity_type: entityType, entity_id: entityId, label });
    await qc.invalidateQueries({ queryKey: ['bookmarks'] });
    return !on; // new state
  };

  return { items, loading: query.status === 'pending', isBookmarked, toggle };
};
