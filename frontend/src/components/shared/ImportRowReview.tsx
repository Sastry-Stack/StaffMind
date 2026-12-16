/**
 * ImportRowReview — the rows an import held back, and what you can do with them.
 *
 * ONE implementation, two homes (rule 12): the Settings → Bulk Import panel,
 * and the Import modal's final step. It was page-embedded in BulkImport.tsx
 * until the org asked for it in the modal ("this option should display in the
 * import lead Preview itself, not required to go in bulk import"), and cloning
 * a review table is how two surfaces start disagreeing about what a row means.
 *
 * WHY THERE IS NO ACCEPT ON A LEAD DUPLICATE. Lead subjects are unique
 * ORG-WIDE (`LeadService._assert_subject_unique`) — a harder rule than "this
 * looks like a duplicate". Accepting such a row never imported it; the row went
 * straight to `failed` carrying "a lead named X already exists". The button was
 * an action that could not work, so it is gone rather than greyed out (org
 * decision 2026-08-20: "accept is not required for duplicate, remove that
 * button, only reject is fine for now"). Reject stays, because "yes, we already
 * have this — drop it" is a real decision a human makes.
 *
 * Accounts / contacts / opportunities dedup by SIMILARITY, where a near-match
 * may genuinely be a different company, so their Accept is untouched.
 */
import { AlertTriangle, CheckCircle2, Copy, XCircle } from 'lucide-react';

import type { BulkImportRow, ImportEntityType } from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';

/** Statuses a human can still act on. Anything else is history. */
const ACTIONABLE = new Set(['pending_review', 'duplicate']);

const CHIPS: Record<string, { label: string; cls: string }> = {
  pending_review: { label: 'Needs review', cls: 'bg-warning/10 text-warning border-warning/30' },
  duplicate:      { label: 'Already exists', cls: 'bg-info/10 text-info border-info/30' },
  accepted:       { label: 'Accepted', cls: 'bg-primary/10 text-primary border-primary/30' },
  rejected:       { label: 'Rejected', cls: 'bg-destructive/10 text-destructive border-destructive/30' },
  committed:      { label: 'Imported', cls: 'bg-success/10 text-success border-success/30' },
  failed:         { label: 'Failed', cls: 'bg-destructive/10 text-destructive border-destructive/30' },
};

export const ImportRowStatusChip = ({ status }: { status: string }) => {
  const c = CHIPS[status] ?? { label: status, cls: 'bg-muted text-muted-foreground border-border' };
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium', c.cls)}>
      {status === 'committed' ? <CheckCircle2 className="h-3 w-3" />
        : status === 'duplicate' ? <Copy className="h-3 w-3" />
        : status === 'rejected' || status === 'failed' ? <XCircle className="h-3 w-3" />
        : <AlertTriangle className="h-3 w-3" />}
      {c.label}
    </span>
  );
};

/**
 * True when this row may be ACCEPTED (imported despite dedup).
 *
 * Exported because it is the rule, not a detail of the markup — the tests
 * assert it directly rather than hunting for a button.
 */
export const canAcceptRow = (
  row: Pick<BulkImportRow, 'status'>, entityType: ImportEntityType | undefined,
): boolean => {
  if (!ACTIONABLE.has(row.status)) return false;
  // See the file header: for a lead, accepting a duplicate cannot succeed.
  if (entityType === 'lead' && row.status === 'duplicate') return false;
  return true;
};

export const canRejectRow = (row: Pick<BulkImportRow, 'status'>): boolean =>
  ACTIONABLE.has(row.status);

/** The few fields worth showing inline. The full row lives in the job. */
const summarise = (raw: Record<string, string>): [string, string][] =>
  Object.entries(raw)
    .filter(([, v]) => String(v ?? '').trim())
    .slice(0, 4)
    .map(([k, v]) => [k, String(v).slice(0, 60)]);

export const ImportRowReview = ({
  rows, entityType, onReview, busyRowId, dense = false,
}: {
  rows: BulkImportRow[];
  /** Drives the accept rule — a lead duplicate cannot be forced in. */
  entityType: ImportEntityType | undefined;
  /** Undefined ⇒ read-only. The caller owns the API call and the refresh, so
   *  this component never decides what "reviewed" means. */
  onReview?: (rowId: string, accept: boolean) => void;
  /** Row currently being submitted, so its buttons can disable. */
  busyRowId?: string | null;
  /** Tighter padding for the modal, where vertical space is scarce. */
  dense?: boolean;
}) => {
  if (!rows.length) {
    return (
      <p className="px-3 py-4 text-sm text-muted-foreground">
        Nothing to review — every row was decided.
      </p>
    );
  }
  const pad = dense ? 'px-2.5 py-1.5' : 'px-3 py-2';
  return (
    <div className="overflow-x-auto">
      <table className={cn('w-full text-sm', dense ? 'min-w-[560px]' : 'min-w-[800px]')}>
        <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
          <tr>
            <th className={cn(pad, 'text-left')}>#</th>
            <th className={cn(pad, 'text-left')}>Status</th>
            <th className={cn(pad, 'text-left')}>Data</th>
            {!dense && <th className={cn(pad, 'text-left')}>Dedup</th>}
            {onReview && <th className={cn(pad, 'text-right')}>Actions</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const acceptable = canAcceptRow(r, entityType);
            const rejectable = canRejectRow(r);
            const busy = busyRowId === r.id;
            return (
              <tr key={r.id} className="border-t border-border hover:bg-accent/30">
                <td className={cn(pad, 'align-middle font-mono text-xs')}>{r.row_number}</td>
                <td className={cn(pad, 'align-middle')}>
                  <ImportRowStatusChip status={r.status} />
                </td>
                <td className={cn(pad, 'align-middle')}>
                  <div className="text-xs">
                    {summarise(r.raw_data).map(([k, v]) => (
                      <span key={k} className="mr-3">
                        <span className="text-muted-foreground">{k}:</span> {v}
                      </span>
                    ))}
                  </div>
                  {/* The reason, on the row. This is the whole point of showing
                      rows rather than a count. */}
                  {r.validation_error && (
                    <p className="mt-1 text-xs text-destructive">
                      <AlertTriangle className="mr-1 inline h-3 w-3" />{r.validation_error}
                    </p>
                  )}
                  {r.status === 'duplicate' && !r.validation_error && (
                    <p className="mt-1 text-xs text-muted-foreground">
                      {entityType === 'lead'
                        ? 'A lead with this subject already exists, and lead subjects are unique across the org — it was skipped. To import it as a separate lead, give it a distinct subject and upload again.'
                        : 'This looks like a record you already have, so it was not imported.'}
                    </p>
                  )}
                </td>
                {!dense && (
                  <td className={cn(pad, 'align-middle text-xs')}>
                    {r.matched_entity_id ? (
                      <span>
                        <span className="font-medium">Match</span>
                        {r.dedup_similarity != null && ` · ${Math.round(r.dedup_similarity * 100)}%`}
                      </span>
                    ) : (
                      <span className="text-muted-foreground">No match</span>
                    )}
                  </td>
                )}
                {onReview && (
                  <td className={cn(pad, 'align-middle text-right')}>
                    {(acceptable || rejectable) ? (
                      <div className="inline-flex gap-1">
                        {acceptable && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => onReview(r.id, true)}
                            className="rounded border border-primary/30 bg-primary/10 px-2 py-0.5 text-xs text-primary hover:bg-primary/20 disabled:opacity-40"
                          >
                            Accept
                          </button>
                        )}
                        {rejectable && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => onReview(r.id, false)}
                            className="rounded border border-destructive/30 bg-destructive/10 px-2 py-0.5 text-xs text-destructive hover:bg-destructive/20 disabled:opacity-40"
                          >
                            Reject
                          </button>
                        )}
                      </div>
                    ) : (
                      <span className="text-xs text-muted-foreground">&mdash;</span>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

export default ImportRowReview;
