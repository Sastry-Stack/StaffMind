import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ServiceOfferings as ServiceOfferingsApi } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

/**
 * OfferingQuickCreateModal — the ONE inline "+ New service offering"
 * (code + name). Reused by every "+ New offering" affordance (Opportunity
 * create, etc.); no per-call-site re-implementation (CLAUDE.md rule 12). Saves
 * to the shared Service-Offering catalog (also visible in Settings).
 */
const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

export const OfferingQuickCreateModal = ({
  open, onClose, onCreated,
}: {
  open: boolean;
  onClose: () => void;
  /** Fires with the new offering id (+ code/name) so the caller can select it. */
  onCreated: (offering: { id: string; code: string; name: string }) => void;
}) => {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'code' | 'name'>();

  useEffect(() => {
    if (open) { setCode(''); setName(''); }
  }, [open]);

  const submit = async () => {
    const c = code.trim().toUpperCase();
    const nm = name.trim();
    if (!/^[A-Z0-9][A-Z0-9_-]*$/.test(c)) {
      return guard.block('code', 'Code = uppercase letters/digits/-/_ (e.g. "AI" or "INT-RPA").');
    }
    if (nm.length < 1) return guard.block('name', 'Offering name is required.');
    guard.clear();
    setSaving(true);
    try {
      const saved = await ServiceOfferingsApi.create({ code: c, name: nm, is_active: true });
      const id = String((saved as { id?: unknown }).id ?? '');
      toast.success(`Offering "${c} — ${nm}" created`);
      onCreated({ id, code: c, name: nm });
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create offering'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">New service offering</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={lbl}>Code *</label>
            <input value={code} autoFocus onChange={(e) => setCode(e.target.value.toUpperCase())}
              placeholder="e.g. AI or INT-RPA" {...guard.mark('code')}
              className={cn(inp, 'font-mono uppercase', guard.bad('code'))} />
            <FieldError guard={guard} field="code" />
          </div>
          <div>
            <label className={lbl}>Name *</label>
            <input value={name} onChange={(e) => setName(e.target.value)}
              placeholder="e.g. AI & Automation" {...guard.mark('name')}
              className={cn(inp, guard.bad('name'))} />
            <FieldError guard={guard} field="name" />
          </div>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} disabled={saving} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={submit} disabled={saving || !code.trim() || !name.trim()}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {saving ? 'Creating…' : 'Create offering'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default OfferingQuickCreateModal;
