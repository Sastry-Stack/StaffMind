import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Goals as GoalsApi, type RemoteRecord } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

/**
 * GoalQuickCreateModal — the ONE "+ New goal" create/edit surface.
 *
 * A Goal (`GoalAspiration`) is an ACCOUNT-level aspiration ("grow Acme to
 * $2M ARR in FY2026"), not a per-opportunity target — opportunities are
 * TAGGED onto it (many deals can roll up into the same goal), they never
 * create one. So the only place a goal is created OR edited is here, from
 * the account it belongs to (or a goal row anywhere that links back to one)
 * — DealGoalsCard only tags/untags existing goals (rule 12 — one
 * create/edit surface, reused, not re-implemented per call site).
 *
 * Pass `goal` to open in EDIT mode: pre-fills every field and PATCHes
 * instead of POSTing. Tagging/rollup are untouched by an edit — the account
 * a goal belongs to isn't editable here (that would silently re-scope every
 * opportunity already tagged to it).
 */
const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

export type GoalLike = {
  id: string;
  name: string;
  fiscal_year: number;
  target_tcv: number | null;
  target_currency: string;
  status: string;
};

export const toGoalLike = (r: RemoteRecord): GoalLike => ({
  id: String(r.id ?? ''),
  name: String(r.name ?? '—'),
  fiscal_year: typeof r.fiscal_year === 'number' ? r.fiscal_year : new Date().getFullYear(),
  target_tcv: r.target_tcv !== undefined && r.target_tcv !== null ? Number(r.target_tcv) : null,
  target_currency: typeof r.target_currency === 'string' ? r.target_currency : 'USD',
  status: typeof r.status === 'string' ? r.status : 'active',
});

export const GoalQuickCreateModal = ({
  open, onClose, onCreated, onUpdated, accountId, accountName, goal,
}: {
  open: boolean;
  onClose: () => void;
  /** Fires with the fresh goal (already adapted) so the caller can list it. */
  onCreated?: (goal: GoalLike) => void;
  /** Fires with the updated goal when editing. Falls back to onCreated if
   *  omitted — most callers just want to know "something changed, refetch". */
  onUpdated?: (goal: GoalLike) => void;
  accountId: string;
  accountName?: string;
  /** Present ⇒ edit mode. */
  goal?: GoalLike | null;
}) => {
  const isEdit = !!goal;
  const [name, setName] = useState('');
  const [fiscalYear, setFiscalYear] = useState(String(new Date().getFullYear()));
  const [targetTcv, setTargetTcv] = useState('');
  const [targetCurrency, setTargetCurrency] = useState('USD');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'name' | 'fiscalYear' | 'currency'>();

  useEffect(() => {
    if (open) {
      setName(goal?.name ?? '');
      setFiscalYear(String(goal?.fiscal_year ?? new Date().getFullYear()));
      setTargetTcv(goal?.target_tcv != null ? String(goal.target_tcv) : '');
      setTargetCurrency(goal?.target_currency ?? 'USD');
      guard.clear();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, goal?.id]);

  const submit = async () => {
    const nm = name.trim();
    if (nm.length < 2) return guard.block('name', 'Goal name must be at least 2 characters.');
    const fy = Number(fiscalYear);
    if (!Number.isInteger(fy) || fy < 2020 || fy > 2100) return guard.block('fiscalYear', 'Enter a valid fiscal year.');
    const cur = targetCurrency.trim().toUpperCase();
    if (cur.length !== 3) return guard.block('currency', 'Currency must be a 3-letter code, e.g. USD.');
    guard.clear();
    setSaving(true);
    try {
      if (isEdit && goal) {
        const updated = toGoalLike(await GoalsApi.update(goal.id, {
          name: nm,
          target_currency: cur,
          fiscal_year: fy,
          target_tcv: targetTcv.trim() ? Number(targetTcv) : null,
          clear_target_tcv: !targetTcv.trim(),
        }) as RemoteRecord);
        toast.success(`Goal "${updated.name}" updated`);
        (onUpdated ?? onCreated)?.(updated);
      } else {
        const created = toGoalLike(await GoalsApi.create({
          account_id: accountId,
          name: nm,
          target_currency: cur,
          fiscal_year: fy,
          target_tcv: targetTcv.trim() ? Number(targetTcv) : null,
        }) as RemoteRecord);
        toast.success(`Goal "${created.name}" created`);
        onCreated?.(created);
      }
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, isEdit ? 'Failed to update goal' : 'Failed to create goal'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">
            {isEdit ? 'Edit goal' : 'New goal'}{accountName ? ` — ${accountName}` : ''}
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={lbl}>Goal name *</label>
            <input value={name} autoFocus onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Grow to $2M ARR" {...guard.mark('name')}
              className={cn(inp, guard.bad('name'))} />
            <FieldError guard={guard} field="name" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={lbl}>Fiscal year *</label>
              <input type="number" value={fiscalYear} onChange={(e) => setFiscalYear(e.target.value)}
                {...guard.mark('fiscalYear')} className={cn(inp, guard.bad('fiscalYear'))} />
              <FieldError guard={guard} field="fiscalYear" />
            </div>
            <div>
              <label className={lbl}>Currency *</label>
              <input value={targetCurrency} maxLength={3}
                onChange={(e) => setTargetCurrency(e.target.value.toUpperCase())}
                {...guard.mark('currency')} className={cn(inp, 'uppercase', guard.bad('currency'))} />
              <FieldError guard={guard} field="currency" />
            </div>
          </div>
          <div>
            <label className={lbl}>Target TCV (optional)</label>
            <input type="number" min="0" value={targetTcv} onChange={(e) => setTargetTcv(e.target.value)}
              placeholder="e.g. 2000000" className={inp} />
          </div>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} disabled={saving} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={submit} disabled={saving || !name.trim()}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {isEdit ? (saving ? 'Saving…' : 'Save changes') : (saving ? 'Creating…' : 'Create goal')}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default GoalQuickCreateModal;
