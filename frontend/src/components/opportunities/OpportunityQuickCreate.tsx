import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Sparkles } from 'lucide-react';

import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter,
} from '@/components/ui/dialog';
import { AccountPicker, ServiceOfferingPicker, ContactPicker } from '@/components/pickers';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { OfferingQuickCreateModal } from '@/components/shared/OfferingQuickCreateModal';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import {
  Opportunities as OpportunitiesApi,
  Accounts as AccountsApi,
} from '@/lib/api/endpoints';
import { toOpportunity, toAccount } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { DateField } from '@/components/shared/DateField';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import type { Opportunity } from '@/lib/types';

/**
 * OpportunityQuickCreate — the one-screen "easy" create (D365/SFDC Quick Create).
 * Name + account + offering + value/close; region smart-defaulted from the
 * account, stage=Qualifying, probability=20%. Inline "+New" reuses the SHARED
 * account/offering quick-create modals (CLAUDE.md rule 12 — no parallels); the
 * "guided setup" link opens the full wizard.
 */
const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

// No pre-filled default (UAT 2026-08-26). This field used to open at +90 days,
// which made it mandatory in name only: the rep never chose the date, so a
// machine guess went straight into a real forecast period — the exact thing the
// field exists to prevent. An empty field that refuses is more honest than a
// filled one that is wrong, and it matches the guided wizard, which never
// pre-filled.

export const OpportunityQuickCreate = ({
  open, onClose, onCreated, onGuided,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (opp: Opportunity) => void;
  /** Opens the full guided wizard (every field). */
  onGuided: () => void;
}) => {
  const [name, setName] = useState('');
  const [accountId, setAccountId] = useState('');
  const [regionId, setRegionId] = useState('');
  const [regionName, setRegionName] = useState('');
  const [offeringId, setOfferingId] = useState('');
  const [primaryContactId, setPrimaryContactId] = useState('');
  const [value, setValue] = useState('');
  const [currency, setCurrency] = useState('USD');
  const [expectedClose, setExpectedClose] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'name' | 'account' | 'offering' | 'expectedClose'>();
  const [acctReloadKey, setAcctReloadKey] = useState(0);
  const [offReloadKey, setOffReloadKey] = useState(0);
  const [showNewAcct, setShowNewAcct] = useState(false);
  const [showNewOff, setShowNewOff] = useState(false);
  const [showNewContact, setShowNewContact] = useState(false);
  const [contactReloadKey, setContactReloadKey] = useState(0);

  useEffect(() => {
    if (open) {
      setName(''); setAccountId(''); setRegionId(''); setRegionName('');
      setOfferingId(''); setPrimaryContactId(''); setValue(''); setCurrency('USD');
      setExpectedClose('');
    }
  }, [open]);

  // Smart default: the opportunity's region is the account's region.
  const applyAccountRegion = (regId: string, regNm: string) => {
    setRegionId(regId); setRegionName(regNm);
  };
  const selectAccount = async (id: string) => {
    setAccountId(id);
    setPrimaryContactId('');
    setRegionId(''); setRegionName('');
    if (!id) return;
    try {
      const acct = toAccount(await AccountsApi.get(id) as Record<string, unknown>);
      applyAccountRegion(acct.regionId ?? '', acct.region ?? '');
    } catch {
      // Non-fatal — guided setup lets them set a region explicitly.
    }
  };

  const handleCreate = async () => {
    // One field at a time, named where it lives — "name, account, offering and
    // close date are required" left the user to work out which one was empty.
    if (name.trim().length < 2) return guard.block('name', 'Give the opportunity a name (min 2 characters).');
    if (!accountId) return guard.block('account', 'Pick the account this opportunity belongs to.');
    if (!offeringId) return guard.block('offering', 'Pick what we are selling.');
    if (!expectedClose) return guard.block('expectedClose', 'Set the expected close date.');
    // Region rides in from the account; if it never arrived, say so where the
    // account is chosen rather than pointing at a field that isn't rendered.
    if (!regionId) return guard.block('account', "This account has no region — set one on the account first.");
    guard.clear();
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        name: name.trim(),
        account_id: accountId,
        service_offering_id: offeringId,
        region_id: regionId,
        tcv_currency: currency || 'USD',
        probability_pct: 20,
        expected_close_date: expectedClose,
      };
      // Capture-audit 2026-07-10: a blank value means "no estimate yet" —
      // OMIT tcv_amount (nullable server-side) instead of manufacturing $0,
      // which polluted pipeline math with fake zero-value deals.
      if (value.trim()) body.tcv_amount = Number(value);
      if (primaryContactId) body.primary_contact_id = primaryContactId;
      const saved = await OpportunitiesApi.create(body);
      onCreated(toOpportunity(saved as Record<string, unknown>));
      toast.success('Opportunity created');
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create opportunity'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
        {/* Capped height + a scrolling BODY (not a scrolling dialog) so the
            title and the action row stay pinned. That matters more than usual
            here: the Create button now answers an incomplete form with a
            refusal, so it must never be the thing that scrolled off screen.
            max-w-lg was too narrow for seven fields plus the 3-column row. */}
        <DialogContent className="flex max-h-[88vh] w-full flex-col gap-0 p-0 sm:max-w-2xl">
          <DialogHeader className="shrink-0 border-b border-border px-6 py-4">
            <DialogTitle>New opportunity</DialogTitle>
          </DialogHeader>

          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 py-4">
            <div>
              <label className={lbl}>Name *</label>
              <input value={name} onChange={(e) => setName(e.target.value)} autoFocus
                placeholder="e.g. Acme — data platform expansion"
                {...guard.mark('name')} className={cn(inp, guard.bad('name'))} />
              <FieldError guard={guard} field="name" />
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label className="text-xs font-medium text-muted-foreground">Account *</label>
                <button type="button" onClick={() => setShowNewAcct(true)}
                  className="text-xs font-medium text-primary hover:underline">+ New account</button>
              </div>
              <div {...guard.markGroup('account')} className={cn(guard.badGroup('account'))}>
                <AccountPicker value={accountId} reloadKey={acctReloadKey} onChange={(id) => { void selectAccount(id); }} />
              </div>
              <FieldError guard={guard} field="account" />
              {regionName && (
                <p className="mt-1 text-xs text-muted-foreground">Region <span className="font-medium text-foreground">{regionName}</span> — from the account.</p>
              )}
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label className="text-xs font-medium text-muted-foreground">What are we selling? *</label>
                <button type="button" onClick={() => setShowNewOff(true)}
                  className="text-xs font-medium text-primary hover:underline">+ New offering</button>
              </div>
              <div {...guard.markGroup('offering')} className={cn(guard.badGroup('offering'))}>
                <ServiceOfferingPicker value={offeringId} reloadKey={offReloadKey}
                  onChange={(id) => setOfferingId(id)} onAddNew={() => setShowNewOff(true)} />
              </div>
              <FieldError guard={guard} field="offering" />
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label className="text-xs font-medium text-muted-foreground">Primary contact (optional)</label>
                {accountId && (
                  <button type="button" onClick={() => setShowNewContact(true)}
                    className="text-xs font-medium text-primary hover:underline">+ New contact</button>
                )}
              </div>
              <ContactPicker accountId={accountId || null} value={primaryContactId}
                reloadKey={contactReloadKey}
                onChange={(id) => setPrimaryContactId(id)}
                onAddNew={accountId ? () => setShowNewContact(true) : undefined} />
            </div>

            <div className="grid grid-cols-3 gap-3">
              <div className="col-span-2">
                <label className={lbl}>Est. value</label>
                <input type="number" min={0} value={value} onChange={(e) => setValue(e.target.value)}
                  placeholder="e.g. 250000" className={inp} />
              </div>
              <div>
                <label className={lbl}>Currency</label>
                <input value={currency} maxLength={3} onChange={(e) => setCurrency(e.target.value.toUpperCase())}
                  className={`${inp} font-mono uppercase`} />
              </div>
            </div>

            <div>
              <label className={lbl}>Expected close *</label>
              {/* Shared DateField, not <input type="date">: the native popup is
                  drawn by the browser, so it could match neither the theme nor
                  the viewport and opened off the bottom of the screen. */}
              <DateField
                value={expectedClose}
                onChange={setExpectedClose}
                disablePast
                guard={guard}
                field="expectedClose"
                data-testid="quick-create-close-date"
              />
              {/* Required because the forecast filters on this date being
                  inside the fiscal year — a dateless deal counts for nothing
                  (target_forecast_service). Say so, so the * isn't arbitrary. */}
              <p className="mt-1 text-xs text-muted-foreground">
                This date is what places the deal in a forecast period; without
                it the deal is excluded from the forecast.
              </p>
            </div>

            <p className="pt-1 text-xs text-muted-foreground">
              Stage starts at <span className="font-medium text-foreground">Qualifying</span>.{' '}
              <button type="button" onClick={() => { onClose(); onGuided(); }} className="text-primary hover:underline">
                Use guided setup
              </button>{' '}for every field.
            </p>
          </div>

          <DialogFooter className="shrink-0 gap-2 border-t border-border px-6 py-4">
            <button onClick={onClose} disabled={saving}
              className="flex-1 rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-accent disabled:opacity-50">
              Cancel
            </button>
            {/* `disabled` is for work IN FLIGHT only (double-submit), never for
                an empty required field: a grey button refuses silently and never
                says WHICH of five fields is the problem — and it made every
                guard.block above unreachable. Let the click land; handleCreate
                answers it by name. */}
            <button onClick={handleCreate} disabled={saving}
              data-testid="quick-create-opportunity"
              className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 disabled:cursor-not-allowed">
              <Sparkles className="h-4 w-4" /> {saving ? 'Creating…' : 'Create opportunity'}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Inline creates — the SHARED components, not bespoke re-implementations. */}
      <AccountQuickCreateModal
        open={showNewAcct}
        defaultRegionId={regionId}
        onClose={() => setShowNewAcct(false)}
        onCreated={(acct) => {
          setAcctReloadKey((k) => k + 1);
          setAccountId(acct.id);
          applyAccountRegion(acct.regionId ?? '', acct.region ?? '');
        }}
      />
      <OfferingQuickCreateModal
        open={showNewOff}
        onClose={() => setShowNewOff(false)}
        onCreated={(off) => { setOffReloadKey((k) => k + 1); setOfferingId(off.id); }}
      />
      <ContactQuickCreateModal
        open={showNewContact}
        accountId={accountId}
        onClose={() => setShowNewContact(false)}
        onCreated={(c) => { setContactReloadKey((k) => k + 1); setPrimaryContactId(c.id); }}
      />
    </>
  );
};

export default OpportunityQuickCreate;
