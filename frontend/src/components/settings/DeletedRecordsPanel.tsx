/**
 * Deleted records — the recycle bin, and the surface that makes the product's
 * own promise true.
 *
 * Every delete dialog in this app says "recoverable by an admin; nothing is
 * permanently erased". That was accurate about the DATA (rule 13 soft-deletes
 * everything) but false about the PRODUCT: `bulk_restore` existed on all four
 * services, and nothing listed a deleted record, so recovery meant calling the
 * API by hand. This panel closes that gap.
 *
 * It lives in Settings because it is an administrative screen, not daily flow
 * (CLAUDE.md rule 10). Server-side it is manager+ and Iron-Rule-4 scoped by each
 * entity's own read, so a region-scoped manager sees only their own region.
 *
 * There is no purge button. Rule 13 forbids hard delete — erasing a won
 * opportunity would leave forecast rows and actuals with no parent record.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { RotateCcw, Trash2, XCircle } from 'lucide-react';
import { toast } from 'sonner';

import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { Button } from '@/components/ui/button';
import { Tabs, TabsCount, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { RecycleBin, ADMIN_ONLY_DELETED_ENTITIES,
  type DeletedEntity, type DeletedRecord } from '@/lib/api/endpoints';
import { useAuth } from '@/contexts/AuthContext';
import { isAdmin } from '@/lib/roles';
import { formatApiError } from '@/lib/api/formatError';
import { formatDateTime } from '@/lib/format';
import { useDivision } from '@/lib/division';

// Accounts, contacts and leads exist in BOTH divisions — each actor sees
// their own, because the server filters by division. The other two belong to
// one division each, so the tab that could only ever be empty is not shown:
// `opportunities` is Services', `requirements` is Staffing's.
const ALL_ENTITIES: { key: DeletedEntity; label: string; only?: 'services' | 'staffing' }[] = [
  { key: 'accounts', label: 'Accounts' },
  { key: 'contacts', label: 'Contacts' },
  { key: 'leads', label: 'Leads' },
  { key: 'opportunities', label: 'Opportunities', only: 'services' },
  { key: 'requirements', label: 'Opportunities', only: 'staffing' },
  // Admin-only (ADMIN_ONLY_DELETED_ENTITIES hides it from everyone else).
  { key: 'documents', label: 'Documents' },
];

const PAGE_SIZE = 25;

export const DeletedRecordsPanel = () => {
  const { isStaffing } = useDivision();
  const ENTITIES = useMemo(
    () => ALL_ENTITIES.filter((e) => !e.only || e.only === (isStaffing ? 'staffing' : 'services')),
    [isStaffing],
  );
  const [entity, setEntity] = useState<DeletedEntity>('accounts');
  const [rows, setRows] = useState<DeletedRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<Partial<Record<DeletedEntity, number>>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<DeletedRecord | null>(null);
  // Permanent deletion is a SEPARATE confirm from restore: it is the one action
  // in this system nothing undoes, so it must not share a dialog with a benign one.
  const [purging, setPurging] = useState<DeletedRecord | null>(null);
  const [busy, setBusy] = useState(false);
  const { user } = useAuth();
  // Purge is admin-only (narrower than the manager gate that reaches this panel),
  // mirroring PURGE_ROLES. The server is the real gate.
  const canPurge = isAdmin(user?.role);

  const load = useCallback(async (which: DeletedEntity) => {
    setLoading(true);
    setError(null);
    try {
      const [page, c] = await Promise.all([
        RecycleBin.list(which, { limit: PAGE_SIZE }),
        RecycleBin.counts(),
      ]);
      setRows(page.items ?? []);
      setTotal(page.total ?? 0);
      setCounts(c.counts ?? {});
    } catch (err) {
      // An admin screen that fails silently is worse than one that says so:
      // "no deleted records" and "the request failed" must not look identical.
      setError(formatApiError(err, 'Could not load deleted records'));
      setRows([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(entity); }, [entity, load]);

  const restore = async (row: DeletedRecord) => {
    setBusy(true);
    try {
      await RecycleBin.restore(row.entity, row.id);
      toast.success(`Restored — “${row.label}” is back in the list`);
      setPending(null);
      await load(entity);
    } catch (err) {
      toast.error(formatApiError(err, 'Restore failed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-base font-semibold text-foreground">Deleted records</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Deleting a business record hides it — it is never erased. Restore one here
          and it returns to every list, board and report. Scoped to what you can
          normally see, so another region’s records are not listed.
        </p>
      </div>

      <Tabs value={entity} onValueChange={(v) => setEntity(v as DeletedEntity)}>
        <TabsList>
          {/* An admin-only tab is hidden for everyone else — and the test for
              "everyone else" is the SERVER's own counts payload, which omits
              those keys for a non-admin. Re-deciding the rule here from the
              role would be a second copy of it (rule 12), free to drift. */}
          {ENTITIES.filter(
            (e) => !ADMIN_ONLY_DELETED_ENTITIES.includes(e.key)
              || Object.prototype.hasOwnProperty.call(counts, e.key),
          ).map((e) => (
            <TabsTrigger key={e.key} value={e.key} data-testid={`deleted-tab-${e.key}`}>
              {e.label}
              {/* A count on the tab so an admin can see WHERE the deleted things
                  are without clicking each tab in turn. */}
              {counts[e.key] ? <TabsCount>{counts[e.key]}</TabsCount> : null}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {error && (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive">
          {error}
        </div>
      )}

      {loading ? (
        <p className="py-6 text-sm text-muted-foreground">Loading…</p>
      ) : rows.length === 0 && !error ? (
        // Honest empty state, naming the entity so it cannot be mistaken for a
        // wrong-tab or a failed load.
        <div className="flex items-center gap-2 rounded-md border border-border bg-muted/30 p-4 text-sm text-muted-foreground">
          <Trash2 className="h-4 w-4 shrink-0" />
          <span>
            No deleted {ENTITIES.find((e) => e.key === entity)?.label.toLowerCase()}.
            Nothing to restore.
          </span>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-xs uppercase text-muted-foreground">
              <tr>
                <th className="px-3 py-2 text-left font-medium">Record</th>
                {/* Documents only. Two deals can each hold a "SOW.pdf", so the
                    filename alone leaves an admin with no safe answer but
                    "leave it alone" — which makes the tab useless. */}
                {entity === 'documents' && (
                  <th className="px-3 py-2 text-left font-medium">On</th>
                )}
                <th className="px-3 py-2 text-left font-medium">Deleted by</th>
                <th className="px-3 py-2 text-left font-medium">Deleted</th>
                {/* Centred, and the buttons below are centred with it — a header
                    right-aligned over a two-button group reads as belonging to
                    neither button. */}
                <th className="px-3 py-2 text-center font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.entity}:${r.id}`} className="border-t border-border">
                  <td className="px-3 py-2 font-medium text-foreground">{r.label}</td>
                  {entity === 'documents' && (
                    <td className="px-3 py-2 text-muted-foreground">
                      {r.parent_label || '—'}
                      {r.parent_entity_type ? (
                        <span className="ml-1 text-xs capitalize opacity-70">
                          ({r.parent_entity_type})
                        </span>
                      ) : null}
                    </td>
                  )}
                  {/* Honest dash when the deleter cannot be resolved (row predates
                      deleted_by, or that user was removed) — never a placeholder
                      name. */}
                  <td className="px-3 py-2 text-muted-foreground">
                    {r.deleted_by_name || '—'}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {r.deleted_at ? formatDateTime(r.deleted_at) : '—'}
                  </td>
                  <td className="px-3 py-2 text-center">
                    <div className="flex items-center justify-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setPending(r)}
                        aria-label={`Restore ${r.label}`}
                      >
                        <RotateCcw className="mr-2 h-4 w-4" />
                        Restore
                      </Button>
                      {canPurge && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setPurging(r)}
                          aria-label={`Delete ${r.label} permanently`}
                          className="border-destructive/40 text-destructive hover:bg-destructive/10"
                        >
                          <XCircle className="mr-2 h-4 w-4" />
                          Delete permanently
                        </Button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > rows.length && (
        // No silent cap: say what is not on screen rather than implying the list
        // is complete (the export/list discipline elsewhere in this codebase).
        <p className="text-xs text-muted-foreground">
          Showing the {rows.length} most recently deleted of {total}.
        </p>
      )}

      {/* Permanent deletion — its own confirm, deliberately not sharing the
          restore dialog. Everything else in this product is recoverable; this is
          the single place that is not, so the wording says so plainly instead of
          reusing a generic "are you sure". */}
      <ConfirmActionDialog
        open={!!purging}
        onClose={() => setPurging(null)}
        tone="danger"
        title="Permanently delete this record?"
        confirmLabel={busy ? 'Deleting…' : 'Delete permanently'}
        message={
          <>
            <span className="block">
              <span className="font-medium text-foreground">{purging?.label}</span>{' '}
              will be erased from the database. This cannot be undone — it will not
              return to this list, and it cannot be restored.
            </span>
            <span className="mt-2 block text-muted-foreground">
              Records that belong to it (proposals, activities, forecast rows) go with
              it. The audit history of what happened to it is kept.
            </span>
            <span className="mt-2 block text-muted-foreground">
              Refused if realized revenue is recorded against it, or — for an account —
              while contacts or opportunities still reference it.
            </span>
          </>
        }
        onConfirm={async () => {
          if (!purging) return;
          setBusy(true);
          try {
            await RecycleBin.purge(purging.entity, purging.id);
            toast.success(`Permanently deleted “${purging.label}”`);
            setPurging(null);
            await load(entity);
          } catch (err) {
            toast.error(formatApiError(err, 'Permanent delete failed'));
          } finally {
            setBusy(false);
          }
        }}
      />

      {/* The ONE shared confirm dialog (rule 12), not a bespoke modal. */}
      <ConfirmActionDialog
        open={!!pending}
        onClose={() => setPending(null)}
        onConfirm={() => pending && restore(pending)}
        title="Restore this record?"
        message={
          <>
            <span className="font-medium text-foreground">{pending?.label}</span>{' '}
            returns to every list, board and report it appeared in before it was
            deleted.
          </>
        }
        confirmLabel={busy ? 'Restoring…' : 'Restore'}
      />
    </div>
  );
};

export default DeletedRecordsPanel;
