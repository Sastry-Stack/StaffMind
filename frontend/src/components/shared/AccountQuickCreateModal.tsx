import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { RegionPicker } from '@/components/pickers';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { useAuth } from '@/contexts/AuthContext';
import { canAddRegion } from '@/lib/roles';
import { AccountDedupWarning, useAccountDedup } from '@/components/shared/AccountDedupWarning';
import { Accounts as AccountsApi } from '@/lib/api/endpoints';
import { toAccount, type AccountLike } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

/**
 * AccountQuickCreateModal — the ONE inline "+ New account" (name + region).
 *
 * Every "+ New account" affordance (Opportunity create, Leads, etc.) reuses
 * this; there is no per-call-site re-implementation (CLAUDE.md rule 12). The
 * full, rich account form lives on the Accounts page — this is the light
 * inline path so a create flow never has to leave the screen.
 *
 * shadcn Dialog (rule 10) — later-mounted Dialogs render on top, so this
 * stacks correctly above any dialog/wizard it's opened from.
 */
const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

export const AccountQuickCreateModal = ({
  open, onClose, onCreated, defaultRegionId = '', initialName = '',
}: {
  open: boolean;
  onClose: () => void;
  /** Fires with the fresh account (already adapted) so the caller can select it. */
  onCreated: (account: AccountLike) => void;
  defaultRegionId?: string;
  /** The name to start from (a followed company: Add as an account). Read when
   *  the modal opens; the person can still change it before saving. */
  initialName?: string;
}) => {
  const { user } = useAuth();
  const [name, setName] = useState('');
  const [regionId, setRegionId] = useState(defaultRegionId);
  const [saving, setSaving] = useState(false);
  // Inline region create. This modal was the ONE place that picked a region
  // without offering to add one -- every other region picker in the product
  // does (AccountEditDrawer, EditDealDrawer, OpportunityCreateWizard, Accounts,
  // Leads x2). Since this is the shared modal behind every inline
  // "+ New account", a rep who needed a region that did not exist yet had to
  // abandon the account they were half-way through creating, go to Settings,
  // and start again. Same role gate as everywhere else: `canAddRegion` mirrors
  // REGION_CREATE_ROLES, which is CATALOG_CREATE_ROLES minus the
  // region-scoped roles -- whoever can USE a new region can create one.
  const [showNewRegion, setShowNewRegion] = useState(false);
  const [regionReloadKey, setRegionReloadKey] = useState(0);
  const guard = useFieldGuard<'name' | 'region'>();
  // Advisory near-match check while typing (the server still 409s exact dupes).
  const dupes = useAccountDedup(name, open);

  useEffect(() => {
    if (open) { setName(initialName); setRegionId(defaultRegionId); setShowNewRegion(false); }
    // Reset on open only; `initialName` is read at that moment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, defaultRegionId]);

  const submit = async () => {
    const nm = name.trim();
    if (nm.length < 1) return guard.block('name', 'Account name is required.');
    if (!regionId) return guard.block('region', 'Pick a region for the new account.');
    guard.clear();
    setSaving(true);
    try {
      const acct = toAccount(await AccountsApi.create({ name: nm, region_id: regionId }) as Record<string, unknown>);
      toast.success(`Account "${acct.name}" created`);
      onCreated(acct);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create account'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">New account</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={lbl}>Account name *</label>
            <input value={name} autoFocus onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Acme Inc." {...guard.mark('name')}
              className={cn(inp, guard.bad('name'))} />
            <FieldError guard={guard} field="name" />
          </div>
          <AccountDedupWarning candidates={dupes} />
          <div>
            <label className={lbl}>Region *</label>
            <div {...guard.markGroup('region')} className={cn(guard.badGroup('region'))}>
              <RegionPicker value={regionId} reloadKey={regionReloadKey}
                onChange={(id) => setRegionId(id)}
                onAddNew={canAddRegion(user?.role) ? () => setShowNewRegion(true) : undefined} />
            </div>
            <FieldError guard={guard} field="region" />
          </div>
          <p className="text-xs text-muted-foreground">Add website, phone, address and more from the account's page later.</p>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} disabled={saving} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={submit} disabled={saving || !name.trim() || !regionId}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {saving ? 'Creating…' : 'Create account'}
          </button>
        </div>
      </DialogContent>
      {/* Mounted after this Dialog's content, so it renders on top of it -- the
          same stacking this component's own docstring relies on. */}
      <RegionQuickCreateModal
        open={showNewRegion}
        onClose={() => setShowNewRegion(false)}
        onCreated={(r) => { setRegionReloadKey((k) => k + 1); setRegionId(r.id); }}
      />
    </Dialog>
  );
};

export default AccountQuickCreateModal;
