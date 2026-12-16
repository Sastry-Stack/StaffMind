/**
 * AccountEditDrawer — THE Edit Account surface, extracted from the Account
 * record page's inline modal (pages/Accounts.tsx) so the record page AND
 * the Accounts grid's row-actions share ONE edit implementation (CLAUDE.md
 * rule 12 — no parallel implementations). Also closes one instance of the
 * rule-10 hand-rolled-overlay debt (the old modal was a `motion.div` at
 * z-[60], not the shadcn Sheet primitive).
 *
 * Unlike EditDealDrawer (which receives an already-loaded Opportunity),
 * this drawer takes only an `accountId` and fetches the full record itself
 * on open — the grid's row only carries a handful of summary columns, not
 * every editable field (address, ownership, parent account, etc.).
 *
 * Behavior preserved exactly from the page-embedded modal:
 *  - Builds a minimal PATCH /accounts/{id} body — only fields the user
 *    actually changed — so a no-op save never re-runs the dedup check.
 *  - Renames re-run the server-side dedup exact-match and 409 on collision.
 */
import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { Loader2, Pencil } from 'lucide-react';
import {
  Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle,
} from '@/components/ui/sheet';
import {
  RegionPicker, AccountPicker, ContactPicker, CountryPicker, IndustryTypePicker,
} from '@/components/pickers';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { IndustryQuickCreateModal } from '@/components/shared/IndustryQuickCreateModal';
import { useAuth } from '@/contexts/AuthContext';
import { canAddRegion } from '@/lib/roles';
import { Accounts as AccountsApi } from '@/lib/api/endpoints';
import { toAccount, type AccountLike } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';

type Draft = {
  name: string;
  domain: string;
  country: string;
  // UAT fix 2026-08-25: was a free-text `industry`; now the catalog FK.
  industryTypeId: string;
  regionId: string;
  website: string;
  phone: string;
  ownership: string;
  employeeCount: string;
  annualRevenue: string;
  revenueBand: string;
  addressStreet1: string;
  addressStreet2: string;
  addressCity: string;
  addressState: string;
  addressPostalCode: string;
  description: string;
  parentAccountId: string;
  primaryContactId: string;
};

const draftFrom = (a: AccountLike): Draft => ({
  name: a.name ?? '',
  domain: a.domain ?? '',
  country: a.country ?? '',
  industryTypeId: a.industryTypeId ?? '',
  regionId: a.regionId ?? '',
  website: a.website ?? '',
  phone: a.phone ?? '',
  ownership: a.ownership ?? '',
  employeeCount: a.employeeCount != null ? String(a.employeeCount) : '',
  annualRevenue: a.annualRevenue != null ? String(a.annualRevenue) : '',
  revenueBand: a.revenueBand ?? '',
  addressStreet1: a.addressStreet1 ?? '',
  addressStreet2: a.addressStreet2 ?? '',
  addressCity: a.addressCity ?? '',
  addressState: a.addressState ?? '',
  addressPostalCode: a.addressPostalCode ?? '',
  description: a.description ?? '',
  parentAccountId: a.parentAccountId ?? '',
  primaryContactId: a.primaryContactId ?? '',
});

const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

// Backend RevenueBand enum (src/models/account.py). Displayed as the "tier"
// pill on the Accounts grid, but until now there was no capture UI anywhere —
// organic accounts were permanently stuck on "unknown".
const REVENUE_BAND_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'unknown', label: 'Unknown' },
  { value: 'under_50m', label: '< $50M' },
  { value: 'from_50m_to_250m', label: '$50M – $250M' },
  { value: 'from_250m_to_1b', label: '$250M – $1B' },
  { value: 'over_1b', label: '> $1B' },
];

const Section = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div className="rounded-lg border border-border p-4">
    <p className="mb-3 text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</p>
    <div className="space-y-3">{children}</div>
  </div>
);

export const AccountEditDrawer = ({
  open, accountId, onClose, onSaved,
}: {
  open: boolean;
  accountId: string | null;
  onClose: () => void;
  /** Receives the fresh backend record after a successful save. */
  onSaved: (updated: AccountLike) => void;
}) => {
  const [account, setAccount] = useState<AccountLike | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'name'>();
  // Inline "+ New" — the SHARED quick-creates (CLAUDE.md rule 12).
  const [showNewParent, setShowNewParent] = useState(false);
  const [showNewContact, setShowNewContact] = useState(false);
  const [parentReloadKey, setParentReloadKey] = useState(0);
  const [contactReloadKey, setContactReloadKey] = useState(0);
  // Region is an ADMIN-managed catalog entity — inline create gated to admins.
  const { user } = useAuth();
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const [showNewRegion, setShowNewRegion] = useState(false);
  const [regionReloadKey, setRegionReloadKey] = useState(0);
  // Industry is a shared catalog with self-serve add (UAT fix 2026-08-25) —
  // open to anyone who can edit the account, not admin-gated like Region.
  const [showNewIndustry, setShowNewIndustry] = useState(false);
  const [industryReloadKey, setIndustryReloadKey] = useState(0);

  useEffect(() => {
    if (!open || !accountId) {
      setAccount(null);
      setDraft(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    AccountsApi.get(accountId)
      .then((r) => {
        if (cancelled) return;
        const a = toAccount(r);
        setAccount(a);
        setDraft(draftFrom(a));
      })
      .catch((err) => {
        if (cancelled) return;
        toast.error(formatApiError(err, 'Failed to load account'));
        onClose();
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, accountId]);

  const set = <K extends keyof Draft>(k: K, v: Draft[K]) =>
    setDraft((d) => (d ? { ...d, [k]: v } : d));

  const submit = async () => {
    if (!account || !draft) return;
    const trimmedName = draft.name.trim();
    if (trimmedName.length < 1) {
      guard.block('name', 'Account name is required.');
      return;
    }
    guard.clear();
    setSaving(true);
    try {
      // Send only fields that actually changed — avoids a no-op rename
      // re-running the dedup check and keeps the audit log tight.
      const body: Record<string, unknown> = {};
      if (trimmedName !== account.name) body.name = trimmedName;
      const newDomain = draft.domain.trim() || null;
      if (newDomain !== account.domain) body.domain = newDomain;
      const newCountry = draft.country.trim() || null;
      if (newCountry !== account.country) body.country = newCountry;
      const newIndustryTypeId = draft.industryTypeId || null;
      if (newIndustryTypeId !== (account.industryTypeId ?? null)) {
        body.industry_type_id = newIndustryTypeId;
      }
      if (draft.regionId && draft.regionId !== account.regionId) {
        body.region_id = draft.regionId;
      }
      const _txt = (v: string) => v.trim() || null;
      const pairs: Array<[string, string | null, string | null]> = [
        ['website', _txt(draft.website), account.website],
        ['phone', _txt(draft.phone), account.phone],
        ['ownership', _txt(draft.ownership), account.ownership],
        ['address_street1', _txt(draft.addressStreet1), account.addressStreet1],
        ['address_street2', _txt(draft.addressStreet2), account.addressStreet2],
        ['address_city', _txt(draft.addressCity), account.addressCity],
        ['address_state', _txt(draft.addressState), account.addressState],
        ['address_postal_code', _txt(draft.addressPostalCode), account.addressPostalCode],
        ['description', _txt(draft.description), account.description],
      ];
      for (const [key, next, prev] of pairs) {
        if (next !== prev) body[key] = next;
      }
      const newEmp = draft.employeeCount.trim() ? Number(draft.employeeCount) : null;
      if (newEmp !== account.employeeCount) body.employee_count = newEmp;
      const newRev = draft.annualRevenue.trim() ? Number(draft.annualRevenue) : null;
      if (newRev !== account.annualRevenue) body.public_revenue_usd = newRev;
      // AccountLike.revenueBand defaults to '' when the backend has NULL —
      // normalize both sides to null so a no-op save stays a no-op.
      const newBand = draft.revenueBand || null;
      if (newBand !== (account.revenueBand || null)) body.revenue_band = newBand;
      const newParent = draft.parentAccountId || null;
      if (newParent !== account.parentAccountId) body.parent_account_id = newParent;
      const newPc = draft.primaryContactId || null;
      if (newPc !== account.primaryContactId) body.primary_contact_id = newPc;

      if (Object.keys(body).length === 0) {
        toast.info?.('No changes to save.');
        onClose();
        return;
      }
      const saved = await AccountsApi.update(account.id, body);
      onSaved(toAccount(saved));
      toast.success(`Account "${trimmedName}" updated`);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to update account'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={(o) => { if (!o && !saving) onClose(); }}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 overflow-y-auto sm:w-[640px] sm:max-w-none lg:w-1/2">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2"><Pencil className="h-4 w-4 text-primary" /> Edit account</SheetTitle>
          <SheetDescription>{account?.name}</SheetDescription>
        </SheetHeader>

        {loading || !draft ? (
          <div className="flex flex-1 items-center justify-center py-12 text-sm text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading account…
          </div>
        ) : (
          <div className="flex-1 space-y-4 overflow-y-auto py-4">
            <Section title="Company profile">
              <div className="rounded-lg border border-primary/30 bg-primary/5 p-3">
                <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-primary">Account name *</label>
                <input value={draft.name} autoFocus placeholder="e.g. Acme Inc."
                  onChange={(e) => set('name', e.target.value)}
                  {...guard.mark('name')}
                  className={cn('w-full rounded-lg border border-primary/40 bg-background px-3 py-2 text-base font-semibold outline-none focus:border-primary focus:ring-2 focus:ring-primary/20',
                                guard.bad('name'))} />
                <FieldError guard={guard} field="name" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className={lbl}>Website</label>
                  <input value={draft.website} placeholder="e.g. https://acme.com"
                    onChange={(e) => set('website', e.target.value)} className={inp} />
                </div>
                <div>
                  <label className={lbl}>Phone</label>
                  <input value={draft.phone} placeholder="e.g. +1 415 555 0100"
                    onChange={(e) => set('phone', e.target.value)} className={inp} />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className={lbl}>Industry</label>
                  {/* Searchable catalog picker + "+ Add new industry" footer
                      (UAT fix 2026-08-25) — same component as the create form. */}
                  <IndustryTypePicker
                    value={draft.industryTypeId}
                    reloadKey={industryReloadKey}
                    onChange={(id) => set('industryTypeId', id)}
                    onAddNew={() => setShowNewIndustry(true)}
                  />
                </div>
                <div>
                  <label className={lbl}>Ownership</label>
                  <input value={draft.ownership} list="account-ownership-options" placeholder="e.g. Private"
                    onChange={(e) => set('ownership', e.target.value)} className={inp} />
                  <datalist id="account-ownership-options">
                    {['Public', 'Private', 'Subsidiary', 'Government', 'Nonprofit'].map((o) => <option key={o} value={o} />)}
                  </datalist>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className={lbl}>Employees</label>
                  <input type="number" min={0} value={draft.employeeCount} placeholder="e.g. 4200"
                    onChange={(e) => set('employeeCount', e.target.value)} className={inp} />
                </div>
                <div>
                  <label className={lbl}>Annual revenue (USD)</label>
                  <input type="number" min={0} value={draft.annualRevenue} placeholder="e.g. 180000000"
                    onChange={(e) => set('annualRevenue', e.target.value)} className={inp} />
                </div>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className={lbl}>Domain</label>
                  <input value={draft.domain} placeholder="e.g. acme.com"
                    onChange={(e) => set('domain', e.target.value)} className={inp} />
                </div>
                <div>
                  <label className={lbl}>Revenue band</label>
                  <select value={draft.revenueBand}
                    onChange={(e) => set('revenueBand', e.target.value)} className={inp}>
                    <option value="">— Not set —</option>
                    {REVENUE_BAND_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>{o.label}</option>
                    ))}
                  </select>
                </div>
              </div>
            </Section>

            <Section title="Address">
              <input value={draft.addressStreet1} placeholder="Street address"
                onChange={(e) => set('addressStreet1', e.target.value)} className={inp} />
              <input value={draft.addressStreet2} placeholder="Suite / floor (optional)"
                onChange={(e) => set('addressStreet2', e.target.value)} className={inp} />
              <div className="grid grid-cols-3 gap-3">
                <input value={draft.addressCity} placeholder="City"
                  onChange={(e) => set('addressCity', e.target.value)} className={inp} />
                <input value={draft.addressState} placeholder="State / province"
                  onChange={(e) => set('addressState', e.target.value)} className={inp} />
                <input value={draft.addressPostalCode} placeholder="Postal code"
                  onChange={(e) => set('addressPostalCode', e.target.value)} className={inp} />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <div className="flex items-center justify-between">
                    <label className={lbl}>Country</label>
                    {draft.country && (
                      // Optional field — the picker has no "none" row, so this
                      // lets a wrongly-set country be UNSET (→ null on save).
                      <button
                        type="button"
                        onClick={() => set('country', '')}
                        className="text-xs font-medium text-muted-foreground hover:text-foreground"
                      >
                        Clear
                      </button>
                    )}
                  </div>
                  <CountryPicker value={draft.country} onChange={(name) => set('country', name)} />
                </div>
                <div>
                  <label className={lbl}>Region</label>
                  <RegionPicker value={draft.regionId} reloadKey={regionReloadKey}
                    onChange={(id) => set('regionId', id)}
                    onAddNew={canAddRegion(user?.role) ? () => setShowNewRegion(true) : undefined} />
                </div>
              </div>
            </Section>

            <Section title="Relationships">
              <div>
                <label className={lbl}>Parent account</label>
                <AccountPicker value={draft.parentAccountId} reloadKey={parentReloadKey}
                  onChange={(id) => set('parentAccountId', id)}
                  onAddNew={() => setShowNewParent(true)} />
              </div>
              <div>
                <div className="flex items-center justify-between">
                  <label className={lbl}>Primary contact</label>
                  {draft.primaryContactId && (
                    // The picker itself has no "none" option; this lets an admin
                    // UNSET a wrongly-chosen primary (→ null clears it on save).
                    <button
                      type="button"
                      onClick={() => set('primaryContactId', '')}
                      className="text-xs font-medium text-muted-foreground hover:text-foreground"
                    >
                      Clear
                    </button>
                  )}
                </div>
                <ContactPicker accountId={account?.id ?? ''} value={draft.primaryContactId}
                  reloadKey={contactReloadKey}
                  onChange={(id) => set('primaryContactId', id)}
                  onAddNew={account?.id ? () => setShowNewContact(true) : undefined} />
              </div>
            </Section>

            <Section title="About">
              <textarea value={draft.description} rows={3}
                placeholder="What this account is, the relationship, key context…"
                onChange={(e) => set('description', e.target.value)}
                className={`${inp} resize-none`} />
            </Section>
          </div>
        )}

        <SheetFooter className="gap-2 border-t border-border pt-4">
          <button onClick={onClose} disabled={saving}
            className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          <button onClick={submit} disabled={saving || loading || !draft?.name.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
            {saving ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</> : 'Save changes'}
          </button>
        </SheetFooter>
      </SheetContent>

      <AccountQuickCreateModal
        open={showNewParent}
        defaultRegionId={draft?.regionId ?? ''}
        onClose={() => setShowNewParent(false)}
        onCreated={(acct) => { setParentReloadKey((k) => k + 1); set('parentAccountId', acct.id); }}
      />
      <ContactQuickCreateModal
        open={showNewContact}
        accountId={account?.id ?? ''}
        accountName={account?.name}
        onClose={() => setShowNewContact(false)}
        onCreated={(c) => { setContactReloadKey((k) => k + 1); set('primaryContactId', c.id); }}
      />
      <RegionQuickCreateModal
        open={showNewRegion}
        onClose={() => setShowNewRegion(false)}
        onCreated={(r) => { setRegionReloadKey((k) => k + 1); set('regionId', r.id); }}
      />
      <IndustryQuickCreateModal
        open={showNewIndustry}
        onClose={() => setShowNewIndustry(false)}
        onCreated={(i) => { setIndustryReloadKey((k) => k + 1); set('industryTypeId', i.id); }}
      />
    </Sheet>
  );
};

export default AccountEditDrawer;
