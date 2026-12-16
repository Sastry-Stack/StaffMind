/**
 * CreateContactModal — extracted verbatim from pages/Contacts.tsx so it's
 * importable from ContactEditDrawer.tsx (the Contacts grid's row-action
 * "Edit details" needs the same form outside the page). Already served
 * both create AND edit via the `isEdit`/`source` props before this move —
 * that part already followed CLAUDE.md rule 12 (one form, no parallel
 * edit implementation). This is a pure extraction: same markup, same
 * behavior, same bespoke account/owner picker dropdowns (not the shared
 * EntityPicker) — that debt is tracked separately (task_027c84d5),
 * intentionally not touched here to keep this a low-risk move.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, Search, Building, Plus, UserMinus, Calendar } from 'lucide-react';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import type { UserDirectoryItem } from '@/lib/api/endpoints';
import type { Contact } from '@/lib/types';
import {
  type AccountPickerItem,
  ROLE_OPTIONS,
  LIFECYCLE_OPTIONS,
  LEAD_STATUS_BY_LIFECYCLE,
  PREFERRED_CHANNEL_OPTIONS,
} from './contactFormShared';

export const CreateContactModal = ({
  source,
  isEdit = false,
  submitting = false,
  accounts,
  loadingAccounts,
  users,
  loadingUsers,
  ownerLockedReason = null,
  defaultOwnerId,
  onClose,
  onSubmit,
}: {
  source?: Contact | null;
  isEdit?: boolean;
  /** In-flight guard — a double-click on Create used to POST twice and
   *  mint duplicate contacts (every other create surface disables while
   *  busy). */
  submitting?: boolean;
  accounts: AccountPickerItem[] | null;
  loadingAccounts: boolean;
  users: UserDirectoryItem[] | null;
  loadingUsers: boolean;
  /** Set when this caller may NOT reassign — the picker is replaced by this
   *  sentence. Null (the default) keeps the picker, so the create flow and
   *  every manager are unaffected. */
  ownerLockedReason?: string | null;
  defaultOwnerId: string | null;
  onClose: () => void;
  onSubmit: (e: React.FormEvent<HTMLFormElement>, opts: { addAnother?: boolean }) => void;
}) => {
  // `source` pre-populates the form. isEdit → PATCH the same contact (heading +
  // button + email prefill change); otherwise `source` means Clone (new record).
  const isClone = !!source && !isEdit;

  // Account picker state — replaces the raw UUID input. Selecting a row
  // stores both the id (submitted via hidden input) and the display name
  // (rendered as the picker's current value).
  const [selectedAccountId, setSelectedAccountId] = useState<string>(source?.accountId ?? '');
  const [accountPickerOpen, setAccountPickerOpen] = useState(false);
  const [accountQuery, setAccountQuery]           = useState('');
  // Inline "+ New account" (rule 11 whole-scenario / rule 12 shared component):
  // a contact for a company not yet in the StaffMind must NOT dead-end. Newly created
  // accounts are held locally and merged into the picker so they're immediately
  // selectable without a round-trip.
  const [showNewAccount, setShowNewAccount] = useState(false);
  const [extraAccounts, setExtraAccounts] = useState<AccountPickerItem[]>([]);
  const mergedAccounts = useMemo(
    () => [...extraAccounts, ...(accounts ?? [])],
    [extraAccounts, accounts],
  );
  const pickerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (accountPickerOpen && pickerRef.current && !pickerRef.current.contains(e.target as Node)) {
        setAccountPickerOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [accountPickerOpen]);

  const selectedAccount = useMemo(
    () => mergedAccounts.find((a) => a.id === selectedAccountId) ?? null,
    [mergedAccounts, selectedAccountId],
  );

  const filteredAccounts = useMemo(() => {
    const q = accountQuery.trim().toLowerCase();
    const list = q
      ? mergedAccounts.filter((a) =>
          `${a.name} ${a.domain ?? ''} ${a.industry ?? ''}`.toLowerCase().includes(q),
        )
      : mergedAccounts;
    return [...list].sort((a, b) => a.name.localeCompare(b.name));
  }, [mergedAccounts, accountQuery]);

  // Lifecycle stage drives the Lead status dropdown — cascading select.
  // When the lifecycle changes, lead_status is reset to "" if the currently
  // chosen value isn't valid for the new bucket.
  const [draftLifecycle, setDraftLifecycle]   = useState<string>(source?.lifecycleStage ?? '');
  const [draftLeadStatus, setDraftLeadStatus] = useState<string>(source?.contactLeadStatus ?? '');
  const leadStatusBucket = useMemo(
    () => draftLifecycle ? LEAD_STATUS_BY_LIFECYCLE[draftLifecycle] ?? [] : [],
    [draftLifecycle],
  );
  useEffect(() => {
    if (!draftLeadStatus) return;
    if (!leadStatusBucket.some((o) => o.value === draftLeadStatus)) {
      setDraftLeadStatus('');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftLifecycle]);

  // Owner picker — same searchable-dropdown pattern as the account picker.
  const [selectedOwnerId, setSelectedOwnerId] = useState<string>(
    source?.ownerUserId ?? defaultOwnerId ?? '',
  );
  const [ownerPickerOpen, setOwnerPickerOpen] = useState(false);
  const [ownerQuery, setOwnerQuery]           = useState('');
  const ownerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ownerPickerOpen && ownerRef.current && !ownerRef.current.contains(e.target as Node)) {
        setOwnerPickerOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [ownerPickerOpen]);
  const selectedOwner = useMemo(
    () => users?.find((u) => u.id === selectedOwnerId) ?? null,
    [users, selectedOwnerId],
  );
  const filteredOwners = useMemo(() => {
    if (!users) return [];
    const q = ownerQuery.trim().toLowerCase();
    const list = q
      ? users.filter((u) => `${u.full_name} ${u.email}`.toLowerCase().includes(q))
      : users;
    return [...list].sort((a, b) => a.full_name.localeCompare(b.full_name));
  }, [users, ownerQuery]);

  // Last interaction date pre-fills from the stored value (Edit / Clone) but
  // defaults BLANK on a fresh create — auto-filling "today" fabricated a
  // touchpoint that never happened. The field stays visible + optional.
  const defaultInteractionDate = source?.lastInteractionAt
    ? source.lastInteractionAt.slice(0, 10)
    : '';

  // Split source.name into first/last for Clone pre-fill.
  const sourceParts = (source?.name ?? '').trim().split(/\s+/);
  const sourceFirst = sourceParts[0] ?? '';
  const sourceLast  = sourceParts.slice(1).join(' ');

  // Track whether the next submit is "Create and add another". Set on
  // button click via a ref so the value is synchronous and available in
  // the form's onSubmit handler.
  const addAnotherRef = useRef(false);

  return (
    <Sheet open onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent
        side="right"
        className="flex w-full flex-col gap-0 overflow-hidden border-l border-border bg-card p-0 sm:w-[640px] sm:max-w-none lg:w-1/2"
      >
        {/* Sticky header — matches the HubSpot Create-Contact panel pattern:
            simple title only, divider line, no subtitle, built-in X on the right. */}
        <SheetHeader className="border-b border-border px-6 py-4 pr-12 text-left">
          <SheetTitle className="truncate text-lg font-bold">
            {isEdit ? `Edit ${source!.name}` : isClone ? `Clone "${source!.name}"` : 'Create Contact'}
          </SheetTitle>
        </SheetHeader>

        {/* Scrollable form — flat single column, no section headers, generous
            spacing between fields. Order matches the HubSpot reference:
            Email → First name → Last name → Contact owner → Job title →
            then the additional fields below. */}
        <form
          id="create-contact-form"
          onSubmit={(e) => onSubmit(e, { addAnother: addAnotherRef.current })}
          className="flex-1 overflow-y-auto px-6 py-5 space-y-4"
        >
          {/* Row 1 — First / Last name (the primary identifier — highlighted). */}
          <div className="grid grid-cols-2 gap-3 rounded-lg border border-primary/30 bg-primary/5 p-3">
            <div>
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-primary">First name *</label>
              <input
                autoFocus
                name="first_name"
                required
                defaultValue={sourceFirst}
                className="h-10 w-full rounded-md border border-primary/40 bg-background px-3 text-base font-semibold outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-primary">Last name *</label>
              <input
                name="last_name"
                required
                defaultValue={sourceLast}
                className="h-10 w-full rounded-md border border-primary/40 bg-background px-3 text-base font-semibold outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
              />
            </div>
          </div>

          {/* Row 2 — Email / Phone */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Email *</label>
              <input
                name="email"
                type="email"
                required
                defaultValue={isEdit ? (source?.email ?? '') : ''}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
                placeholder={isClone ? 'New email (must differ from source)' : ''}
              />
            </div>
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Phone number</label>
              <input
                name="phone"
                defaultValue={source?.phone ?? ''}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
                placeholder="+1 555-0123"
              />
            </div>
          </div>

          {/* Row 3 — Job title / Contact owner */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Job title</label>
              <input
                name="title"
                defaultValue={source?.title ?? ''}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
              />
            </div>
            <div ref={ownerRef} className="relative">
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Contact owner</label>
            {ownerLockedReason ? (
              /* LOCKED, AND IT SAYS SO. Previously this rendered an empty
                 picker beside a red "Failed to load user directory" — an
                 error for a rule, which reads as the product being broken.
                 No hidden input either: the owner is simply not submitted,
                 so the save carries no reassignment at all. */
              <>
                <div
                  className="flex h-10 w-full items-center rounded-md border border-input bg-muted/40 px-3 text-sm text-muted-foreground"
                  data-testid="owner-locked"
                >
                  Unchanged
                </div>
                <p className="mt-1 text-xs text-muted-foreground">{ownerLockedReason}</p>
              </>
            ) : (
            <>
            <button
              type="button"
              onClick={() => setOwnerPickerOpen((v) => !v)}
              className="flex h-10 w-full items-center justify-between rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
            >
              {selectedOwner ? (
                <span className="flex items-center gap-2 min-w-0">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold uppercase">
                    {selectedOwner.full_name.split(/\s+/).map((s) => s[0] ?? '').join('').slice(0, 2)}
                  </span>
                  <span className="truncate">{selectedOwner.full_name}</span>
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {loadingUsers ? 'Loading users…' : 'No specific owner'}
                </span>
              )}
              <ChevronDown className="h-3.5 w-3.5 opacity-70" />
            </button>
            <input type="hidden" name="owner_user_id" value={selectedOwnerId} />
            {ownerPickerOpen && (
              <div className="absolute left-0 right-0 top-full z-30 mt-1 overflow-hidden rounded-md border border-border bg-card shadow-md">
                <div className="border-b border-border p-2">
                  <div className="relative">
                    <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                    <input
                      autoFocus
                      value={ownerQuery}
                      onChange={(e) => setOwnerQuery(e.target.value)}
                      placeholder="Search users…"
                      className="h-8 w-full rounded-md border border-input bg-background pl-8 pr-2 text-xs outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => { setSelectedOwnerId(''); setOwnerPickerOpen(false); setOwnerQuery(''); }}
                  className="flex w-full items-center gap-2 border-b border-border px-3 py-2 text-left text-xs hover:bg-accent"
                >
                  <UserMinus className="h-3.5 w-3.5 text-muted-foreground" /> No specific owner (use current user)
                </button>
                <div className="max-h-60 overflow-y-auto">
                  {loadingUsers ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">Loading users…</p>
                  ) : !users || users.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">No users available.</p>
                  ) : filteredOwners.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">No users match "{ownerQuery}".</p>
                  ) : filteredOwners.map((u) => {
                    const initials = u.full_name.split(/\s+/).map((s) => s[0] ?? '').join('').slice(0, 2).toUpperCase();
                    return (
                      <button
                        type="button"
                        key={u.id}
                        onClick={() => { setSelectedOwnerId(u.id); setOwnerPickerOpen(false); setOwnerQuery(''); }}
                        className={`flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-accent ${selectedOwnerId === u.id ? 'bg-accent/50' : ''}`}
                        title={u.email}
                      >
                        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold uppercase">
                          {initials}
                        </span>
                        <span className="truncate font-medium">{u.full_name}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            </>
            )}
            </div>
          </div>

          {/* Row 4 — Primary company (full width — picker dropdown is wide) */}
          <div ref={pickerRef} className="relative">
            <label className="mb-1.5 block text-sm font-semibold text-foreground">Primary company *</label>
            <button
              type="button"
              onClick={() => setAccountPickerOpen((v) => !v)}
              className="flex h-10 w-full items-center justify-between rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
              aria-haspopup="listbox"
              aria-expanded={accountPickerOpen}
            >
              {selectedAccount ? (
                <span className="flex items-center gap-2 min-w-0">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-[#ff7a59]/15 text-[#ff7a59]">
                    <Building className="h-3 w-3" />
                  </span>
                  <span className="truncate">{selectedAccount.name}</span>
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {loadingAccounts ? 'Loading accounts…' : 'Search and select an account'}
                </span>
              )}
              <ChevronDown className="h-3.5 w-3.5 opacity-70" />
            </button>
            <input type="hidden" name="account_id" value={selectedAccountId} required />
            {accountPickerOpen && (
              <div className="absolute left-0 right-0 top-full z-30 mt-1 overflow-hidden rounded-md border border-border bg-card shadow-md">
                <div className="border-b border-border p-2">
                  <div className="relative">
                    <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                    <input
                      autoFocus
                      value={accountQuery}
                      onChange={(e) => setAccountQuery(e.target.value)}
                      placeholder="Search by name, domain, industry…"
                      className="h-8 w-full rounded-md border border-input bg-background pl-8 pr-2 text-xs outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                </div>
                <div className="max-h-60 overflow-y-auto">
                  {loadingAccounts ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">Loading accounts…</p>
                  ) : !accounts || accounts.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">No accounts available.</p>
                  ) : filteredAccounts.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">No accounts match "{accountQuery}".</p>
                  ) : filteredAccounts.map((a) => (
                    <button
                      type="button"
                      key={a.id}
                      onClick={() => {
                        setSelectedAccountId(a.id);
                        setAccountPickerOpen(false);
                        setAccountQuery('');
                      }}
                      className={`flex w-full flex-col items-start gap-0.5 px-3 py-2 text-left text-xs hover:bg-accent ${selectedAccountId === a.id ? 'bg-accent/50' : ''}`}
                    >
                      <span className="font-medium">{a.name}</span>
                      <span className="text-xs text-muted-foreground">
                        {[a.domain, a.industry, a.region_name].filter(Boolean).join(' · ') || ' '}
                      </span>
                    </button>
                  ))}
                </div>
                {/* Whole-scenario: never dead-end on a company not yet in the
                    StaffMind — the shared inline "+ New account" (rule 12). */}
                <button
                  type="button"
                  onClick={() => { setAccountPickerOpen(false); setShowNewAccount(true); }}
                  className="flex w-full items-center gap-2 border-t border-border px-3 py-2 text-left text-xs font-medium text-primary hover:bg-accent"
                >
                  <Plus className="h-3.5 w-3.5" /> New account
                </button>
              </div>
            )}
            <AccountQuickCreateModal
              open={showNewAccount}
              onClose={() => setShowNewAccount(false)}
              onCreated={(acct) => {
                const row: AccountPickerItem = {
                  id: acct.id,
                  name: acct.name,
                  domain: (acct as { domain?: string | null }).domain ?? null,
                  region_name: (acct as { regionName?: string | null; region_name?: string | null }).regionName
                    ?? (acct as { region_name?: string | null }).region_name ?? null,
                  industry: (acct as { industry?: string | null }).industry ?? null,
                };
                setExtraAccounts((prev) => [row, ...prev]);
                setSelectedAccountId(acct.id);
                setShowNewAccount(false);
              }}
            />
            {selectedAccount && (
              <p className="mt-1 text-xs text-muted-foreground">
                Region (inherited from account): {selectedAccount.region_name ?? '—'}
              </p>
            )}
          </div>

          {/* Row 5 — Lifecycle stage / Lead status (cascading). The Lead
              status options narrow to what's valid for the chosen lifecycle
              stage. Picking a new lifecycle clears Lead status if the
              current value isn't valid in the new bucket.
              EDIT-ONLY: hygiene fields reps skip/fake on the daily create
              path — they stay capturable via Edit (the drawer reuses this
              form with isEdit). Absent fields are safe: both submit handlers
              read FormData with `|| ''` and only send truthy values. */}
          {isEdit && (
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Lifecycle stage</label>
              <select
                name="lifecycle_stage"
                value={draftLifecycle}
                onChange={(e) => setDraftLifecycle(e.target.value)}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="">— Not set —</option>
                {LIFECYCLE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Lead status</label>
              {/* Free-text with suggestions: lead_status is a plain String(40)
                  label (no enum/FK), so users can pick a curated value OR type
                  their own. The datalist keeps the curated options one click away. */}
              <input
                type="text"
                name="lead_status"
                list="contact-lead-status-options"
                value={draftLeadStatus}
                onChange={(e) => setDraftLeadStatus(e.target.value)}
                disabled={!draftLifecycle}
                maxLength={40}
                placeholder={draftLifecycle ? 'Select or type a status…' : 'Pick a Lifecycle stage first'}
                title={draftLifecycle ? '' : 'Pick a Lifecycle stage first'}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30 disabled:opacity-50 disabled:cursor-not-allowed"
              />
              <datalist id="contact-lead-status-options">
                {leadStatusBucket.map((o) => (
                  <option key={o.value} value={o.label} />
                ))}
              </datalist>
            </div>
          </div>
          )}

          {/* Row 6 — Role / Preferred channel (channel is edit-only hygiene) */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Role</label>
              <select
                name="role"
                defaultValue={source?.role ?? 'user'}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                {ROLE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </div>
            {isEdit && (
            <div>
              <label className="mb-1.5 block text-sm font-semibold text-foreground">Preferred communication channel</label>
              <select
                name="preferred_channel"
                defaultValue={source?.preferredChannel ?? ''}
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="">— Not set —</option>
                {PREFERRED_CHANNEL_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </div>
            )}
          </div>
          <p className="-mt-1 text-xs text-muted-foreground">
            Decision Maker / Influencer set the matching boolean flags on the contact.
            Champion / Blocker / User aren't persisted as separate fields yet.
          </p>

          {/* Row 8 — Notes. Standing context about the person, not a dated
              event: "reports to the CFO, hates morning slots". An Activity of
              type Note is the dated kind and lives on the timeline; this is
              the sentence you want in front of you on the next call, and it
              deliberately does not count toward relationship health. */}
          <div>
            <label htmlFor="contact-notes" className="mb-1.5 block text-sm font-semibold text-foreground">Notes</label>
            <textarea
              id="contact-notes"
              name="notes"
              rows={3}
              defaultValue={source?.notes ?? ''}
              placeholder="What should someone know before the next conversation?"
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </div>

          {/* Row 7 — LinkedIn + primary flag.
              Both arrived with the account page's own "Add contact" form and
              existed in NEITHER form here, so a LinkedIn URL or a primary
              flag set there could never afterwards be corrected: the data was
              write-once by accident. They render in create AND edit, because
              a field you can set and not change is the bug being fixed. */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="contact-linkedin-url" className="mb-1.5 block text-sm font-semibold text-foreground">LinkedIn URL</label>
              <input
                id="contact-linkedin-url"
                name="linkedin_url"
                // Deliberately NOT type="url": that makes the browser block the
                // whole form on "linkedin.com/in/jane", which is what people
                // actually type. The value is normalized on submit instead.
                type="text"
                inputMode="url"
                defaultValue={source?.linkedinUrl ?? ''}
                placeholder="linkedin.com/in/jane-doe"
                className="h-10 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
              />
            </div>
            <div className="flex items-end pb-2">
              <label className="inline-flex cursor-pointer items-center gap-2 text-sm">
                {/* A hidden "false" ahead of the box so an UNCHECKED box still
                    posts a value. Without it FormData omits the key entirely
                    and the handler cannot tell "unticked" from "field absent",
                    which is how a primary flag would survive being cleared. */}
                <input type="hidden" name="is_primary" value="false" />
                <input
                  type="checkbox"
                  name="is_primary"
                  value="true"
                  defaultChecked={source?.isPrimary === true}
                  className="h-4 w-4 rounded border-input accent-primary"
                />
                <span className="font-medium text-foreground">Primary contact for this company</span>
              </label>
            </div>
          </div>

          {/* Last interaction date — native HTML date picker with our own
              Calendar icon trigger on the left, plus a separate "Today"
              button outside the input on the right. The browser's built-in
              calendar indicator is hidden via the contacts-date-input class
              so we don't double up on icons. */}
          <div>
            <label className="mb-1.5 block text-sm font-semibold text-foreground">Last interaction date</label>
            <div className="flex items-stretch gap-2">
              <div className="relative flex-1">
                <button
                  type="button"
                  onClick={(e) => {
                    const input = (e.currentTarget.parentElement?.querySelector('input[type="date"]')) as HTMLInputElement | null;
                    if (input) {
                      if (typeof (input as HTMLInputElement & { showPicker?: () => void }).showPicker === 'function') {
                        (input as HTMLInputElement & { showPicker: () => void }).showPicker();
                      } else {
                        input.focus();
                      }
                    }
                  }}
                  className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                  aria-label="Open date picker"
                >
                  <Calendar className="h-4 w-4" />
                </button>
                <input
                  type="date"
                  name="last_interaction_at"
                  defaultValue={defaultInteractionDate}
                  className="contacts-date-input h-10 w-full rounded-md border border-input bg-background pl-10 pr-3 text-sm outline-none focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </div>
              <button
                type="button"
                onClick={(e) => {
                  const input = (e.currentTarget.parentElement?.querySelector('input[type="date"]')) as HTMLInputElement | null;
                  if (input) input.value = new Date().toISOString().slice(0, 10);
                }}
                className="rounded-md border border-input bg-background px-3 text-xs font-medium hover:bg-accent"
              >
                Today
              </button>
            </div>
            {/* Local CSS to hide the browser's native calendar-picker icon
                on the right edge of <input type="date">; we render our own
                icon as a button on the left. Scoped via the unique class. */}
            <style>{`
              .contacts-date-input::-webkit-calendar-picker-indicator { opacity: 0; cursor: pointer; }
              .contacts-date-input::-webkit-inner-spin-button { display: none; }
            `}</style>
            <p className="mt-1 text-xs text-muted-foreground">
              When was this contact last reached out to? Optional — leave blank if there's been no touchpoint yet.
            </p>
          </div>
        </form>

        {/* Sticky footer — three buttons matching the HubSpot reference:
            Create (primary), Create and add another (secondary), Cancel
            (tertiary). The add-another mode keeps the panel open and clears
            only identity fields so the user can keep adding under the same
            account / owner / lifecycle context. */}
        <div className="flex items-center gap-2 border-t border-border px-6 py-4">
          <button
            type="submit"
            form="create-contact-form"
            disabled={!selectedAccountId || submitting}
            onClick={() => { addAnotherRef.current = false; }}
            className="rounded-md gradient-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-40"
          >
            {submitting ? 'Saving…' : isEdit ? 'Save changes' : isClone ? 'Create clone' : 'Create'}
          </button>
          {!isEdit && (
            <button
              type="submit"
              form="create-contact-form"
              disabled={!selectedAccountId || submitting}
              onClick={() => { addAnotherRef.current = true; }}
              className="rounded-md border border-input bg-background px-4 py-2 text-sm font-medium hover:bg-accent disabled:opacity-40"
            >
              Create and add another
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="ml-auto rounded-md border border-input bg-background px-4 py-2 text-sm font-medium hover:bg-accent"
          >
            Cancel
          </button>
        </div>
      </SheetContent>
    </Sheet>
  );
};

export default CreateContactModal;
