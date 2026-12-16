/**
 * BulkDeleteAction — the ONE reusable bulk soft-delete control for grid
 * selections (CLAUDE.md rule 12). Parameterized by the entity's own
 * bulk-delete / bulk-restore API fns + a noun, so every grid shares one
 * implementation. Soft-delete is recoverable (rule 13), so a successful
 * delete raises an Undo toast that calls the restore endpoint with the same
 * ids — the recoverability path the user actually sees.
 *
 * Callers pass `disabled` when the current role can't delete (the button
 * simply doesn't render); the server enforces the real gate regardless.
 *
 * `entityKey` (e.g. "opportunities") invalidates every cached query for
 * this entity, not just the grid's own — found live: the grid's `refetch`
 * only refetches its own ['<entity>','grid',...] query, so the page-level
 * ['<entity>','list'] query that drives the header count / filter chips /
 * Board view went stale (and could show a soft-deleted row) until a full
 * reload. invalidateQueries matches by key prefix, so [entityKey] catches
 * both.
 */
import { useState } from 'react';
import { Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { formatApiError } from '@/lib/api/formatError';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';

export const BulkDeleteAction = ({
  keys, clear, refetch, noun, entityKey, del, restore, disabled = false,
}: {
  keys: string[];
  clear: () => void;
  refetch: () => void;
  /** Singular noun, e.g. "account" — pluralized with a trailing s. */
  noun: string;
  /** Query-key prefix for this entity, e.g. "opportunities". */
  entityKey: string;
  del: (ids: string[]) => Promise<{ affected: number }>;
  restore: (ids: string[]) => Promise<{ affected: number }>;
  disabled?: boolean;
}) => {
  const [open, setOpen] = useState(false);
  const invalidateAll = useInvalidateEntity(entityKey);
  if (disabled || keys.length === 0) return null;

  const plural = (n: number) => `${n} ${noun}${n === 1 ? '' : 's'}`;

  const run = async () => {
    const ids = [...keys];
    try {
      const { affected } = await del(ids);
      toast.success(`Deleted ${plural(affected)} (recoverable)`, {
        action: {
          label: 'Undo',
          onClick: async () => {
            try {
              await restore(ids);
              refetch();
              invalidateAll();
              toast.success(`Restored ${plural(ids.length)}`);
            }
            catch (err) { toast.error(formatApiError(err, 'Restore failed')); }
          },
        },
      });
      clear();
      refetch();
      invalidateAll();
    } catch (err) {
      toast.error(formatApiError(err, 'Bulk delete failed'));
    }
  };

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-1.5 text-sm font-medium text-destructive hover:bg-destructive/20"
      >
        <Trash2 className="h-3.5 w-3.5" /> Delete
      </button>
      <ConfirmActionDialog
        open={open}
        onClose={() => setOpen(false)}
        onConfirm={run}
        title={`Delete ${plural(keys.length)}?`}
        message="Soft-delete — recoverable via Undo, and it never touches revenue or audit history."
        confirmLabel="Delete"
        tone="danger"
      />
    </>
  );
};

export default BulkDeleteAction;
