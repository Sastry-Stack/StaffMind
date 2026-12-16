/**
 * New items: the news on everything this person may see that is followed,
 * newest first, grouped by day. The chips ask the server again (All /
 * Companies / People / Competitors / Watch only); "Show more" asks it for the
 * next page — never a client-side cap.
 *
 * Each item says whose news it is and where that subject sits, and offers the
 * one action that fits: Open the brief for a record's subject, Add as an
 * account / Add as a contact for something followed on its own (the shared
 * quick-create forms), nothing for a competitor (its news is on the brief of
 * the company it competes with).
 */
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import {
  Research, type FollowingFilter, type FollowingItem,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { cn } from '@/lib/utils';

import { AddFollowedRecord } from './AddFollowedRecord';
import { Tag, cardActionClass } from './BriefCard';
import {
  KIND_LABELS, SERVICE_LABELS, TONE_LABELS, WHERE_LABELS, dayHeading, dayKey, initials, isRecordKind,
} from './format';
import { SourceLink } from './SourceLink';

export const FEED_PAGE_SIZE = 20;

export const FEED_FILTERS: { value: FollowingFilter; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'companies', label: 'Companies' },
  { value: 'people', label: 'People' },
  { value: 'competitors', label: 'Competitors' },
  { value: 'watch', label: 'Watch only' },
];

const toneOf = (tone: string) =>
  tone === 'good' || tone === 'watch' || tone === 'mixed' ? tone : 'plain';

const whenOf = (item: FollowingItem) => item.source.published_at ?? item.found_at;

const whereLabel = (s: FollowingItem['subject']) =>
  s.in_staffmind === 'competitor' && s.competitor_of
    ? `Competitor of ${s.competitor_of}`
    : WHERE_LABELS[s.in_staffmind] ?? s.in_staffmind;

const ItemAction = ({ subject, onAdded }: { subject: FollowingItem['subject']; onAdded: () => void }) => {
  if (isRecordKind(subject.in_staffmind) && subject.record_id) {
    return (
      <Link to={`/brief/${subject.in_staffmind}/${subject.record_id}`} className={cardActionClass}>
        Open the brief
      </Link>
    );
  }
  if (subject.in_staffmind === 'followed_only') {
    return <AddFollowedRecord subjectId={subject.id} name={subject.name} kind={subject.kind} onAdded={onAdded} />;
  }
  return null;
};

/** One news item with its company, source and action — the Following feed's
 *  row, also the Talent Solutions Today news block's (rule 12). */
export const FeedItem = ({ item, onAdded }: { item: FollowingItem; onAdded: () => void }) => (
  <li className="flex flex-col gap-1.5 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:gap-4">
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      <div className="flex flex-wrap items-center gap-1.5 text-sm text-foreground">
        <span className="font-medium">{item.headline}</span>
        {TONE_LABELS[item.tone] && <Tag tone={toneOf(item.tone)}>{TONE_LABELS[item.tone]}</Tag>}
        <Tag>{KIND_LABELS[item.kind] ?? item.kind}</Tag>
        {item.confirmation_label && (
          <span className="text-xs italic text-muted-foreground">{item.confirmation_label}</span>
        )}
      </div>
      {item.summary && <span className="text-sm text-muted-foreground">{item.summary}</span>}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-muted text-xs font-semibold text-foreground"
          >
            {initials(item.subject.name)}
          </span>
          <span className="font-medium text-foreground">{item.subject.name}</span>
          <span>{whereLabel(item.subject)}</span>
        </span>
        <span className="inline-flex items-center gap-1">
          <SourceLink source={item.source} />
          <span>· via {SERVICE_LABELS[item.service] ?? item.service}</span>
        </span>
      </div>
    </div>
    <div className="shrink-0">
      <ItemAction subject={item.subject} onAdded={onAdded} />
    </div>
  </li>
);

type Loaded = { items: FollowingItem[]; total: number; page: number };

export const NewItemsFeed = () => {
  const [filter, setFilter] = useState<FollowingFilter>('all');
  const [state, setState] = useState<{ status: 'loading' } | { status: 'error' } | ({ status: 'ok' } & Loaded)>(
    { status: 'loading' },
  );
  const [loadingMore, setLoadingMore] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let live = true;
    setState({ status: 'loading' });
    Research.feed({ filter, page: 1, page_size: FEED_PAGE_SIZE })
      .then((p) => { if (live) setState({ status: 'ok', items: p.items, total: p.total, page: p.page }); })
      .catch(() => { if (live) setState({ status: 'error' }); });
    return () => { live = false; };
  }, [filter, reload]);

  const refetch = useCallback(() => setReload((n) => n + 1), []);

  const showMore = async () => {
    if (state.status !== 'ok') return;
    setLoadingMore(true);
    try {
      const next = await Research.feed({ filter, page: state.page + 1, page_size: FEED_PAGE_SIZE });
      setState((prev) => (prev.status === 'ok'
        ? { status: 'ok', items: [...prev.items, ...next.items], total: next.total, page: next.page }
        : prev));
    } catch (err) {
      toast.error(formatApiError(err));
    } finally {
      setLoadingMore(false);
    }
  };

  const groups: { key: string; heading: string; items: FollowingItem[] }[] = [];
  if (state.status === 'ok') {
    for (const item of state.items) {
      const key = dayKey(whenOf(item));
      const last = groups[groups.length - 1];
      if (last && last.key === key) last.items.push(item);
      else groups.push({ key, heading: dayHeading(whenOf(item)), items: [item] });
    }
  }

  return (
    <section className="rounded-xl border border-border bg-card shadow-card">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold text-foreground">New items</h2>
        <span className="text-xs text-muted-foreground">Newest first · only what you follow</span>
        <div className="ml-auto flex flex-wrap gap-1.5" role="group" aria-label="Show">
          {FEED_FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              aria-pressed={filter === f.value}
              onClick={() => setFilter(f.value)}
              className={cn(
                'rounded-full border px-2.5 py-0.5 text-xs font-medium',
                filter === f.value
                  ? 'border-primary bg-primary/10 text-primary'
                  : 'border-border text-muted-foreground hover:bg-accent',
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>
      <div className="px-4 py-3">
        {state.status === 'loading' && <p className="text-sm text-muted-foreground">Loading news…</p>}
        {state.status === 'error' && <p className="text-sm text-muted-foreground">The news could not be loaded.</p>}
        {state.status === 'ok' && state.items.length === 0 && (
          <p className="text-sm text-muted-foreground">Nothing new on what you follow.</p>
        )}
        {groups.map((g) => (
          <div key={g.key} className="mb-4 last:mb-0">
            <h3 className="mb-2 text-xs font-semibold text-muted-foreground">{g.heading}</h3>
            <ul className="flex flex-col divide-y divide-border">
              {g.items.map((i) => <FeedItem key={i.id} item={i} onAdded={refetch} />)}
            </ul>
          </div>
        ))}
        {state.status === 'ok' && state.items.length < state.total && (
          <button type="button" onClick={showMore} disabled={loadingMore} className={`${cardActionClass} mt-3`}>
            {loadingMore && <Loader2 className="h-3 w-3 animate-spin" />}
            Show more ({state.total - state.items.length} more)
          </button>
        )}
        <p className="mt-4 text-xs text-muted-foreground">
          Duplicates are dropped, and only ownership, results, contracts, compliance, security and
          leadership reach Today. Everything else stays here and on the record's timeline.
        </p>
      </div>
    </section>
  );
};

export default NewItemsFeed;
