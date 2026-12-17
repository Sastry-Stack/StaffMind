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
