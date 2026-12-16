/**
 * BookmarksMenu — the top-nav quick-access dropdown for a user's pinned
 * records. Star trigger (badge = count) → grouped list; click navigates to the
 * record. Shares the useBookmarks cache with every BookmarkToggle, so pinning
 * anywhere updates this menu live. Honest empty state when nothing's pinned.
 */
import { useNavigate } from 'react-router-dom';
import { Star, Building2, User, Zap, Target, X } from 'lucide-react';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator,
} from '@/components/ui/dropdown-menu';
import { useBookmarks, type BookmarkEntityType } from '@/lib/api/useBookmarks';

const META: Record<BookmarkEntityType, { icon: typeof Building2; noun: string; href: (id: string) => string }> = {
  account: { icon: Building2, noun: 'Account', href: (id) => `/accounts?account_id=${id}` },
  contact: { icon: User, noun: 'Contact', href: (id) => `/contacts?contact_id=${id}` },
  lead: { icon: Zap, noun: 'Lead', href: (id) => `/leads?lead_id=${id}` },
  opportunity: { icon: Target, noun: 'Opportunity', href: (id) => `/deals/${id}` },
};

export const BookmarksMenu = () => {
  const navigate = useNavigate();
  const { items, toggle } = useBookmarks();

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          aria-label={`Bookmarks (${items.length})`}
          title="Bookmarks"
          className="relative rounded-lg p-2 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <Star className="h-5 w-5" />
          {items.length > 0 && (
            <span className="absolute -right-0.5 -top-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-warning px-1 text-[10px] font-bold text-white">
              {items.length}
            </span>
          )}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="flex items-center gap-1.5 text-xs">
          <Star className="h-3.5 w-3.5 text-warning" /> Bookmarks
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {items.length === 0 ? (
          <p className="px-2 py-3 text-xs text-muted-foreground">
            No bookmarks yet — click the ☆ on any account, contact, lead or deal to pin it here.
          </p>
        ) : (
          items.map((b) => {
            const meta = META[b.entity_type];
            const Icon = meta?.icon ?? Star;
            return (
              <DropdownMenuItem
                key={b.id}
                onSelect={() => meta && navigate(meta.href(b.entity_id))}
                className="group flex items-center gap-2"
              >
                <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{b.label}</span>
                <span className="shrink-0 text-[10px] uppercase tracking-wide text-muted-foreground">{meta?.noun}</span>
                <button
                  aria-label="Remove bookmark"
                  onClick={(e) => { e.stopPropagation(); void toggle(b.entity_type, b.entity_id, b.label); }}
                  className="shrink-0 rounded p-0.5 text-muted-foreground opacity-0 hover:bg-accent hover:text-destructive group-hover:opacity-100"
                >
                  <X className="h-3 w-3" />
                </button>
              </DropdownMenuItem>
            );
          })
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

export default BookmarksMenu;
