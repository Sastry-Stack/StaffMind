/**
 * LeadEditDrawer — THE Edit Lead surface, extracted from the Lead record
 * page's inline modal (pages/Leads.tsx) so the record page AND the Leads
 * grid's row-actions share ONE edit implementation (CLAUDE.md rule 12).
 * Also closes one instance of the rule-10 hand-rolled-overlay debt.
 *
 * Self-fetches the full lead + the org's lead-source/sub-channel catalogs —
 * the grid's row only carries summary columns, not every editable field.
 *
 * Behavior preserved exactly from the page-embedded modal:
 *  - Diff-based PATCH — account/contact only sent when actually changed
 *    (explicit null would clear the column, rarely what an edit intends).
 *  - Est. Value: blank means "leave unchanged" (no clear-via-PATCH today).
 *
 * Scope note: the page's inline "+ Add new sub-channel" sentinel (an admin
 * escape hatch nested inside the edit modal) is NOT replicated here — it
 * stays a Create-Lead-flow feature. Editing picks from the existing catalog
 * or types free text (the sub-channel field always allowed free text).
 */
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { Loader2, Pencil } from 'lucide-react';
import {
  Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle,
} from '@/components/ui/sheet';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { AccountPicker, ContactPicker, UserPicker } from '@/components/pickers';
import { LeadCompanyFields, type LeadCompanyValues } from '@/components/leads/LeadCompanyFields';
import { useAuth } from '@/contexts/AuthContext';
import { isManagerPlus, LEAD_OWNER_ROLES } from '@/lib/roles';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import {
  Leads as LeadsApi,
  LeadSources as LeadSourcesApi,
  LeadSubChannels as LeadSubChannelsApi,
  type LeadSourceRow,
  type LeadSubChannelRow,
} from '@/lib/api/endpoints';
import { toLead } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import type { Lead } from '@/lib/types';

const FALLBACK_SOURCE_OPTIONS: { value: string; label: string; icon: string }[] = [
  { value: 'inbound_marketing', label: 'Inbound Marketing', icon: '' },
  { value: 'outbound_marketing', label: 'Outbound Marketing', icon: '' },
  { value: 'sister_company_referral', label: 'Sister Company Referral', icon: '' },
  { value: 'salesperson_contacts', label: 'Salesperson Contacts', icon: '' },
  { value: 'partner_referral', label: 'Partner Referral', icon: '' },
  { value: 'internal_referral', label: 'Internal Referral', icon: '' },
  { value: 'account_farming', label: 'Account Farming', icon: '' },
  { value: 'rfp_rfi_inbound', label: 'RFP / RFI Inbound', icon: '' },
];

type Draft = {
  subject: string;
  sourceChannel: string;
  subChannel: string;
  accountId: string;
  primaryContactId: string;
  estimatedValue: string;
  currency: string;
  // Person & company (net-new-company leads only — no account_id). These
  // map to LeadUpdate contact_* / company_name; for account-backed leads
  // the person lives on the Contact record, so the section never renders.
  firstName: string;
  lastName: string;
  email: string;
  phone: string;
  title: string;
  companyName: string;
  company: LeadCompanyValues;
  /** Owner is NOT part of the details PATCH — reassignment is its own governed
   *  endpoint (manager+, its own audit row). Held in the draft so the drawer can
   *  show and change it in one place (requested 2026-08-25), then saved through
   *  POST /leads/{id}/reassign alongside the PATCH. */
  ownerUserId: string;
};

// The adapter folds company_name into `company` ('—' when unset); undo
// that placeholder so the input starts blank rather than a literal dash.
const companyOf = (l: Lead): string =>
  l.accountId ? '' : (l.company === '—' ? '' : l.company);

const companyValuesOf = (l: Lead): LeadCompanyValues => ({
  website: l.companyWebsite ?? '',
  industryTypeId: l.companyIndustryTypeId ?? '',
  employeeCount: l.companyEmployeeCount != null ? String(l.companyEmployeeCount) : '',
  city: l.companyCity ?? '',
  country: l.companyCountry ?? '',
});

const draftFrom = (l: Lead): Draft => ({
  subject: l.name === '—' ? '' : l.name,
  sourceChannel: l.source || 'inbound_marketing',
  subChannel: l.subChannel ?? '',
  accountId: l.accountId ?? '',
  primaryContactId: l.primaryContactId ?? '',
  estimatedValue: l.value ? String(l.value) : '',
  currency: l.currency ?? 'USD',
  firstName: l.contactFirstName ?? '',
  lastName: l.contactLastName ?? '',
  email: l.email ?? '',
  phone: l.phone ?? '',
  title: l.contactTitle ?? '',
  companyName: companyOf(l),
  company: companyValuesOf(l),
  ownerUserId: l.ownerUserId ?? '',
});

export const LeadEditDrawer = ({
  open, leadId, onClose, onSaved,
}: {
  open: boolean;
  leadId: string | null;
  onClose: () => void;
  /** Receives the fresh backend record after a successful save. */
  onSaved: (updated: Lead) => void;
}) => {
  const [lead, setLead] = useState<Lead | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'subject'>();
  const [leadSources, setLeadSources] = useState<LeadSourceRow[]>([]);
  const [leadSubChannels, setLeadSubChannels] = useState<LeadSubChannelRow[]>([]);
  // Inline "+ New account/contact" — the SHARED quick-creates (CLAUDE.md rule 12).
  const [showNewAccount, setShowNewAccount] = useState(false);
  const [showNewContact, setShowNewContact] = useState(false);
  const [acctReloadKey, setAcctReloadKey] = useState(0);
  const [contactReloadKey, setContactReloadKey] = useState(0);
  // Owner reassignment (2026-08-25). Mirrors LeadService.reassign: manager+
  // only, and never on a terminal lead (converted/disqualified keep their
  // owner — closed history). A rep sees the owner read-only rather than a
  // control whose save is guaranteed to 403.
  const { user } = useAuth();
  const isTerminalLead = lead?.status === 'converted' || lead?.status === 'disqualified';
  const canReassign = isManagerPlus(user?.role) && !isTerminalLead;

  useEffect(() => {
    if (!open || !leadId) {
      setLead(null);
      setDraft(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    Promise.all([
      LeadsApi.get(leadId),
      LeadSourcesApi.list().catch(() => []),
      LeadSubChannelsApi.list().catch(() => []),
    ])
      .then(([leadRes, sources, subChannels]) => {
        if (cancelled) return;
        const l = toLead(leadRes as Record<string, unknown>);
        setLead(l);
        setDraft(draftFrom(l));
        setLeadSources(sources);
        setLeadSubChannels(subChannels);
      })
      .catch((err) => {
        if (cancelled) return;
        toast.error(formatApiError(err, 'Failed to load lead'));
        onClose();
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, leadId]);

  const sourceOptions = useMemo(() => {
    if (leadSources.length === 0) return FALLBACK_SOURCE_OPTIONS;
    return leadSources
      .filter((r) => r.is_active)
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((r) => ({ value: r.code, label: r.label, icon: r.icon ?? '' }));
  }, [leadSources]);

  const subChannelSuggestions = (channel: string) =>
    leadSubChannels
      .filter((s) => s.is_active && s.source_channel === channel)
      .sort((a, b) => a.sort_order - b.sort_order || a.label.localeCompare(b.label));

  const set = <K extends keyof Draft>(k: K, v: Draft[K]) =>
    setDraft((d) => (d ? { ...d, [k]: v } : d));

  const submit = async () => {
    if (!lead || !draft) return;
    if (draft.subject.trim().length < 3) {
      guard.block('subject', 'Subject must be at least 3 characters.');
      return;
    }
    guard.clear();
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        subject: draft.subject.trim(),
        source_channel: draft.sourceChannel,
        source_sub_channel: draft.subChannel.trim() || null,
      };
      if (draft.accountId && draft.accountId !== (lead.accountId ?? '')) {
        body.account_id = draft.accountId;
      }
      if (draft.primaryContactId && draft.primaryContactId !== (lead.primaryContactId ?? '')) {
        body.primary_contact_id = draft.primaryContactId;
      }
      const evStr = draft.estimatedValue.trim();
      if (evStr) {
        const n = Number(evStr);
        if (Number.isFinite(n) && n >= 0 && n !== lead.value) {
          body.estimated_value = n;
        }
      }
      if (draft.currency && draft.currency !== (lead.currency ?? '')) {
        body.currency = draft.currency;
      }
      // Person & company — net-new-company leads only (no account_id).
      // Diff-based like the rest: a key is sent only when actually changed;
      // blank clears via explicit null (never an empty string — the backend
      // validates contact_email as a real email and would 422 on '').
      if (!lead.accountId) {
        const person: Array<[keyof Draft, string, string]> = [
          ['firstName', 'contact_first_name', lead.contactFirstName ?? ''],
          ['lastName', 'contact_last_name', lead.contactLastName ?? ''],
          ['email', 'contact_email', lead.email ?? ''],
          ['phone', 'contact_phone', lead.phone ?? ''],
          ['title', 'contact_title', lead.contactTitle ?? ''],
          ['companyName', 'company_name', companyOf(lead)],
        ];
        for (const [draftKey, apiKey, current] of person) {
          const next = String(draft[draftKey]).trim();
          if (next !== current) body[apiKey] = next || null;
        }
        // Company details — same diff rule; the server refuses them on an
        // account lead, and this branch only runs for a new-company lead.
        const was = companyValuesOf(lead);
        const now = draft.company;
        const pairs: Array<[keyof LeadCompanyValues, string]> = [
          ['website', 'company_website'],
          ['industryTypeId', 'company_industry_type_id'],
          ['city', 'company_city'],
          ['country', 'company_country'],
        ];
        for (const [k, apiKey] of pairs) {
          const next = now[k].trim();
          if (next !== was[k]) body[apiKey] = next || null;
        }
        if (now.employeeCount.trim() !== was.employeeCount) {
          const n = Number(now.employeeCount);
          body.company_employee_count = now.employeeCount.trim() && Number.isFinite(n)
            ? Math.max(0, Math.trunc(n)) : null;
        }
      }
      let saved = await LeadsApi.update(lead.id, body);

      // Owner rides ALONGSIDE the details save, not inside it: reassignment is
      // a separate governed endpoint (manager+, its own audit row), so it
      // cannot be folded into the PATCH body.
      //
      // Reported honestly on partial failure. The details PATCH has already
      // committed by this point, so a refused reassign must NOT read as "Failed
      // to save lead" — that would tell the user nothing was saved when most of
      // it was. The server's own sentence explains the refusal (a closed lead
      // keeps its owner; an owner who cannot work it).
      const ownerChanged = canReassign
        && draft.ownerUserId
        && draft.ownerUserId !== (lead.ownerUserId ?? '');
      if (ownerChanged) {
        try {
          saved = await LeadsApi.reassign(lead.id, { new_owner_user_id: draft.ownerUserId });
        } catch (err) {
          onSaved(toLead(saved as Record<string, unknown>));
          toast.error(formatApiError(err, 'Owner not changed'), {
            description: 'Your other changes were saved.',
          });
          setSaving(false);
          return;
        }
      }

      onSaved(toLead(saved as Record<string, unknown>));
      toast.success(ownerChanged ? 'Lead updated and reassigned' : 'Lead updated');
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to save lead'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
    <Sheet open={open} onOpenChange={(o) => { if (!o && !saving) onClose(); }}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 overflow-y-auto sm:w-[640px] sm:max-w-none lg:w-1/2">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2"><Pencil className="h-4 w-4 text-primary" /> Edit lead</SheetTitle>
          <SheetDescription>{lead?.name}</SheetDescription>
        </SheetHeader>

        {loading || !draft ? (
          <div className="flex flex-1 items-center justify-center py-12 text-sm text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading lead…
          </div>
        ) : (
          <div className="flex-1 space-y-4 overflow-y-auto py-4">
            <div className="rounded-lg border border-primary/30 bg-primary/5 p-3">
              <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-primary">Subject *</label>
              <input value={draft.subject} onChange={(e) => set('subject', e.target.value)}
                {...guard.mark('subject')}
                className={cn('w-full rounded-lg border border-primary/40 bg-background px-3 py-2 text-base font-semibold outline-none focus:border-primary focus:ring-2 focus:ring-primary/20',
                              guard.bad('subject'))} />
              <FieldError guard={guard} field="subject" />
            </div>
            {/* Person & company — net-new-company branch only. For a lead with
                no account_id these inline-captured fields ARE the person record
                (a typo'd email here silently broke meeting auto-anchor and was
                previously unfixable). Account-backed leads edit the Contact
                record instead, so the section is hidden for them. */}
            {lead && !lead.accountId && (
              <div className="space-y-3 rounded-lg border border-border bg-muted/20 p-3">
                <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Person &amp; company</p>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">First name</label>
                    <input value={draft.firstName} onChange={(e) => set('firstName', e.target.value)} placeholder="First name"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Last name</label>
                    <input value={draft.lastName} onChange={(e) => set('lastName', e.target.value)} placeholder="Last name"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Email</label>
                    <input type="email" value={draft.email} onChange={(e) => set('email', e.target.value)} placeholder="name@company.com"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Phone</label>
                    <input value={draft.phone} onChange={(e) => set('phone', e.target.value)} placeholder="Phone"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Job title</label>
                    <input value={draft.title} onChange={(e) => set('title', e.target.value)} placeholder="Job title"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Company</label>
                    <input value={draft.companyName} onChange={(e) => set('companyName', e.target.value)} placeholder="Company"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                </div>
                <LeadCompanyFields
                  values={draft.company}
                  onChange={(patch) => setDraft((d) => (d ? { ...d, company: { ...d.company, ...patch } } : d))}
                />
              </div>
            )}
            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Source Channel *</label>
                <Select value={draft.sourceChannel} onValueChange={(v) => set('sourceChannel', v)}>
                  <SelectTrigger className="w-full"><SelectValue placeholder="Select source" /></SelectTrigger>
                  <SelectContent>
                    {sourceOptions.map((o) => (
                      <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Sub-Channel</label>
                <input
                  value={draft.subChannel}
                  onChange={(e) => set('subChannel', e.target.value)}
                  list={`subchannel-options-edit-${draft.sourceChannel}`}
                  placeholder="e.g. LinkedIn, Google, etc."
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                />
                <datalist id={`subchannel-options-edit-${draft.sourceChannel}`}>
                  {subChannelSuggestions(draft.sourceChannel).map((s) => (
                    <option key={s.id} value={s.label}>{s.label}</option>
                  ))}
                </datalist>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-4">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Account</label>
                <AccountPicker value={draft.accountId}
                  reloadKey={acctReloadKey}
                  onChange={(id) => setDraft((d) => (d ? { ...d, accountId: id, primaryContactId: '' } : d))}
                  onAddNew={() => setShowNewAccount(true)} />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Primary Contact</label>
                <ContactPicker accountId={draft.accountId || null} value={draft.primaryContactId}
                  reloadKey={contactReloadKey}
                  onChange={(id) => set('primaryContactId', id)}
                  onAddNew={draft.accountId ? () => setShowNewContact(true) : undefined} />
              </div>
            </div>
            <div className="grid grid-cols-3 gap-4">
              <div className="col-span-2">
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Est. Value</label>
                <input type="number" min={0} step="any" value={draft.estimatedValue}
                  onChange={(e) => set('estimatedValue', e.target.value)} placeholder="e.g. 250000"
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Currency</label>
                <input list="leads-currency-suggestions" value={draft.currency} maxLength={3}
                  onChange={(e) => set('currency', e.target.value.toUpperCase())} placeholder="e.g. USD"
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm font-mono uppercase outline-none focus:border-primary" />
              </div>
            </div>

            {/* Owner (2026-08-25). Editable HERE as well as from the Owner row
                on the record, because this is the drawer people open to change
                lead fields and its absence read as "the owner cannot be
                changed".
                Saved through the reassign endpoint, not the PATCH body — see
                `submit`. A rep, or anyone on a terminal lead, gets the name as
                plain text: the server would refuse the write, so offering the
                control would be offering a guaranteed failure. */}
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Owner</label>
              {canReassign ? (
                <>
                  <UserPicker
                    roles={LEAD_OWNER_ROLES}
                    value={draft.ownerUserId}
                    onChange={(id) => set('ownerUserId', id)}
                    clearable={false}
                    testid="picker-lead-owner"
                  />
                  {draft.ownerUserId !== (lead.ownerUserId ?? '') && (
                    <p className="mt-1 text-xs text-primary">
                      Ownership changes when you save. It is recorded in the lead&rsquo;s history.
                    </p>
                  )}
                </>
              ) : (
                <>
                  <p className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-sm">
                    {lead.ownerName ?? lead.assignedTo ?? '—'}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {isTerminalLead
                      ? `A ${lead.status} lead keeps its owner — it is closed history.`
                      : 'Only a sales manager or admin can reassign a lead.'}
                  </p>
                </>
              )}
            </div>
          </div>
        )}

        <SheetFooter className="gap-2 border-t border-border pt-4">
          <button onClick={onClose} disabled={saving}
            className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          <button onClick={submit} disabled={saving || loading || !draft || draft.subject.trim().length < 3}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
            {saving ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</> : 'Save changes'}
          </button>
        </SheetFooter>
      </SheetContent>
    </Sheet>

    <AccountQuickCreateModal
      open={showNewAccount}
      onClose={() => setShowNewAccount(false)}
      onCreated={(acct) => {
        setAcctReloadKey((k) => k + 1);
        setDraft((d) => (d ? { ...d, accountId: acct.id, primaryContactId: '' } : d));
      }}
    />
    <ContactQuickCreateModal
      open={showNewContact}
      accountId={draft?.accountId ?? ''}
      onClose={() => setShowNewContact(false)}
      onCreated={(c) => {
        setContactReloadKey((k) => k + 1);
        setDraft((d) => (d ? { ...d, primaryContactId: c.id } : d));
      }}
    />
    </>
  );
};

export default LeadEditDrawer;
