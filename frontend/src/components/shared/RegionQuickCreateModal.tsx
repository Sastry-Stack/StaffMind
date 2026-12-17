import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Regions as RegionsApi } from '@/lib/api/endpoints';
import { queryClient } from '@/lib/queryClient';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { REGION_CURRENCY_OPTIONS, formatCurrencyOption, isRegionCurrency } from '@/lib/currencies';
import { cn } from '@/lib/utils';

const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

export const RegionQuickCreateModal = ({
  open, onClose, onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (region: { id: string; code: string; name: string; default_currency: string }) => void;
}) => {
  const [name, setName] = useState('');
  const [code, setCode] = useState('');
  const [currency, setCurrency] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'name' | 'code' | 'currency'>();

  useEffect(() => {
    if (open) { setName(''); setCode(''); setCurrency(''); }
  }, [open]);

  const submit = async () => {
    const nm = name.trim();
    const c = code.trim().toUpperCase();
    const cur = currency.trim().toUpperCase();
    if (nm.length < 1) return guard.block('name', 'Region name is required.');
    if (!/^[A-Z0-9][A-Z0-9_-]*$/.test(c)) {
      return guard.block('code', 'Code = uppercase letters/digits/-/_ (e.g. "US" or "IN-AS").');
    }
    if (!isRegionCurrency(cur)) {
      return guard.block('currency', 'Pick a default currency for this region.');
    }
    guard.clear();
    setSaving(true);
    try {
      const saved = await RegionsApi.create({ code: c, name: nm, default_currency: cur, is_active: true });
      const id = String((saved as { id?: unknown }).id ?? '');
      queryClient.invalidateQueries({ queryKey: ['regions'] });
      queryClient.invalidateQueries({ queryKey: ['settings', 'regions'] });
      toast.success(`Region "${nm} — ${c}" created`);
      onCreated({ id, code: c, name: nm, default_currency: cur });
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create region'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">New region</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={lbl} htmlFor="rqc-name">Name *</label>
            <input id="rqc-name" value={name} autoFocus onChange={(e) => setName(e.target.value)}
              placeholder="e.g. United States" {...guard.mark('name')}
              className={cn(inp, guard.bad('name'))} />
            <FieldError guard={guard} field="name" />
          </div>
          <div>
            <label className={lbl} htmlFor="rqc-code">Code *</label>
            <input id="rqc-code" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())}
              placeholder="e.g. US or IN-AS" {...guard.mark('code')}
              className={cn(inp, 'font-mono uppercase', guard.bad('code'))} />
            <FieldError guard={guard} field="code" />
          </div>
          <div>
            <label className={lbl} htmlFor="rqc-currency">Default currency *</label>
            <select id="rqc-currency" value={currency}
              onChange={(e) => { setCurrency(e.target.value); guard.clear(); }}
              {...guard.mark('currency')}
              className={cn(inp, guard.bad('currency'))}
              data-testid="select-region-currency">
              <option value="">Select a currency…</option>
              {REGION_CURRENCY_OPTIONS.map((c) => (
                <option key={c.code} value={c.code}>{formatCurrencyOption(c)}</option>
              ))}
            </select>
            <FieldError guard={guard} field="currency" />
          </div>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} disabled={saving} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={submit} disabled={saving || !name.trim() || !code.trim() || !currency.trim()}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {saving ? 'Creating…' : 'Create region'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default RegionQuickCreateModal;
