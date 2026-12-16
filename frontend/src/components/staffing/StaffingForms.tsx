/**
 * Staffing create / edit dialogs — Account, Contact, Lead, Requirement,
 * Convert-lead and Reopen-requirement — matching the V1 screens.
 *
 * Every dialog is a shadcn Dialog (rule 10), every field refusal goes through
 * `useFieldGuard` + `<FieldError>` (rule 12: the toast says WHAT, the
 * highlight says WHERE), and no submit button disables itself for an empty
 * field — only for work in flight. Accounts and contacts write through the
 * SHARED /accounts and /contacts APIs; leads and requirements through /staffing.
 */
import { useEffect, useState } from 'react';
import { Loader2, Plus, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { AccountPicker, ContactPicker, IndustryTypePicker, RegionPicker, type EntityOption } from '@/components/pickers';
import { MultiSelectField } from '@/components/shared/MultiSelectField';
import { FieldError } from '@/components/shared/FieldError';
import { uploadDocument } from '@/lib/api/uploadDocument';
import { INVALID_FIELD, useFieldGuard } from '@/lib/forms/useFieldGuard';
import { formatApiError } from '@/lib/api/formatError';
import {
  Accounts as AccountsApi,
  Contacts as ContactsApi,
  Staffing,
  type StaffingLead,
  type StaffingLeadStart,
  type StaffingRequirement,
} from '@/lib/api/endpoints';
import { useAuth } from '@/contexts/AuthContext';
import { cn } from '@/lib/utils';
import {
  HiringManagerPicker,
  INPUT_CLS,
  LABEL_CLS,
  LEAD_ORIGINS,
  STAFFING_TYPES,
  STAFFING_ROLE_LABEL,
  StaffingOwnerPicker,
  WORK_MODES,
} from './staffingShared';
import {
  LEAD_MONEY_INPUTS,
  MONEY_INPUTS,
  RateFields,
  firstInvalid,
  firstMissing,
  moneyPayload,
  moneyValuesFrom,
  moneyValuesFromLead,
  previewLabel,
  useMoneyPreview,
  fmtMoney,
  type MoneyKey,
  type MoneyValues,
} from './staffingMoney';
import { roleNameFor } from './roleName';

const FormButtons = ({
  onCancel, onSubmit, busy, label, summary,
}: { onCancel: () => void; onSubmit: () => void; busy: boolean; label: string; summary?: React.ReactNode }) => (
  <div className="mt-5 flex items-center justify-end gap-3 border-t border-border pt-4">
    {summary && <div className="mr-auto text-sm font-medium">{summary}</div>}
    <button type="button" onClick={onCancel} disabled={busy}
      className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
      Cancel
    </button>
    <button type="button" onClick={onSubmit} disabled={busy}
      className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
      {busy ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</> : label}
    </button>
  </div>
);

export const AGREEMENT_OPTIONS = [
  { value: 'msa_active', label: 'MSA in place' },
  { value: 'previously_pursued', label: 'Previously pursued' },
  { value: 'personal_connect', label: 'Personal connect' },
  { value: 'none', label: 'No agreement yet' },
];

// ─── Account ─────────────────────────────────────────────────────────────────

export type StaffingAccountRow = Record<string, unknown> & { id?: string };

export const StaffingAccountDialog = ({
  open, onClose, onSaved, account,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: (id: string) => void;
  /** Present = edit. */
  account?: StaffingAccountRow | null;
}) => {
  const editing = !!account?.id;
  const [name, setName] = useState('');
  const [regionId, setRegionId] = useState('');
  const [industryId, setIndustryId] = useState('');
  const [website, setWebsite] = useState('');
  const [phone, setPhone] = useState('');
  const [city, setCity] = useState('');
  const [state, setState] = useState('');
  const [agreement, setAgreement] = useState('none');
  const [signed, setSigned] = useState('');
  const [ends, setEnds] = useState('');
  const [about, setAbout] = useState('');
  const [busy, setBusy] = useState(false);
  // Srikanth, 2026-11-30: "the document upload for MSA is directly not in
  // place in the new account creation. But then they should be able to upload
  // the documents."
  //
  // On CREATE the account does not exist yet, so there is nothing to attach a
  // file to — the file is held here and uploaded once the account has an id.
  // On EDIT the record exists and the canonical `AttachmentPanel` does the
  // job, so this input is create-only rather than a second uploader.
  const [msaFile, setMsaFile] = useState<File | null>(null);
  const guard = useFieldGuard<'name' | 'region' | 'ends'>();

  useEffect(() => {
    if (!open) return;
    const a = account ?? {};
    setName(String(a.name ?? ''));
    setRegionId(String(a.region_id ?? ''));
    setIndustryId(String(a.industry_type_id ?? ''));
    setWebsite(String(a.website ?? ''));
    setPhone(String(a.phone ?? ''));
    setCity(String(a.address_city ?? ''));
    setState(String(a.address_state ?? ''));
    setAgreement(String(a.agreement_status ?? 'none'));
    setSigned(String(a.agreement_date ?? ''));
    setEnds(String(a.agreement_end_date ?? ''));
    setAbout(String(a.description ?? ''));
    setMsaFile(null);
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, account]);

  const submit = async () => {
    if (!name.trim()) return guard.block('name', 'Account name is required.');
    if (!regionId) return guard.block('region', 'Pick a region.');
    if (agreement === 'msa_active' && signed && ends && ends < signed) {
      return guard.block('ends', 'The MSA cannot end before it was signed.');
    }
    guard.clear();
    setBusy(true);
    const msa = agreement === 'msa_active';
    const body: Record<string, unknown> = {
      name: name.trim(),
      region_id: regionId,
      industry_type_id: industryId || null,
      website: website.trim() || null,
      phone: phone.trim() || null,
      address_city: city.trim() || null,
      address_state: state.trim() || null,
      agreement_status: agreement,
      agreement_date: msa && signed ? signed : null,
      agreement_end_date: msa && ends ? ends : null,
      description: about.trim() || null,
    };
    try {
      const saved = editing
        ? await AccountsApi.update(String(account!.id), body)
        : await AccountsApi.create(body);
      const savedId = String((saved as { id?: string }).id ?? account?.id ?? '');
      toast.success(editing ? 'Account updated' : `Account "${name.trim()}" created`);

      // The account is SAVED by this point. If the attachment fails, the
      // account still exists — so this reports its own failure rather than
      // letting one toast imply both worked, and never rolls back a record
      // the user successfully created because a file did not upload.
      if (msaFile && savedId) {
        try {
          await uploadDocument({
            entityType: 'account', entityId: savedId, file: msaFile, category: 'msa',
          });
          toast.success(`Attached ${msaFile.name}`);
        } catch (e) {
          toast.error(
            `The account was saved, but ${msaFile.name} did not upload: ${formatApiError(e)}. `
            + 'Attach it from the account page.',
          );
        }
      }
      onSaved(savedId);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, editing ? 'Could not update the account' : 'Could not create the account'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[88vh] max-w-xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{editing ? 'Edit account' : 'New account'}</DialogTitle>
          <DialogDescription>A company we have an agreement with, pursued before, or know personally.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={LABEL_CLS}>Account name *</label>
            <input value={name} onChange={(e) => setName(e.target.value)} autoFocus
              {...guard.mark('name')} placeholder="e.g. AT&T" className={INPUT_CLS} />
            <FieldError guard={guard} field="name" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={LABEL_CLS}>Industry</label>
              <IndustryTypePicker value={industryId} onChange={(id) => setIndustryId(id)} />
            </div>
            <div>
              <label className={LABEL_CLS}>Website</label>
              <input value={website} onChange={(e) => setWebsite(e.target.value)} placeholder="e.g. att.com" className={INPUT_CLS} />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className={LABEL_CLS}>HQ city</label>
              <input value={city} onChange={(e) => setCity(e.target.value)} placeholder="e.g. Dallas" className={INPUT_CLS} />
            </div>
            <div>
              <label className={LABEL_CLS}>State</label>
              <input value={state} onChange={(e) => setState(e.target.value)} placeholder="e.g. TX" className={INPUT_CLS} />
            </div>
            <div>
              <label className={LABEL_CLS}>Phone</label>
              <input value={phone} onChange={(e) => setPhone(e.target.value)} className={INPUT_CLS} />
            </div>
          </div>
          <div>
            <label className={LABEL_CLS}>Region *</label>
            <div {...guard.markGroup('region')} className={cn(guard.badGroup('region'))}>
              <RegionPicker value={regionId} onChange={(id) => setRegionId(id)} />
            </div>
            <FieldError guard={guard} field="region" />
          </div>
          <div className="rounded-lg border border-dashed border-border p-3">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-foreground">Agreement</p>
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className={LABEL_CLS}>Relationship</label>
                <select value={agreement} onChange={(e) => setAgreement(e.target.value)} className={INPUT_CLS}>
                  {AGREEMENT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
              </div>
              {agreement === 'msa_active' && (
                <>
                  <div>
                    <label className={LABEL_CLS}>MSA signed</label>
                    <input type="date" value={signed} onChange={(e) => setSigned(e.target.value)} className={INPUT_CLS} />
                  </div>
                  <div>
                    <label className={LABEL_CLS}>MSA ends</label>
                    <input type="date" value={ends} onChange={(e) => setEnds(e.target.value)}
                      {...guard.mark('ends')} className={INPUT_CLS} />
                    <FieldError guard={guard} field="ends" />
                  </div>
                  {!editing && (
                    <div className="col-span-2">
                      <label htmlFor="msa-file" className={LABEL_CLS}>MSA document (optional)</label>
                      <input
                        id="msa-file"
                        type="file"
                        accept=".pdf,.doc,.docx,application/pdf"
                        onChange={(e) => setMsaFile(e.target.files?.[0] ?? null)}
                        className={`${INPUT_CLS} file:mr-3 file:rounded-md file:border-0
                          file:bg-muted file:px-3 file:py-1 file:text-sm`}
                      />
                      <p className="mt-1 text-xs text-muted-foreground">
                        {msaFile
                          ? `${msaFile.name} will be attached once the account is created.`
                          : 'Uploaded after the account is saved. You can also add it later from the account page.'}
                      </p>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
          <div>
            <label className={LABEL_CLS}>About (optional)</label>
            <textarea value={about} onChange={(e) => setAbout(e.target.value)} rows={2}
              placeholder="What the client does, which teams hire through us…" className={`${INPUT_CLS} resize-none`} />
          </div>
        </div>
        <FormButtons onCancel={onClose} onSubmit={submit} busy={busy} label={editing ? 'Save changes' : 'Create account'} />
      </DialogContent>
    </Dialog>
  );
};

// ─── Contact ─────────────────────────────────────────────────────────────────

export const StaffingContactDialog = ({
  open, onClose, onSaved, contact, defaultAccountId, defaultHiringManager = false,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: (id: string) => void;
  contact?: Record<string, unknown> | null;
  defaultAccountId?: string;
  defaultHiringManager?: boolean;
}) => {
  const editing = !!contact?.id;
  const [f, setF] = useState<Record<string, string>>({});
  const [isHm, setIsHm] = useState(false);
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<'account' | 'first' | 'last' | 'email'>();
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setF((p) => ({ ...p, [k]: e.target.value }));

  useEffect(() => {
    if (!open) return;
    const c = contact ?? {};
    const keys = ['first_name', 'last_name', 'email', 'phone', 'title', 'contact_department', 'location',
      'reports_to', 'team_size', 'hires_for', 'contact_source', 'next_follow_up_on', 'next_follow_up_note', 'notes'];
    const next: Record<string, string> = { account_id: String(c.account_id ?? defaultAccountId ?? '') };
    keys.forEach((k) => { next[k] = c[k] == null ? '' : String(c[k]); });
    setF(next);
    setIsHm(c.is_hiring_manager !== undefined ? Boolean(c.is_hiring_manager) : defaultHiringManager);
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, contact, defaultAccountId, defaultHiringManager]);

  const submit = async () => {
    if (!f.account_id) return guard.block('account', 'Pick the client account this person works at.');
    if (!f.first_name?.trim()) return guard.block('first', 'First name is required.');
    if (!f.last_name?.trim()) return guard.block('last', 'Last name is required.');
    if (!f.email?.trim() || !/^\S+@\S+\.\S+$/.test(f.email.trim())) {
      return guard.block('email', 'Enter a valid email address.');
    }
    guard.clear();
    setBusy(true);
    const t = (k: string) => (f[k] ?? '').trim() || null;
    const body: Record<string, unknown> = {
      account_id: f.account_id,
      first_name: t('first_name'), last_name: t('last_name'), email: t('email'), phone: t('phone'),
      title: t('title'), contact_department: t('contact_department'), location: t('location'),
      reports_to: t('reports_to'), team_size: t('team_size'), hires_for: t('hires_for'),
      contact_source: t('contact_source'), next_follow_up_on: t('next_follow_up_on'),
      next_follow_up_note: t('next_follow_up_note'), notes: t('notes'), is_hiring_manager: isHm,
    };
    try {
      const saved = editing ? await ContactsApi.update(String(contact!.id), body) : await ContactsApi.create(body);
      toast.success(editing ? 'Contact updated' : `${f.first_name.trim()} ${f.last_name.trim()} added`);
      onSaved(String((saved as { id?: string }).id ?? contact?.id ?? ''));
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, editing ? 'Could not update the contact' : 'Could not add the contact'));
    } finally {
      setBusy(false);
    }
  };

  const field = (k: string, label: string, placeholder?: string, type = 'text') => (
    <div>
      <label className={LABEL_CLS}>{label}</label>
      <input type={type} value={f[k] ?? ''} onChange={set(k)} placeholder={placeholder} className={INPUT_CLS} />
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[88vh] max-w-xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{editing ? 'Edit contact' : 'New contact'}</DialogTitle>
          <DialogDescription>A person at a client. Mark hiring managers — they are the ones who open positions.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={LABEL_CLS}>Account *</label>
            <div {...guard.markGroup('account')} className={cn(guard.badGroup('account'))}>
              <AccountPicker value={f.account_id ?? ''} onChange={(id) => setF((p) => ({ ...p, account_id: id }))} clearable={false} />
            </div>
            <FieldError guard={guard} field="account" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={LABEL_CLS}>First name *</label>
              <input value={f.first_name ?? ''} onChange={set('first_name')} {...guard.mark('first')} className={INPUT_CLS} />
              <FieldError guard={guard} field="first" />
            </div>
            <div>
              <label className={LABEL_CLS}>Last name *</label>
              <input value={f.last_name ?? ''} onChange={set('last_name')} {...guard.mark('last')} className={INPUT_CLS} />
              <FieldError guard={guard} field="last" />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={LABEL_CLS}>Email *</label>
              <input value={f.email ?? ''} onChange={set('email')} {...guard.mark('email')} placeholder="name@client.com" className={INPUT_CLS} />
              <FieldError guard={guard} field="email" />
            </div>
            {field('phone', 'Phone')}
          </div>
          <div className="grid grid-cols-2 gap-3">
            {field('title', 'Title', 'e.g. Director, Mainframe Platforms')}
            {field('contact_department', 'Department', 'e.g. Mainframe')}
          </div>
          <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-border p-3">
            <input type="checkbox" checked={isHm} onChange={(e) => setIsHm(e.target.checked)} className="mt-0.5 h-4 w-4" />
            <span className="block text-sm font-medium">Hiring manager</span>
          </label>
          <div className="grid grid-cols-2 gap-3">
            {field('location', 'Location', 'e.g. Dallas, TX')}
            {field('reports_to', 'Reports to', 'e.g. VP, IT Infrastructure')}
          </div>
          <div className="grid grid-cols-2 gap-3">
            {field('team_size', 'Team size', 'e.g. About 60 people')}
            {field('hires_for', 'Hires for', 'e.g. Mainframe, COBOL, testing')}
          </div>
          {field('contact_source', 'Source (how we met)', 'e.g. Sales outreach')}
          <div className="rounded-lg border border-dashed border-border p-3">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-foreground">Next follow-up</p>
            <div className="grid grid-cols-3 gap-3">
              {field('next_follow_up_on', 'Date', undefined, 'date')}
              <div className="col-span-2">{field('next_follow_up_note', 'What about', 'e.g. Ask about 2027 mainframe plans')}</div>
            </div>
          </div>
        </div>
        <FormButtons onCancel={onClose} onSubmit={submit} busy={busy} label={editing ? 'Save changes' : 'Add contact'} />
      </DialogContent>
    </Dialog>
  );
};

// ─── Lead ────────────────────────────────────────────────────────────────────

/** Where a new lead STARTS (0115) - an exclusive choice, each branch asking
 *  only for what it needs (CLAUDE.md rule 11). The server checks the same. */
export const LEAD_STARTS: { value: StaffingLeadStart; label: string; hint: string }[] = [
  { value: 'account', label: 'An account', hint: 'A company we know; the hiring manager can come later' },
  { value: 'contact', label: 'A contact', hint: 'A person at one of our accounts' },
  { value: 'account_hm', label: 'Account + hiring manager', hint: 'We know the company and who is hiring' },
  { value: 'new_company', label: 'Something new', hint: 'A company we have never worked with' },
];

export const StaffingLeadDialog = ({
  open, onClose, onSaved, lead, defaultAccountId, defaultHiringManagerId, defaultDescription,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: (lead: StaffingLead) => void;
  lead?: StaffingLead | null;
  defaultAccountId?: string;
  defaultHiringManagerId?: string;
  /** Prefills the description of a NEW lead — e.g. the "Upcoming projects"
   *  a meeting surfaced (Log activity → "+ Create lead from this"). */
  defaultDescription?: string;
}) => {
  const { user } = useAuth();
  const editing = !!lead?.id;
  const [subject, setSubject] = useState('');
  const [accountId, setAccountId] = useState('');
  const [hmId, setHmId] = useState('');
  const [stype, setStype] = useState('');
  const [origin, setOrigin] = useState('');
  const [positions, setPositions] = useState('');
  const [ownerId, setOwnerId] = useState('');
  const [unassigned, setUnassigned] = useState(false);
  const [desc, setDesc] = useState('');
  const [busy, setBusy] = useState(false);
  const [showNewHm, setShowNewHm] = useState(false);
  const [hmReload, setHmReload] = useState(0);
  const [money, setMoney] = useState<MoneyValues>({});
  const [start, setStart] = useState<StaffingLeadStart | ''>('');
  const [contactId, setContactId] = useState('');
  const [showNewCompany, setShowNewCompany] = useState(false);
  const guard = useFieldGuard<'subject' | 'start' | 'account' | 'contact' | 'hm' | 'type' | 'origin' | 'positions' | 'owner' | MoneyKey>();
  const estRow = { staffing_type: stype, positions: Number(positions) || 1, ...moneyPayload(stype, money, LEAD_MONEY_INPUTS) };
  const preview = useMoneyPreview([estRow], open && !!stype);

  useEffect(() => {
    if (!open) return;
    setMoney(moneyValuesFromLead(lead));
    setSubject(lead?.subject ?? '');
    setAccountId(lead?.account_id ?? defaultAccountId ?? '');
    setHmId(lead?.hiring_manager_contact_id ?? defaultHiringManagerId ?? '');
    setStype(lead?.staffing_type ?? '');
    setOrigin(lead?.lead_origin ?? (defaultHiringManagerId ? 'hiring_manager' : ''));
    setPositions(lead?.estimated_positions ? String(lead.estimated_positions) : '');
    setOwnerId(lead?.owner_user_id ?? user?.id ?? '');
    setUnassigned(false);
    setDesc(lead?.description ?? defaultDescription ?? '');
    // A lead opened from a hiring manager or an account already says where it
    // starts; a blank form asks.
    setStart(defaultHiringManagerId ? 'account_hm' : defaultAccountId ? 'account' : '');
    setContactId('');
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, lead, defaultAccountId, defaultHiringManagerId, defaultDescription]);

  const submit = async () => {
    if (subject.trim().length < 3) return guard.block('subject', 'Give the lead a name (at least 3 characters).');
    if (!editing && !start) return guard.block('start', 'Say where this lead starts.');
    if (!editing && start === 'new_company' && !accountId) return guard.block('account', 'Add the new company.');
    if (!accountId) return guard.block('account', 'Pick the client account.');
    if (!editing && start === 'contact' && !contactId) return guard.block('contact', 'Pick the contact this lead starts from.');
    if (!editing && start === 'account_hm' && !hmId) return guard.block('hm', 'Pick the hiring manager.');
    if (!stype) return guard.block('type', 'Pick the lead type.');
    if (!origin) return guard.block('origin', 'Say where the lead came from.');
    const n = positions.trim() ? Number(positions) : null;
    if (n !== null && (!Number.isInteger(n) || n < 1 || n > 100)) {
      return guard.block('positions', 'Estimated positions must be a whole number between 1 and 100.');
    }
    if (!editing && !unassigned && !ownerId) return guard.block('owner', 'Pick who works this lead, or leave it not assigned.');
    const badMoney = firstInvalid(stype, money, LEAD_MONEY_INPUTS);
    if (badMoney) return guard.block(badMoney.key, `${badMoney.label} must be a number of 0 or more.`);
    guard.clear();
    setBusy(true);
    // The estimates the type uses, as est_* fields (blank = not known yet).
    const est = Object.fromEntries(
      Object.entries(moneyPayload(stype, money, LEAD_MONEY_INPUTS)).map(([k, v]) => [`est_${k}`, v]),
    );
    try {
      const saved = editing
        ? await Staffing.updateLead(lead!.id, {
            subject: subject.trim(), staffing_type: stype, lead_origin: origin,
            hiring_manager_contact_id: hmId || null, estimated_positions: n, description: desc.trim() || null, ...est,
          })
        : await Staffing.createLead({
            subject: subject.trim(), account_id: accountId, staffing_type: stype, lead_origin: origin,
            lead_start: start, contact_id: start === 'contact' ? contactId : null,
            hiring_manager_contact_id: start === 'contact' ? null : hmId || null,
            estimated_positions: n, description: desc.trim() || null,
            owner_user_id: unassigned ? null : ownerId || null, unassigned, ...est,
          });
      toast.success(editing ? 'Lead updated' : `Lead "${saved.subject}" created`);
      onSaved(saved);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, editing ? 'Could not update the lead' : 'Could not create the lead'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
        <DialogContent className="max-h-[88vh] max-w-xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editing ? 'Edit lead' : 'New lead'}</DialogTitle>
            <DialogDescription>A staffing need spotted at an account.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div>
              <label className={LABEL_CLS}>Lead name *</label>
              <input value={subject} onChange={(e) => setSubject(e.target.value)} autoFocus {...guard.mark('subject')}
                placeholder="e.g. Mainframe modernization" className={INPUT_CLS} />
              <FieldError guard={guard} field="subject" />
            </div>
            {editing ? (
              lead?.lead_start_label && (
                <p className="text-xs text-muted-foreground" data-testid="lead-start-readonly">
                  Started from: <span className="font-medium text-foreground">{lead.lead_start_label}</span>
                </p>
              )
            ) : (
              <div>
                <label className={LABEL_CLS}>Where does this lead start? *</label>
                <div role="radiogroup" aria-label="Where does this lead start?" {...guard.markGroup('start')}
                  className={cn('grid grid-cols-2 gap-2', guard.badGroup('start'))} data-testid="lead-start">
                  {LEAD_STARTS.map((o) => (
                    <button key={o.value} type="button" role="radio" aria-checked={start === o.value}
                      data-testid={`lead-start-${o.value}`}
                      onClick={() => {
                        setStart(o.value); setContactId('');
                        // A new company is created here, never picked.
                        if (o.value === 'new_company' || start === 'new_company') { setAccountId(''); setHmId(''); }
                      }}
                      className={cn('rounded-lg border px-3 py-2 text-left text-sm transition-colors',
                        start === o.value ? 'border-primary bg-primary/10' : 'border-border hover:bg-accent')}>
                      <span className="block font-medium">{o.label}</span>
                      <span className="block text-xs text-muted-foreground">{o.hint}</span>
                    </button>
                  ))}
                </div>
                <FieldError guard={guard} field="start" />
              </div>
            )}
            {(editing || start) && (
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className={LABEL_CLS}>{!editing && start === 'new_company' ? 'New company *' : 'Account *'}</label>
                  <div {...guard.markGroup('account')} className={cn(guard.badGroup('account'))}>
                    {!editing && start === 'new_company' && !accountId ? (
                      <button type="button" onClick={() => setShowNewCompany(true)} data-testid="lead-new-company"
                        className="inline-flex h-9 w-full items-center gap-1.5 rounded-md border border-dashed border-primary px-3 text-sm text-primary hover:bg-primary/5">
                        <Plus className="h-4 w-4" /> Add the new company
                      </button>
                    ) : (
                      <AccountPicker value={accountId} disabled={editing || start === 'new_company'}
                        onChange={(id) => { setAccountId(id); setHmId(''); setContactId(''); }} clearable={false} />
                    )}
                  </div>
                  <FieldError guard={guard} field="account" />
                </div>
                {!editing && start === 'contact' ? (
                  <div>
                    <label className={LABEL_CLS}>Contact *</label>
                    <div {...guard.markGroup('contact')} className={cn(guard.badGroup('contact'))}>
                      <ContactPicker accountId={accountId || null} value={contactId} testid="lead-start-contact"
                        onChange={(id) => setContactId(id)} />
                    </div>
                    <FieldError guard={guard} field="contact" />
                  </div>
                ) : (
                  <div>
                    <label className={LABEL_CLS}>Hiring manager{!editing && start === 'account_hm' ? ' *' : ''}</label>
                    <div {...guard.markGroup('hm')} className={cn(guard.badGroup('hm'))}>
                      <HiringManagerPicker accountId={accountId || null} value={hmId} reloadKey={hmReload}
                        onChange={(id) => setHmId(id)} onAddNew={accountId ? () => setShowNewHm(true) : undefined} />
                    </div>
                    {!editing && start === 'account_hm'
                      ? <FieldError guard={guard} field="hm" />
                      : <p className="mt-1 text-xs text-muted-foreground">Leave empty if not known yet.</p>}
                  </div>
                )}
              </div>
            )}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={LABEL_CLS}>Type *</label>
                <select value={stype} onChange={(e) => setStype(e.target.value)} {...guard.mark('type')} className={INPUT_CLS}>
                  <option value="">Select type…</option>
                  {STAFFING_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                </select>
                <FieldError guard={guard} field="type" />
              </div>
              <div>
                <label className={LABEL_CLS}>Source *</label>
                <select value={origin} onChange={(e) => setOrigin(e.target.value)} {...guard.mark('origin')} className={INPUT_CLS}>
                  <option value="">How did we hear?</option>
                  {LEAD_ORIGINS.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                </select>
                <FieldError guard={guard} field="origin" />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={LABEL_CLS}>Est. positions</label>
                <input type="number" min={1} max={100} value={positions} onChange={(e) => setPositions(e.target.value)}
                  {...guard.mark('positions')} placeholder="e.g. 8" className={INPUT_CLS} />
                <FieldError guard={guard} field="positions" />
              </div>
              {!editing && (
                <div>
                  <label className={LABEL_CLS}>Assigned to *</label>
                  <div {...guard.markGroup('owner')} className={cn(guard.badGroup('owner'), unassigned && 'pointer-events-none opacity-50')}>
                    <StaffingOwnerPicker value={unassigned ? '' : ownerId} onChange={(id) => setOwnerId(id)} />
                  </div>
                  <label className="mt-1.5 inline-flex items-center gap-2 text-xs text-muted-foreground">
                    <input type="checkbox" checked={unassigned} onChange={(e) => setUnassigned(e.target.checked)} />
                    Leave not assigned (needs an owner)
                  </label>
                  <FieldError guard={guard} field="owner" />
                </div>
              )}
            </div>
            <div className="rounded-lg border border-border/70 p-3">
              <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Estimated rates · optional</p>
              <RateFields type={stype} values={money} inputs={LEAD_MONEY_INPUTS}
                onChange={(k, v) => setMoney((m) => ({ ...m, [k]: v }))}
                preview={preview?.rows[0]} fieldProps={(k) => ({ ...guard.mark(k), className: cn(INPUT_CLS, guard.bad(k)) })}
                note={preview?.rows[0]?.monthly_profit != null && Number(positions) > 0
                  ? `Est. monthly profit ${fmtMoney(preview.rows[0].monthly_profit)} for ${positions} position${positions === '1' ? '' : 's'}.`
                  : 'Leave blank if not known yet.'} />
              {(['bill_rate', 'pay_rate', 'salary', 'fee_pct', 'project_value', 'project_cost'] as MoneyKey[]).map((k) => (
                <FieldError key={k} guard={guard} field={k} />
              ))}
            </div>
            <div>
              <label className={LABEL_CLS}>What we know</label>
              <textarea value={desc} onChange={(e) => setDesc(e.target.value)} rows={3}
                placeholder="Short notes on the need — who, what, when." className={`${INPUT_CLS} resize-none`} />
            </div>
          </div>
          <FormButtons onCancel={onClose} onSubmit={submit} busy={busy} label={editing ? 'Save changes' : 'Create lead'} />
        </DialogContent>
      </Dialog>
      <StaffingContactDialog
        open={showNewHm}
        onClose={() => setShowNewHm(false)}
        defaultAccountId={accountId}
        defaultHiringManager
        onSaved={(id) => { setHmId(id); setHmReload((k) => k + 1); }}
      />
      {/* "Something new": the ONE Staffing account create (rule 12). */}
      <StaffingAccountDialog open={showNewCompany} onClose={() => setShowNewCompany(false)}
        onSaved={(id) => { setAccountId(id); setHmId(''); }} />
    </>
  );
};

// ─── Close a lead Won → its requirements (screen 4c) ─────────────────────────
//
// The lead's win and the requirements behind it are ONE act, which is why
// this is a dialog and not a status change: a win with no requirements
// behind it is a claim rather than an outcome.

type Row = {
  title: string; staffing_type: string; positions: string; start_date: string; months: string; money: MoneyValues;
  /** Who works this role ("Working this role", 2026-12-10) - optional. */
  team: string[];
};
const blankRow = (t = '', money: MoneyValues = {}): Row => ({ title: '', staffing_type: t, positions: '1', start_date: '', months: '', money, team: [] });

export const ConvertLeadDialog = ({
  open, onClose, lead, onConverted,
}: {
  open: boolean;
  onClose: () => void;
  lead: StaffingLead;
  onConverted: (lead: StaffingLead) => void;
}) => {
  const [rows, setRows] = useState<Row[]>([blankRow()]);
  // The ENGAGEMENT's name, which is not the same thing as a role's.
  //
  // Before this field existed, the one name you typed was written to BOTH
  // levels, so every converted lead produced a requirement and a role with
  // identical names — and the second level only became visible on the detail
  // page afterwards, where "+ Add role" asks for a role name on its own.
  const [title, setTitle] = useState('');
  // Whether the first role's name has been typed by hand. Until it has, it
  // MIRRORS the engagement name: one role is the ordinary case and
  // "Mainframe Developer" is a fine name for both, so the common path is
  // still one field. It mirrors visibly rather than being copied on the
  // server, which is what made the duplication impossible to notice.
  const [roleTouched, setRoleTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  // rule 12: ONE refusal mechanism. This dialog used to carry its own —
  // `bad`/`setBad` plus a toast, a getElementById and a manual scrollIntoView
  // — which reproduced guard.block() without the accessible half: none of its
  // ~7 blockable fields rendered a <FieldError>, so a screen-reader user was
  // told nothing at all. Dynamic string keys (`convert-title-0`) are why the
  // guard is parameterised on `string` here rather than a literal union.
  const guard = useFieldGuard<string>();
  // A requirement is a CONFIRMED need: when the lead has no hiring manager
  // yet, it is picked (or added) here. Only Enterprise Account roles may go
  // without one (staffing_rules.HIRING_MANAGER_OPTIONAL_TYPES).
  const leadHasHm = !!lead.hiring_manager_contact_id;
  const [hmId, setHmId] = useState('');
  const [showNewHm, setShowNewHm] = useState(false);
  const [hmReload, setHmReload] = useState(0);
  const needsHm = rows.some((r) => r.staffing_type && r.staffing_type !== 'enterprise_account');
  // "Working this role" per role: the SAME roster and the SAME multi-select
  // the Team dialog uses (rule 12); the server stores it exactly as the Team
  // dialog would. Optional - a role can be handed to recruiting later.
  const [people, setPeople] = useState<EntityOption[]>([]);
  const [peopleLoading, setPeopleLoading] = useState(false);
  const [peopleError, setPeopleError] = useState<string | null>(null);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setPeopleLoading(true);
    setPeopleError(null);
    Staffing.team()
      .then((rows) => { if (live) setPeople(rows.map((u) => ({ id: u.id, label: u.name, hint: STAFFING_ROLE_LABEL[u.role] ?? u.role }))); })
      .catch((err) => { if (live) setPeopleError(`The team could not be loaded — ${formatApiError(err, 'try again in a moment')}`); })
      .finally(() => { if (live) setPeopleLoading(false); });
    return () => { live = false; };
  }, [open]);
  const updTeam = (i: number, ids: string[]) => setRows((p) => p.map((r, j) => (j === i ? { ...r, team: ids } : r)));

  // The lead's estimate pre-fills a row of the lead's own type.
  const leadMoney = moneyValuesFromLead(lead);
  const rowFor = (t: string) => blankRow(t, t && t === lead.staffing_type ? leadMoney : {});

  useEffect(() => {
    if (open) {
      setRows([rowFor(lead.staffing_type ?? '')]);
      // The lead's subject IS the engagement, already agreed with the client
      // ("Java backend developers"). Starting blank would make you retype it.
      setTitle(lead.subject ?? '');
      setRoleTouched(false);
      guard.clear();
      setHmId('');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, lead.staffing_type, lead.subject]);

  const total = rows.reduce((s, r) => s + (Number(r.positions) || 0), 0);
  // What the first role is called when nobody has typed one: the engagement
  // name. Only while it is untouched AND it is the only role — a second role
  // means the two levels genuinely differ and the mirror would be a lie.
  const mirrored = (i: number) => roleNameFor(i, rows[i].title, title, roleTouched, rows.length);
  const upd = (i: number, k: Exclude<keyof Row, 'money'>, v: string) => {
    if (k === 'title' && i === 0) setRoleTouched(true);
    setRows((p) => p.map((r, j) => {
      if (j !== i) return r;
      // A new type keeps nothing of the old type's rates.
      if (k === 'staffing_type') return { ...r, staffing_type: v, money: v === lead.staffing_type ? leadMoney : {} };
      return { ...r, [k]: v };
    }));
  };
  const updMoney = (i: number, k: MoneyKey, v: string) =>
    setRows((p) => p.map((r, j) => (j === i ? { ...r, money: { ...r.money, [k]: v } } : r)));
  const previewRows = rows.map((r) => ({
    staffing_type: r.staffing_type, positions: Number(r.positions) || 1,
    duration_months: Number(r.months) || null, ...moneyPayload(r.staffing_type, r.money),
  }));
  const preview = useMoneyPreview(previewRows, open);

  const submit = async () => {
    if (!leadHasHm && needsHm && !hmId) {
      guard.block('convert-hm', 'Pick the hiring manager who confirmed this need, or add one. Only Enterprise Account requirements may go without.');
      return;
    }
    if (!title.trim()) {
      guard.block('convert-title', 'Name the opportunity — the engagement this lead became, e.g. "Mainframe modernization".');
      return;
    }
    for (let i = 0; i < rows.length; i++) {
      const r = { ...rows[i], title: mirrored(i) };
      const n = Number(r.positions); const m = r.months.trim() ? Number(r.months) : null;
      const missing = r.staffing_type ? firstMissing(r.staffing_type, r.money) : null;
      const invalid = r.staffing_type ? firstInvalid(r.staffing_type, r.money) : null;
      const fail = !r.title.trim() ? ['title', 'give the requirement a name']
        : !r.staffing_type ? ['type', 'pick the type']
          : !Number.isInteger(n) || n < 1 || n > 100 ? ['positions', 'positions must be 1–100']
            : m !== null && (!Number.isInteger(m) || m < 1 || m > 120) ? ['months', 'duration must be 1–120 months']
              : invalid ? [invalid.key, `${invalid.label} must be a number of 0 or more`]
                : missing ? [missing.key, `enter the ${missing.label.replace(/ \(.*\)/, '').toLowerCase()}`] : null;
      if (fail) {
        guard.block(`convert-${fail[0]}-${i}`, `Row ${i + 1}: ${fail[1]}.`);
        return;
      }
    }
    guard.clear();
    setBusy(true);
    try {
      const saved = await Staffing.convertLead(lead.id, rows.map((r, i) => ({
        title: mirrored(i).trim(), staffing_type: r.staffing_type, positions: Number(r.positions),
        start_date: r.start_date || null, duration_months: r.months.trim() ? Number(r.months) : null,
        ...moneyPayload(r.staffing_type, r.money),
        assignee_ids: r.team,
      })), leadHasHm ? null : hmId || null, title.trim());
      toast.success(`Lead closed won · 1 opportunity · ${rows.length} requirement${rows.length === 1 ? '' : 's'} · ${total} positions`);
      onConverted(saved);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Could not close the lead as won'));
    } finally {
      setBusy(false);
    }
  };

  const cell = 'rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm outline-none focus:border-primary';

  const addRole = () => {
    // Commit the mirror before the second role arrives. The mirror is only
    // honest while there is one role, so without this the first row's name
    // would blank itself the moment you added a second — a field emptying on
    // a click you made somewhere else.
    const first = mirrored(0);
    const next = rows.length;
    setRoleTouched(true);
    setRows((p) => [
      ...p.map((r, j) => (j === 0 ? { ...r, title: first } : r)),
      rowFor(lead.staffing_type ?? ''),
    ]);
    // The new role is added at the BOTTOM while the button is at the top, so
    // bring it into view and put the cursor in its name.
    setTimeout(() => {
      const el = document.getElementById(`convert-title-${next}`) as HTMLInputElement | null;
      el?.scrollIntoView({ block: 'center', behavior: 'smooth' });
      el?.focus();
    }, 0);
  };

  return (
    <>
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[88vh] max-w-6xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Close this lead as won</DialogTitle>
          <DialogDescription>The lead becomes one opportunity, with a requirement for each kind of person it needs. Each requirement can be a different type; the rate fields follow the type.</DialogDescription>
        </DialogHeader>
        {/* 2026-12-10: the actions sit in a bar PINNED to the top of the form -
            with several roles the old bottom row meant scrolling down to add
            another role or to finish. */}
        <div className="sticky -top-6 z-10 -mx-6 flex flex-wrap items-center gap-3 border-b border-border bg-background px-6 py-3"
          data-testid="convert-actions">
          <div className="mr-auto text-sm font-medium" data-testid="convert-summary">
            {[
              `1 opportunity · ${rows.length} requirement${rows.length === 1 ? '' : 's'} · ${total} position${total === 1 ? '' : 's'}`,
              preview?.total.monthly_profit ? `est. ${fmtMoney(preview.total.monthly_profit)} profit / month` : null,
              preview?.total.hiring_fees ? `+ ${fmtMoney(preview.total.hiring_fees)} hiring fees` : null,
            ].filter(Boolean).join(' · ')}
          </div>
          <button type="button" onClick={addRole} disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium hover:bg-accent disabled:opacity-50">
            <Plus className="h-3.5 w-3.5" /> Add requirement
          </button>
          <button type="button" onClick={onClose} disabled={busy}
            className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          <button type="button" onClick={submit} disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
            {busy ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</> : 'Close Won'}
          </button>
        </div>
        <div>
          <label htmlFor="convert-title" className={LABEL_CLS}>Opportunity name *</label>
          {/* 255, because a title column is 255 and a lead SUBJECT may be
              500 — the field is prefilled from one and saved into the other,
              so without this a long subject would be refused by the server
              over a name the user never typed. */}
          <input id="convert-title" value={title} maxLength={255}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="e.g. Mainframe modernization" {...guard.mark('convert-title')}
            className={cn(cell, 'w-full max-w-md', guard.bad('convert-title'))} />
          <p className="mt-1 text-xs text-muted-foreground">
            The engagement, carried over from the lead. The requirements below sit under it — add one per kind of person needed.
          </p>
        </div>
        {!leadHasHm && (
          <div id="convert-hm" data-testid="convert-hiring-manager"
            {...guard.markGroup('convert-hm')}
            className={cn('rounded-lg border border-amber-500/40 bg-amber-500/5 p-3', guard.badGroup('convert-hm'))}>
            <label className={LABEL_CLS}>Hiring manager{needsHm ? ' *' : ''}</label>
            <div className="max-w-md">
              <HiringManagerPicker accountId={lead.account_id} value={hmId} reloadKey={hmReload}
                onChange={(id) => { setHmId(id); if (guard.isBlocked('convert-hm')) guard.clear(); }}
                onAddNew={lead.account_id ? () => setShowNewHm(true) : undefined} />
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              This lead has no hiring manager yet. Pick the person who confirmed the need — they are saved on the lead too.
              {needsHm ? '' : ' Optional here, because every requirement is Enterprise Account.'}
            </p>
          </div>
        )}
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-wide text-muted-foreground">
              <th className="w-10 py-1.5 font-medium"><span className="sr-only">Requirement number</span></th>
              <th className="py-1.5 font-medium">Requirement</th>
              <th className="py-1.5 font-medium">Type</th>
              <th className="w-20 py-1.5 text-right font-medium">Positions</th>
              <th className="w-36 py-1.5 font-medium">Start</th>
              <th className="w-20 py-1.5 font-medium">Months</th>
              <th className="py-1.5 font-medium">Rates</th>
              <th className="py-1.5 font-medium">Profit (auto)</th>
              <th className="w-8" />
            </tr>
          </thead>
            {/* 2026-12-10: each role is its OWN block - a numbered badge
                spanning both its lines, alternating shading, and a heavier rule
                between roles - so "which line belongs to which role" is never
                a question once there are two or more. */}
            {rows.map((r, i) => (
              <tbody key={i} data-testid={`convert-role-${i}`}
                className={cn('border-t-2 border-border', i % 2 === 1 && 'bg-muted/40')}>
              <tr className="align-top" data-testid={`convert-row-${i}`}>
                <td rowSpan={2} className="py-2 pl-1 pr-2 align-top">
                  <span className="mt-1 flex h-7 w-7 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground"
                    title={`Requirement ${i + 1}`} aria-label={`Requirement ${i + 1}`} data-testid={`convert-role-badge-${i}`}>
                    {i + 1}
                  </span>
                </td>
                <td className="py-2 pr-2">
                  <input id={`convert-title-${i}`} value={mirrored(i)} onChange={(e) => upd(i, 'title', e.target.value)}
                    placeholder="e.g. Mainframe Developer" {...guard.mark(`convert-title-${i}`)}
                    className={cn(cell, 'w-full', guard.bad(`convert-title-${i}`))} />
                </td>
                <td className="py-2 pr-2">
                  <select id={`convert-type-${i}`} value={r.staffing_type} onChange={(e) => upd(i, 'staffing_type', e.target.value)}
                    {...guard.mark(`convert-type-${i}`)} className={cn(cell, 'w-full', guard.bad(`convert-type-${i}`))}>
                    <option value="">Select…</option>
                    {STAFFING_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
                  </select>
                </td>
                <td className="py-2 pr-2">
                  <input id={`convert-positions-${i}`} type="number" min={1} max={100} value={r.positions}
                    onChange={(e) => upd(i, 'positions', e.target.value)} {...guard.mark(`convert-positions-${i}`)}
                    className={cn(cell, 'w-full text-right', guard.bad(`convert-positions-${i}`))} />
                </td>
                <td className="py-2 pr-2">
                  <input type="date" value={r.start_date} onChange={(e) => upd(i, 'start_date', e.target.value)} className={cn(cell, 'w-full')} />
                </td>
                <td className="py-2 pr-2">
                  <input id={`convert-months-${i}`} type="number" min={1} max={120} value={r.months} placeholder="12"
                    onChange={(e) => upd(i, 'months', e.target.value)} {...guard.mark(`convert-months-${i}`)}
                    className={cn(cell, 'w-full', guard.bad(`convert-months-${i}`))} />
                </td>
                <td className="py-2 pr-2">
                  <div className="flex gap-1.5">
                    {(MONEY_INPUTS[r.staffing_type] ?? []).map((f) => (
                      <input key={f.key} id={`convert-${f.key}-${i}`} type="number" min={0} step="any" inputMode="decimal"
                        aria-label={`Row ${i + 1} ${f.label}`} title={f.label} placeholder={f.label.replace(/ \(.*\)/, '')}
                        value={r.money[f.key] ?? ''} onChange={(e) => updMoney(i, f.key, e.target.value)}
                        {...guard.mark(`convert-${f.key}-${i}`)}
                        className={cn(cell, 'w-28', guard.bad(`convert-${f.key}-${i}`))} />
                    ))}
                    {!r.staffing_type && <span className="py-1.5 text-xs text-muted-foreground">Pick a type</span>}
                  </div>
                </td>
                <td className="whitespace-nowrap py-2 pr-2 font-semibold text-emerald-700 dark:text-emerald-400" data-testid={`convert-profit-${i}`}>
                  {previewLabel(r.staffing_type, preview?.rows[i])}
                </td>
                <td className="py-2 text-right">
                  {rows.length > 1 && (
                    <button type="button" aria-label={`Remove row ${i + 1}`} onClick={() => setRows((p) => p.filter((_, j) => j !== i))}
                      className="text-muted-foreground hover:text-destructive"><Trash2 className="h-4 w-4" /></button>
                  )}
                </td>
              </tr>
              <tr data-testid={`convert-team-row-${i}`}>
                <td colSpan={8} className="pb-3 pr-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <label htmlFor={`convert-team-${i}`} className="text-xs font-medium text-muted-foreground">
                      Working this requirement
                    </label>
                    <div className="min-w-[16rem] max-w-md flex-1">
                      <MultiSelectField id={`convert-team-${i}`} value={r.team} onChange={(ids) => updTeam(i, ids)}
                        options={people} loading={peopleLoading} error={peopleError}
                        placeholder="Nobody yet - optional" emptyMessage="No Talent Solutions users yet."
                        maxChips={3} contentClassName="min-w-[20rem]" testid={`convert-team-${i}`} />
                    </div>
                  </div>
                </td>
              </tr>
              </tbody>
            ))}
        </table>
        <p className="text-xs text-muted-foreground">
          Each requirement carries its own type, rates and stage. Account, hiring manager and owner carry over from the lead.
        </p>
        {/* The accessible half of every refusal in this dialog. One instance is
            enough and is not a shortcut: the guard blocks exactly one field at
            a time, and this renders under THAT field's errorId, which is what
            its `aria-describedby` points at. A per-cell copy would be dead
            markup for every row but one, and the row fields are dynamic
            (`convert-title-0`), so there is no fixed set to enumerate. */}
        {guard.blocked && <FieldError guard={guard} field={guard.blocked.field} />}
      </DialogContent>
    </Dialog>
    <StaffingContactDialog
      open={showNewHm}
      onClose={() => setShowNewHm(false)}
      defaultAccountId={lead.account_id ?? undefined}
      defaultHiringManager
      onSaved={(id) => { setHmId(id); setHmReload((k) => k + 1); if (guard.isBlocked('convert-hm')) guard.clear(); }}
    />
    </>
  );
};

// ─── Requirement (create one / edit) ─────────────────────────────────────────

export const RequirementDialog = ({
  open, onClose, onSaved, requirement, defaultAccountId, leadId,
}: {
  open: boolean;
  onClose: () => void;
  onSaved: (r: StaffingRequirement) => void;
  requirement?: StaffingRequirement | null;
  defaultAccountId?: string;
  /** Add a requirement to a lead that is already Closed Won. */
  leadId?: string;
}) => {
  const { user } = useAuth();
  const editing = !!requirement?.id;
  const [accountId, setAccountId] = useState('');
  const [hmId, setHmId] = useState('');
  const [title, setTitle] = useState('');
  // The first role's name, which is NOT the engagement's. Until it is typed
  // it mirrors `title` (see the field below). Create only: this dialog edits
  // the ENGAGEMENT, and a role's own name, type and rates are edited on the
  // role itself.
  const [roleTitle, setRoleTitle] = useState('');
  const [roleTouched, setRoleTouched] = useState(false);
  const [stype, setStype] = useState('');
  const [positions, setPositions] = useState('1');
  const [start, setStart] = useState('');
  const [months, setMonths] = useState('');
  const [location, setLocation] = useState('');
  const [mode, setMode] = useState('');
  const [skills, setSkills] = useState('');
  const [ownerId, setOwnerId] = useState('');
  const [desc, setDesc] = useState('');
  const [busy, setBusy] = useState(false);
  const [money, setMoney] = useState<MoneyValues>({});
  const guard = useFieldGuard<'account' | 'title' | 'role' | 'type' | 'positions' | 'months' | 'owner' | 'hm' | MoneyKey>();
  const preview = useMoneyPreview(
    [{ staffing_type: stype, positions: Number(positions) || 1, duration_months: Number(months) || null, ...moneyPayload(stype, money) }],
    open && !!stype,
  );

  useEffect(() => {
    if (!open) return;
    const r = requirement;
    setMoney(moneyValuesFrom(r));
    setAccountId(r?.account_id ?? defaultAccountId ?? '');
    setHmId(r?.hiring_manager_contact_id ?? '');
    setTitle(r?.title ?? '');
    setRoleTitle('');
    setRoleTouched(false);
    setStype(r?.staffing_type ?? '');
    setPositions(r ? String(r.positions_total) : '1');
    setStart(r?.start_date ?? '');
    setMonths(r?.duration_months ? String(r.duration_months) : '');
    setLocation(r?.location ?? '');
    setMode(r?.work_mode ?? '');
    setSkills(r?.skills ?? '');
    setOwnerId(r?.owner_user_id ?? user?.id ?? '');
    setDesc(r?.description ?? '');
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, requirement, defaultAccountId]);

  const submit = async () => {
    if (!leadId && !editing && !accountId) return guard.block('account', 'Pick the client account.');
    if (!title.trim()) {
      return guard.block('title', editing
        ? 'Give the opportunity a name.'
        : 'Name the opportunity — the engagement, e.g. "Mainframe modernization".');
    }
    const role = roleNameFor(0, roleTitle, title, roleTouched, 1).trim();
    if (!editing && !role) return guard.block('role', 'Name the requirement — "QA Engineer", not "Requirement 2".');
    if (!stype) return guard.block('type', 'Pick the opportunity type.');
    // A confirmed need has someone who confirmed it — only Enterprise Account
    // may go without (staffing_rules.HIRING_MANAGER_OPTIONAL_TYPES).
    if (!leadId && !hmId && stype !== 'enterprise_account') {
      return guard.block('hm', 'Pick the hiring manager who confirmed this need. Only Enterprise Account opportunities may go without one.');
    }
    const n = Number(positions);
    if (!editing && (!Number.isInteger(n) || n < 1 || n > 100)) return guard.block('positions', 'Positions must be between 1 and 100.');
    const m = months.trim() ? Number(months) : null;
    if (m !== null && (!Number.isInteger(m) || m < 1 || m > 120)) return guard.block('months', 'Duration must be 1–120 months.');
    if (!editing && !ownerId) return guard.block('owner', 'Pick who owns this opportunity.');
    const invalid = firstInvalid(stype, money);
    if (invalid) return guard.block(invalid.key, `${invalid.label} must be a number of 0 or more.`);
    const missing = firstMissing(stype, money);
    if (missing) return guard.block(missing.key, `Enter the ${missing.label.replace(/ \(.*\)/, '').toLowerCase()} — it is how this opportunity's profit is worked out.`);
    guard.clear();
    setBusy(true);
    const common = {
      title: title.trim(), staffing_type: stype, location: location.trim() || null, work_mode: mode || null,
      skills: skills.trim() || null, description: desc.trim() || null, start_date: start || null, duration_months: m,
      ...moneyPayload(stype, money),
    };
    try {
      const saved = editing
        ? await Staffing.updateRequirement(requirement!.id, { ...common, hiring_manager_contact_id: hmId || null })
        : await Staffing.createRequirement({
            // `title` names the ENGAGEMENT; the role sits beneath it in
            // `roles`. Sending one flat name, as this did before, had the
            // server write it to both levels.
            title: title.trim(),
            roles: [{ ...common, title: role, positions: n }],
            account_id: leadId ? null : accountId, lead_id: leadId ?? null,
            hiring_manager_contact_id: hmId || null, owner_user_id: ownerId || null,
          });
      toast.success(editing ? 'Opportunity updated' : `Opportunity ${saved.short_id} created`);
      onSaved(saved);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, editing ? 'Could not update the opportunity' : 'Could not create the opportunity'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[88vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit ${requirement?.short_id}` : 'New opportunity'}</DialogTitle>
          <DialogDescription>A confirmed need for one requirement, with a number of positions.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {!leadId && (
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={LABEL_CLS}>Account *</label>
                <div {...guard.markGroup('account')} className={cn(guard.badGroup('account'))}>
                  <AccountPicker value={accountId} disabled={editing}
                    onChange={(id) => { setAccountId(id); setHmId(''); }} clearable={false} />
                </div>
                <FieldError guard={guard} field="account" />
              </div>
              <div>
                <label className={LABEL_CLS}>Hiring manager{stype === 'enterprise_account' ? '' : ' *'}</label>
                <div {...guard.markGroup('hm')} className={cn(guard.badGroup('hm'))}>
                  <HiringManagerPicker accountId={accountId || null} value={hmId} onChange={(id) => setHmId(id)} />
                </div>
                <FieldError guard={guard} field="hm" />
              </div>
            </div>
          )}
          {/* The ENGAGEMENT and the ROLE are two names, not one.
              This was a single "Role *" field whose value the server wrote to
              BOTH levels, so every requirement held a role of the same name —
              and the second level only appeared on the detail page afterwards,
              where "+ Add role" asks for a role name on its own. */}
          <div>
            <label htmlFor="req-title" className={LABEL_CLS}>Opportunity name *</label>
            <input id="req-title" value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)}
              {...guard.mark('title')} placeholder="e.g. Mainframe modernization"
              className={cn(INPUT_CLS, guard.bad('title'))} />
            <p className="mt-1 text-xs text-muted-foreground">
              {editing
                ? 'The engagement. A requirement’s own name, type and rates are edited on that requirement.'
                : 'The engagement. The requirement below sits under it — add more requirements once it exists.'}
            </p>
            <FieldError guard={guard} field="title" />
          </div>
          <div className="grid grid-cols-6 gap-3">
            {/* CREATE only. A requirement that exists has roles of its own, each
                with its own name — editing one here would be editing which?
                Rendering it disabled, showing the ENGAGEMENT's name in a field
                labelled "Role", would restate the very confusion this split
                removed. The role list on the detail page is where a role is
                renamed. */}
            {!editing && (
              <div className="col-span-3">
                <label htmlFor="req-role" className={LABEL_CLS}>Requirement *</label>
                {/* Follows the requirement name until it is typed: one role is
                    the ordinary case, and making you write the same words twice
                    is the friction this split set out to remove. It mirrors
                    VISIBLY — the server copying it silently is what made the
                    duplication impossible to notice. */}
                <input id="req-role" value={roleNameFor(0, roleTitle, title, roleTouched, 1)}
                  onChange={(e) => { setRoleTouched(true); setRoleTitle(e.target.value); }}
                  {...guard.mark('role')} placeholder="e.g. Mainframe Developer"
                  className={cn(INPUT_CLS, guard.bad('role'))} />
                <FieldError guard={guard} field="role" />
              </div>
            )}
            <div className={editing ? 'col-span-5' : 'col-span-2'}>
              <label className={LABEL_CLS}>Type *</label>
              <select value={stype} onChange={(e) => { setStype(e.target.value); setMoney({}); }} {...guard.mark('type')} className={INPUT_CLS}>
                <option value="">Select…</option>
                {STAFFING_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
              <FieldError guard={guard} field="type" />
            </div>
            <div>
              <label className={LABEL_CLS}>Positions *</label>
              <input type="number" min={1} max={100} value={positions} disabled={editing}
                onChange={(e) => setPositions(e.target.value)} {...guard.mark('positions')} className={INPUT_CLS} />
              <FieldError guard={guard} field="positions" />
            </div>
          </div>
          {editing && (
            <p className="text-xs text-muted-foreground">Positions are added with Reopen, so won and lost positions are never rewritten.</p>
          )}
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className={LABEL_CLS}>Start</label>
              <input type="date" value={start} onChange={(e) => setStart(e.target.value)} className={INPUT_CLS} />
            </div>
            <div>
              <label className={LABEL_CLS}>Duration (months)</label>
              <input type="number" min={1} max={120} value={months} onChange={(e) => setMonths(e.target.value)}
                {...guard.mark('months')} placeholder="e.g. 12" className={INPUT_CLS} />
              <FieldError guard={guard} field="months" />
            </div>
            <div>
              <label className={LABEL_CLS}>Work mode</label>
              <select value={mode} onChange={(e) => setMode(e.target.value)} className={INPUT_CLS}>
                <option value="">—</option>
                {WORK_MODES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={LABEL_CLS}>Location</label>
              <input value={location} onChange={(e) => setLocation(e.target.value)} placeholder="e.g. Dallas, TX" className={INPUT_CLS} />
            </div>
            <div>
              <label className={LABEL_CLS}>Skills (comma separated)</label>
              <input value={skills} onChange={(e) => setSkills(e.target.value)} placeholder="e.g. COBOL, DB2, CICS" className={INPUT_CLS} />
            </div>
          </div>
          <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/5 p-3" data-testid="requirement-rates">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Rates</p>
            <RateFields type={stype} values={money} onChange={(k, v) => setMoney((x) => ({ ...x, [k]: v }))}
              preview={preview?.rows[0]} fieldProps={(k) => ({ ...guard.mark(k), className: cn(INPUT_CLS, guard.bad(k)) })}
              note={stype === 'sow_package'
                ? 'An SOW is one price for the whole project; set the duration to see its profit per month.'
                : preview?.rows[0]?.monthly_profit != null
                  ? `Est. monthly profit ${fmtMoney(preview.rows[0].monthly_profit)} if all ${positions || 1} position${positions === '1' ? '' : 's'} are filled.`
                  : stype === 'full_time' ? 'The fee is earned once per hire.' : undefined} />
            {(['bill_rate', 'pay_rate', 'vms_fee_pct', 'salary', 'fee_pct', 'project_value', 'project_cost'] as MoneyKey[]).map((k) => (
              <FieldError key={k} guard={guard} field={k} />
            ))}
          </div>
          {!editing && (
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className={LABEL_CLS}>Owner *</label>
                <div {...guard.markGroup('owner')} className={cn(guard.badGroup('owner'))}>
                  <StaffingOwnerPicker value={ownerId} onChange={(id) => setOwnerId(id)} />
                </div>
                <FieldError guard={guard} field="owner" />
              </div>
            </div>
          )}
          <div>
            <label className={LABEL_CLS}>Notes</label>
            <textarea value={desc} onChange={(e) => setDesc(e.target.value)} rows={2} className={`${INPUT_CLS} resize-none`} />
          </div>
        </div>
        <FormButtons onCancel={onClose} onSubmit={submit} busy={busy} label={editing ? 'Save changes' : 'Create opportunity'} />
      </DialogContent>
    </Dialog>
  );
};

// ─── Reopen a requirement ("if a closed requirement comes back") ─────────────

export const ReopenRequirementDialog = ({
  open, onClose, onSave,
}: { open: boolean; onClose: () => void; onSave: (count: number, reason: string) => Promise<void> }) => {
  const [count, setCount] = useState('1');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<'count' | 'reason'>();
  useEffect(() => { if (open) { setCount('1'); setReason(''); guard.clear(); } // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const submit = async () => {
    const n = Number(count);
    if (!Number.isInteger(n) || n < 1 || n > 100) return guard.block('count', 'Enter a whole number between 1 and 100.');
    if (!reason.trim()) return guard.block('reason', 'Say why the opportunity is coming back.');
    guard.clear();
    setBusy(true);
    try { await onSave(n, reason.trim()); onClose(); }
    catch (err) { toast.error(formatApiError(err, 'Could not reopen the opportunity')); }
    finally { setBusy(false); }
  };
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Reopen opportunity</DialogTitle>
          <DialogDescription>Add open positions. Won and lost positions stay exactly as they are.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div>
            <label className={LABEL_CLS}>New positions *</label>
            <input type="number" min={1} max={100} value={count} onChange={(e) => setCount(e.target.value)}
              {...guard.mark('count')} className={INPUT_CLS} />
            <FieldError guard={guard} field="count" />
          </div>
          <div>
            <label className={LABEL_CLS}>Reason *</label>
            <input value={reason} onChange={(e) => setReason(e.target.value)} {...guard.mark('reason')}
              placeholder="e.g. Client asked for one more developer" className={INPUT_CLS} />
            <FieldError guard={guard} field="reason" />
          </div>
        </div>
        <FormButtons onCancel={onClose} onSubmit={submit} busy={busy} label="Reopen" />
      </DialogContent>
    </Dialog>
  );
};
