/**
 * BookmarkToggle — the ONE star button for pinning a record to the top-nav
 * bookmarks menu (CLAUDE.md rule 12). Reused on every grand-record hero
 * (account / contact / lead / opportunity). Optimistic via the shared
 * useBookmarks cache, so the nav menu updates the instant you click.
 */
import { useState } from 'react';
import { Star } from 'lucide-react';
import { toast } from 'sonner';
import { cn } from '@/lib/utils';
import { useBookmarks, type BookmarkEntityType } from '@/lib/api/useBookmarks';

export const BookmarkToggle = ({
  entityType, entityId, label, className,
}: {
  entityType: BookmarkEntityType;
  entityId: string;
  label: string;
  /** Optional extra classes (twMerge-composed) — lets a caller override the
   *  default (e.g. give it a solid bg-card so it reads on a gradient hero). */
  className?: string;
}) => {
  const { isBookmarked, toggle } = useBookmarks();
  const [busy, setBusy] = useState(false);
  const on = isBookmarked(entityType, entityId);

  const click = async () => {
    setBusy(true);
    try {
      const nowOn = await toggle(entityType, entityId, label);
      toast.success(nowOn ? 'Bookmarked' : 'Bookmark removed');
    } catch {
      toast.error('Could not update bookmark');
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      onClick={click}
      disabled={busy}
      aria-pressed={on}
      title={on ? 'Remove bookmark' : 'Bookmark this'}
      className={cn(
        'inline-flex h-8 w-8 items-center justify-center rounded-md border transition-colors disabled:opacity-50',
        on
          ? 'border-warning/40 bg-warning/10 text-warning hover:bg-warning/20'
          : 'border-border text-muted-foreground hover:bg-accent hover:text-foreground',
        className,
      )}
    >
      <Star className={`h-4 w-4 ${on ? 'fill-current' : ''}`} />
    </button>
  );
};

export default BookmarkToggle;
