import { useCallback, useEffect, useState } from 'react';
import { History, ChevronDown, Loader2 } from 'lucide-react';

import { Audit, type AuditEntry } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { formatDateTime } from '@/lib/format';
import { cn } from '@/lib/utils';

/**
 * RecordChangeList — the ONE "what changed on this record" list.
 *
 * Used by Account, Lead and Opportunity through `RecordHistoryCard`. Rows come
 * from `GET /audit/record` already humanized and id-resolved, so nothing here
 * decodes an action code or a UUID: `context` has five shapes and owner changes
 * store bare ids, and both are settled server-side in `audit_rules.py`.
 *
 * THE ONE RULE THIS COMPONENT EXISTS TO HOLD. There are three different things
 * a "previous value" can be, and they must not look alike:
 *
 *   a real value      -> show it
 *   recorded as empty -> "(empty)"      the field WAS blank before
 *   never recorded    -> "not recorded" nobody captured a before-value
 *
 * Only ~14 of the ~215 audit write sites capture a prior value. Rendering the
 * third case as a blank would tell the reader the field used to be empty, which
 * is a confident falsehood on a screen whose entire purpose is to be trusted.
 */

/** `previous_missing` wins over any value, so the two can never be confused. */
const PreviousValue = ({ value, missing }: { value: string | null; missing: boolean }) => {
  if (missing) {
    return (
      <span
        className="italic text-muted-foreground"
        title="No earlier value was captured for this field."
      >
        not recorded
      </span>
    );
  }
  if (value === null || value === '') {
    return <span className="italic text-muted-foreground">(empty)</span>;
  }
  return <span className="text-muted-foreground line-through decoration-muted-foreground/40">{value}</span>;
};

const CurrentValue = ({ value }: { value: string | null }) => {
  if (value === null || value === '') {
    return <span className="italic text-muted-foreground">(cleared)</span>;
  }
  return <span className="font-medium text-foreground">{value}</span>;
};

const CATEGORY_LABEL: Record<string, string> = {
  field_change: 'Field change',
  lifecycle: 'Lifecycle',
  system: 'System',
};

/** Exported for tests: the row renderer with no network in it. */
export const ChangeRows = ({ entries }: { entries: AuditEntry[] }) => (
  <ul className="divide-y divide-border/60 overflow-hidden rounded-lg border border-border">
    {entries.map((e) => (
      <li key={e.id} className="p-2.5">
        <div className="flex items-start justify-between gap-2">
          <p className="text-sm font-medium text-foreground">{e.action_label}</p>
          <span
            className={cn(
              'shrink-0 rounded-full px-1.5 py-0.5 text-[11px]',
              e.category === 'system'
                ? 'bg-muted text-muted-foreground'
                : 'bg-primary/10 text-primary',
            )}
          >
            {CATEGORY_LABEL[e.category] ?? e.category}
          </span>
        </div>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {e.actor_name ?? 'System'}
          {e.ts ? <> · <span title={e.ts}>{formatDateTime(e.ts)}</span></> : null}
          {/* Child roll-up: a proposal or approval event shown on its parent
              deal has to say which record it actually happened to, or the
              reader cannot tell it apart from an edit to the deal itself. */}
          {e.entity_label && e.changes.length === 0 ? <> · {e.entity_label}</> : null}
        </p>

        {e.changes.length > 0 && (
          <dl className="mt-1.5 space-y-1">
            {e.changes.map((c) => (
              <div key={c.field} className="flex flex-wrap items-baseline gap-x-1.5 text-xs">
                <dt className="text-muted-foreground">{c.field_label}:</dt>
                <dd className="flex flex-wrap items-baseline gap-x-1.5">
                  <PreviousValue value={c.previous} missing={c.previous_missing} />
                  <span aria-hidden className="text-muted-foreground">&rarr;</span>
                  <CurrentValue value={c.current} />
                </dd>
              </div>
            ))}
          </dl>
        )}
      </li>
    ))}
  </ul>
);

export const RecordChangeList = ({
  entityType,
  entityId,
  refreshKey,
  pageSize = 25,
  fill = false,
}: {
  entityType: 'accounts' | 'leads' | 'opportunities' | 'contacts';
  entityId: string;
  /** Same convention as ActivityTimeline — bump to refetch. */
  refreshKey?: number | string;
  pageSize?: number;
  /** Stretch to the container instead of a fixed max height (Lead layout). */
  fill?: boolean;
}) => {
  const [includeSystem, setIncludeSystem] = useState(false);
  // Accumulated older pages. The first page comes from the query itself so it
  // stays cached and refetchable; "load older" appends real server pages —
  // never a client-side slice of an over-fetched array.
  const [older, setOlder] = useState<AuditEntry[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const state = useRemoteData(
    ['audit', 'record', entityType, entityId, includeSystem, refreshKey],
    () => Audit.record({
      entity_type: entityType, entity_id: entityId,
      include_system: includeSystem, limit: pageSize, offset: 0,
    }),
  );

  // A new filter or record invalidates anything already paged in.
  useEffect(() => {
    setOlder([]);
    setLoadError(null);
  }, [includeSystem, entityType, entityId, refreshKey]);

  const firstPage = state.status === 'ok' || state.status === 'partial' ? state.data : null;
  const loaded = (firstPage?.items.length ?? 0) + older.length;
  const total = firstPage?.total ?? 0;

  const loadOlder = useCallback(async () => {
    setLoadingMore(true);
    setLoadError(null);
    try {
      const page = await Audit.record({
        entity_type: entityType, entity_id: entityId,
        include_system: includeSystem, limit: pageSize, offset: loaded,
      });
      setOlder((prev) => [...prev, ...page.items]);
    } catch {
      // Say so rather than leaving a button that silently did nothing.
      setLoadError('Could not load older changes. Try again.');
    } finally {
      setLoadingMore(false);
    }
  }, [entityType, entityId, includeSystem, pageSize, loaded]);

  return (
    <div className={cn('flex flex-col', fill && 'h-full min-h-0')}>
      <div className={cn('flex-1', fill ? 'min-h-0 overflow-y-auto pr-1' : 'max-h-[280px] overflow-y-auto pr-1')}>
        <RemoteBoundary
          state={state}
          loadingRows={3}
          compact
          emptyTitle="No recorded changes"
          emptyMessage={
            includeSystem
              ? 'Nothing has been recorded against this record yet.'
              : 'No edits have been recorded. Changes made by the system are hidden — use the link below to include them.'
          }
        >
          {(data) => <ChangeRows entries={[...data.items, ...older]} />}
        </RemoteBoundary>
      </div>

      {/* Footer is outside the scroll area so it cannot be pushed out of view. */}
      <div className="mt-2 shrink-0 space-y-1.5">
        {loadError && <p className="text-xs text-destructive">{loadError}</p>}

        {firstPage && total > 0 && (
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs text-muted-foreground">
              {loaded >= total
                ? `That’s the full change history — ${total} ${total === 1 ? 'entry' : 'entries'}.`
                : `Showing ${loaded} of ${total} changes.`}
            </p>
            {loaded < total && (
              <button
                type="button"
                onClick={() => void loadOlder()}
                disabled={loadingMore}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent disabled:opacity-50"
              >
                {loadingMore
                  ? <><Loader2 className="h-3 w-3 animate-spin" /> Loading…</>
                  : <><ChevronDown className="h-3 w-3" /> Load older</>}
              </button>
            )}
          </div>
        )}

        {/* Off by default on purpose: CLM status polling alone is ~68% of a
            real deal's audit rows and would bury the handful of human edits.
            Labelled for what the reader SEES — the old wording ("sync &
            automated events") named the mechanism, which means nothing to a
            salesperson looking at their deal. */}
        <button
          type="button"
          onClick={() => setIncludeSystem((v) => !v)}
          aria-pressed={includeSystem}
          title="Changes made by the system rather than a person: contract syncing, AI agent runs and notifications."
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <History className="h-3 w-3" />
          {includeSystem
            ? 'Hide changes made by the system'
            : 'Also show changes made by the system'}
        </button>
      </div>
    </div>
  );
};

export default RecordChangeList;
