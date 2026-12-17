import { useCallback, useEffect, useState } from 'react';
import { History, ChevronDown, Loader2 } from 'lucide-react';

import { Audit, type AuditEntry } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { formatDateTime } from '@/lib/format';
import { cn } from '@/lib/utils';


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
  refreshKey?: number | string;
  pageSize?: number;
  fill?: boolean;
}) => {
  const [includeSystem, setIncludeSystem] = useState(false);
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
