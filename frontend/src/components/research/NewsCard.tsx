/**
 * News: every item with its tone, kind and source; "New" on what reached us
 * since this person last looked; "one source, unconfirmed" on a rumour; the
 * rest a page at a time from the server (`GET /research/items`), never a
 * client-side cap.
 *
 * `compact` is the same card on a record's page: shown only while research is
 * on, it reads the first few items itself and sends the rest to the brief. It
 * never marks anything seen (only opening the brief does), so it shows no
 * "New" tags.
 */
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Research, type BriefItem, type BriefKind, type BriefOut } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { useResearchEnabled } from '@/lib/useOrgSettings';

import { BriefCard, Tag, cardActionClass } from './BriefCard';
import { KIND_LABELS, TONE_LABELS, itemsParam, shortDate } from './format';
import { SourceLink } from './SourceLink';

/** The brief shows the first page; "Show more" asks for the next one. */
export const NEWS_PAGE_SIZE = 20;
/** A record's page shows this many; the brief has the rest. */
export const COMPACT_NEWS_PAGE_SIZE = 3;

const toneOf = (tone: string) =>
  tone === 'good' || tone === 'watch' || tone === 'mixed' ? tone : 'plain';

export const NewsItem = ({ item, isNew }: { item: BriefItem; isNew: boolean }) => (
  <li className="grid grid-cols-[5rem_1fr] gap-x-3 py-2.5 first:pt-0 last:pb-0">
    <span className="text-xs text-muted-foreground">{shortDate(item.source.published_at ?? item.found_at)}</span>
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex flex-wrap items-center gap-1.5 text-sm text-foreground">
        {isNew && <Tag tone="new">New</Tag>}
        <span className="font-medium">{item.headline}</span>
        {TONE_LABELS[item.tone] && <Tag tone={toneOf(item.tone)}>{TONE_LABELS[item.tone]}</Tag>}
        <Tag>{KIND_LABELS[item.kind] ?? item.kind}</Tag>
        {item.confirmation_label && (
          <span className="text-xs italic text-muted-foreground">{item.confirmation_label}</span>
        )}
      </div>
      {item.summary && <span className="text-sm text-muted-foreground">{item.summary}</span>}
      <SourceLink source={item.source} />
    </div>
  </li>
);

type FullProps = {
  kind: BriefKind;
  recordId: string;
  news: BriefOut['news'];
  /** New since this person last looked — kept by the page for the whole visit,
   *  because marking the brief viewed resets the server's list. */
  newIds: ReadonlySet<string>;
  compact?: false;
};
type CompactProps = { kind: BriefKind; recordId: string; compact: true };

export const NewsCard = (props: FullProps | CompactProps) => {
  if (props.compact === true) return <CompactWhenOn kind={props.kind} recordId={props.recordId} />;
  const { kind, recordId, news, newIds } = props;
  return <BriefNews kind={kind} recordId={recordId} news={news} newIds={newIds} />;
};

/** A record's page renders nothing (and reads nothing) unless the org has
 *  research switched on — the BriefButton rule. */
const CompactWhenOn = ({ kind, recordId }: { kind: BriefKind; recordId: string }) =>
  useResearchEnabled() ? <CompactNews kind={kind} recordId={recordId} /> : null;

const CompactNews = ({ kind, recordId }: { kind: BriefKind; recordId: string }) => {
  const [state, setState] = useState<
    { status: 'loading' } | { status: 'error' } | { status: 'ok'; items: BriefItem[]; total: number }
  >({ status: 'loading' });

  useEffect(() => {
    let live = true;
    setState({ status: 'loading' });
    Research.items({ ...itemsParam(kind, recordId), page: 1, page_size: COMPACT_NEWS_PAGE_SIZE })
      .then((page) => { if (live) setState({ status: 'ok', items: page.items, total: page.total }); })
      .catch(() => { if (live) setState({ status: 'error' }); });
    return () => { live = false; };
  }, [kind, recordId]);

  const total = state.status === 'ok' ? state.total : 0;
  return (
    <BriefCard
      title="News"
      meta={state.status === 'ok' ? `${total} ${total === 1 ? 'item' : 'items'}` : undefined}
      action={<Link to={`/brief/${kind}/${recordId}`} className={cardActionClass}>Open the brief</Link>}
    >
      {state.status === 'loading' && <p className="text-sm text-muted-foreground">Loading news…</p>}
      {state.status === 'error' && <p className="text-sm text-muted-foreground">The news could not be loaded.</p>}
      {state.status === 'ok' && (state.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">No news yet.</p>
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {state.items.map((i) => <NewsItem key={i.id} item={i} isNew={false} />)}
        </ul>
      ))}
      {state.status === 'ok' && total > state.items.length && (
        <p className="mt-2 text-xs text-muted-foreground">
          {total - state.items.length} more in the brief.
        </p>
      )}
    </BriefCard>
  );
};

const BriefNews = ({ kind, recordId, news, newIds }: FullProps) => {
  const [more, setMore] = useState<BriefItem[]>([]);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);

  // A reloaded brief starts the list again from its first page.
  useEffect(() => { setMore([]); setPage(1); }, [news]);

  const shown = [...news.items, ...more];
  const newCount = shown.filter((i) => newIds.has(i.id)).length;

  const showMore = async () => {
    setLoading(true);
    try {
      const next = await Research.items({ ...itemsParam(kind, recordId), page: page + 1, page_size: NEWS_PAGE_SIZE });
      setMore((prev) => [...prev, ...next.items]);
      setPage(next.page);
    } catch (err) {
      toast.error(formatApiError(err));
    } finally {
      setLoading(false);
    }
  };

  const meta = `${news.total} ${news.total === 1 ? 'item' : 'items'}`
    + (newCount > 0 ? ` · ${newCount} new since you last looked` : '');

  return (
    <BriefCard title="News" meta={meta}>
      {shown.length === 0 ? (
        <p className="text-sm text-muted-foreground">{news.not_found ?? 'No news yet.'}</p>
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {shown.map((i) => <NewsItem key={i.id} item={i} isNew={newIds.has(i.id)} />)}
        </ul>
      )}
      {shown.length < news.total && (
        <button type="button" onClick={showMore} disabled={loading} className={`${cardActionClass} mt-3`}>
          {loading && <Loader2 className="h-3 w-3 animate-spin" />}
          Show more ({news.total - shown.length} more)
        </button>
      )}
    </BriefCard>
  );
};

export default NewsCard;
