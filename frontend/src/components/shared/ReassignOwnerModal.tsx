import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { UserPicker } from '@/components/pickers';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { formatApiError } from '@/lib/api/formatError';
import { cn } from '@/lib/utils';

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
  onReassigned: (newOwnerUserId: string) => void;
  submit: (newOwnerUserId: string) => Promise<unknown>;
  entityLabel: string;
  recordName?: string | null;
  currentOwnerName?: string | null;
  ownerRoles: readonly string[];
}) => {
  const [newOwner, setNewOwner] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'owner'>();

  useEffect(() => {
    if (open) { setNewOwner(''); guard.clear(); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const save = async () => {
    if (!newOwner) return guard.block('owner', `Pick who should own this ${entityLabel.toLowerCase()}.`);
    guard.clear();
    setSaving(true);
    try {
      await submit(newOwner);
      toast.success(`${entityLabel} reassigned`);
      onReassigned(newOwner);
      onClose();
    } catch (err) {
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
