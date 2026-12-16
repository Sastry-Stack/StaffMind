/**
 * News on your accounts — the Talent Solutions Today block for company
 * research. The Following feed's `mine` filter: MATERIAL news on the companies
 * of the accounts this person works (they own the account, or an open lead or
 * open requirement on it), newest first. Each row is the feed's own row
 * (`FeedItem`), so the board and Following can never describe a story two ways.
 *
 * The board only mounts it while research is available to the viewer
 * (`useResearchEnabled`), so it never fetches a route that would refuse them.
 */
import { Link } from 'react-router-dom';
import { Newspaper } from 'lucide-react';

import { Research, type FollowingItem } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';

import { FeedItem } from './NewItemsFeed';

/** A board block, not the archive: the rest is one click away on Following. */
export const MY_NEWS_LIMIT = 5;

export const MyAccountsNews = () => {
  const state = useRemoteData(
    ['research', 'feed', 'mine'],
    () => Research.feed({ filter: 'mine', page: 1, page_size: MY_NEWS_LIMIT }),
    { isEmpty: () => false },
  );
  const page = state.status === 'ok' || state.status === 'partial' ? state.data : null;
  const items: FollowingItem[] = page?.items ?? [];

  return (
    <section className="h-full rounded-xl border border-border bg-card p-4" data-testid="my-accounts-news">
      <div className="mb-2 flex items-center gap-2">
        <Newspaper className="h-4 w-4 text-primary" aria-hidden />
        <h2 className="text-sm font-semibold text-foreground">News on your accounts</h2>
        <Link to="/following" className="ml-auto text-xs font-medium text-primary hover:underline">
          Following
        </Link>
      </div>
      {state.status === 'loading' && <p className="text-sm text-muted-foreground">Loading news…</p>}
      {(state.status === 'down' || state.status === 'forbidden') && (
        <p className="text-sm text-muted-foreground">The news could not be loaded.</p>
      )}
      {page && items.length === 0 && (
        <p className="text-sm text-muted-foreground">
          No important news on accounts you own, or have an open lead or opportunity on.
        </p>
      )}
      {items.length > 0 && (
        <ul className="flex flex-col divide-y divide-border">
          {items.map((i) => <FeedItem key={i.id} item={i} onAdded={() => { void state.retry(); }} />)}
        </ul>
      )}
      {page && page.total > items.length && (
        <Link to="/following" className="mt-2 inline-block text-xs font-medium text-primary hover:underline">
          {`${page.total - items.length} more on Following`}
        </Link>
      )}
    </section>
  );
};

export default MyAccountsNews;
