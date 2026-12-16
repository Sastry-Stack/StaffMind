import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { UserPicker } from '@/components/pickers';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { formatApiError } from '@/lib/api/formatError';
import { cn } from '@/lib/utils';

/**
 * ReassignOwnerModal — the ONE "hand this record to a different owner" dialog.
 *
 * Extracted from Leads.tsx (2026-08-25, UAT "Opportunity Owner Should Be
 * Editable"). It was page-embedded there, so giving the Deal Workspace the same
 * capability meant either a second copy or this — and a second copy is the
 * defect CLAUDE.md rule 12 names: two dialogs drift on the refusal wording, the
 * role filter and the guard, and only one of them gets the next fix.
 *
 * Deliberately dumb about the API: the caller passes `submit`, because lead and
 * opportunity reassignment are different governed endpoints
 * (POST /leads/{id}/reassign, POST /opportunities/{id}/reassign) and this
 * component has no business choosing between them.
 *
 * The ACTOR gate (manager+) is the caller's job too — it decides whether to
 * render the trigger at all, so a rep never opens a dialog whose save is
 * guaranteed to 403. What lives HERE is the TARGET narrowing (`ownerRoles`):
 * the server refuses an owner who cannot work the record, and offering one
 * would be offering a choice that always fails.
 */
export const ReassignOwnerModal = ({
  open,
  onClose,
  onReassigned,
  submit,
  entityLabel,
  recordName,
  currentOwnerName,
  ownerRoles,
}: {
  open: boolean;
  onClose: () => void;
  /** Fires after a successful save so the caller can refresh its own view. */
  onReassigned: (newOwnerUserId: string) => void;
  /** The governed call for THIS entity. Throws on refusal; the message is shown. */
  submit: (newOwnerUserId: string) => Promise<unknown>;
  /** "Lead" / "Deal" — used in the title and the toast. */
  entityLabel: string;
  /** The record's own name, so the dialog says what is being reassigned. */
  recordName?: string | null;
  /** Shown so the user can see what they are changing FROM. */
  currentOwnerName?: string | null;
  /** Roles that may own this record type — OPPORTUNITY_OWNER_ROLES / LEAD_OWNER_ROLES. */
  ownerRoles: readonly string[];
}) => {
  const [newOwner, setNewOwner] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'owner'>();

  useEffect(() => {
    if (open) { setNewOwner(''); guard.clear(); }
    // `guard` is a stable ref-backed helper; re-running on it would loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const save = async () => {
    // The button stays live and answers the click (CLAUDE.md rule 12): a greyed
    // button never says WHICH field is missing, and here there is exactly one.
    if (!newOwner) return guard.block('owner', `Pick who should own this ${entityLabel.toLowerCase()}.`);
    guard.clear();
    setSaving(true);
    try {
      await submit(newOwner);
      toast.success(`${entityLabel} reassigned`);
      onReassigned(newOwner);
      onClose();
    } catch (err) {
      // Server refusals are the interesting case and carry real sentences —
      // a closed record keeps its owner, an owner who cannot work it, a
      // deactivated user. Surface them verbatim rather than a generic failure.
      toast.error(formatApiError(err, `Could not reassign this ${entityLabel.toLowerCase()}`));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">
            Reassign {entityLabel.toLowerCase()}
            {recordName ? <span className="font-normal text-muted-foreground"> — {recordName}</span> : null}
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          {currentOwnerName && (
            <p className="text-xs text-muted-foreground">
              Currently owned by <span className="font-medium text-foreground">{currentOwnerName}</span>.
            </p>
          )}
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground" htmlFor="reassign-owner">
              New owner *
            </label>
            <div {...guard.markGroup('owner')} className={cn(guard.badGroup('owner'))}>
              <UserPicker
                roles={ownerRoles}
                value={newOwner}
                onChange={(id) => { setNewOwner(id); guard.clear(); }}
                clearable={false}
                testid="picker-new-owner"
              />
            </div>
            <FieldError guard={guard} field="owner" />
          </div>
          <p className="text-xs text-muted-foreground">
            The change is recorded in the record&rsquo;s history.
          </p>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={save}
            // `disabled` only for work in flight — never because a value is
            // empty (that is what guard.block answers).
            disabled={saving}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            {saving ? 'Reassigning…' : 'Reassign'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default ReassignOwnerModal;
