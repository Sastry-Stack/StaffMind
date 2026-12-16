import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { IndustryTypes as IndustryTypesApi } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

/**
 * IndustryQuickCreateModal — the ONE inline "+ New industry" (name only).
 * Reused by every "+ New industry" affordance (New Account, Edit Account, …);
 * no per-call-site re-implementation (CLAUDE.md rule 12). Saves to the shared
 * Industry Type catalog.
 *
 * UAT fix 2026-08-25: the requirement is explicitly "if the required industry
 * is not available, the user should have an option to add a new Industry
 * Type" — so this modal is the thing that keeps a missing industry from being
 * a dead end.
 */
const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

export const IndustryQuickCreateModal = ({
  open, onClose, onCreated,
}: {
  open: boolean;
  onClose: () => void;
  /** Fires with the new industry so the caller can select it immediately. */
  onCreated: (industry: { id: string; name: string }) => void;
}) => {
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'name'>();

  useEffect(() => {
    if (open) setName('');
  }, [open]);

  const submit = async () => {
    const nm = name.trim();
    if (nm.length < 1) return guard.block('name', 'Industry name is required.');
    guard.clear();
    setSaving(true);
    try {
      const saved = await IndustryTypesApi.create({ name: nm, is_active: true });
      const id = String((saved as { id?: unknown }).id ?? '');
      // The server dedupes case-insensitively and returns the EXISTING row's
      // name on a match, so echo what actually landed rather than what was typed.
      const savedName = String((saved as { name?: unknown }).name ?? nm);
      toast.success(`Industry "${savedName}" created`);
      onCreated({ id, name: savedName });
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create industry'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">New industry type</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={lbl} htmlFor="iqc-name">Name *</label>
            <input id="iqc-name" value={name} autoFocus
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && name.trim()) submit(); }}
              placeholder="e.g. Renewable Energy" {...guard.mark('name')}
              className={cn(inp, guard.bad('name'))} />
            <FieldError guard={guard} field="name" />
            <p className="mt-1 text-xs text-muted-foreground">
              Added to the shared industry list for everyone.
            </p>
          </div>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} disabled={saving}
            className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={submit} disabled={saving || !name.trim()}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {saving ? 'Creating…' : 'Create industry'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default IndustryQuickCreateModal;
