import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { EmailIntegrationDialog } from '@/components/settings/EmailIntegrationDialog';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import type { Contact } from '../lib/types';
import { useAuth } from '@/contexts/AuthContext';
import { canImport, canWriteContacts } from '@/lib/roles';
import { ImportDataModal } from '@/components/shared/ImportDataModal';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { formatDateTime, formatTime, getUserTimeZone, localDayISO, localTodayISO } from '@/lib/format';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { PageHeader } from '@/components/enterprise';
import { Contacts as ContactsApi, Users as UsersApi, Accounts as AccountsApi, Opportunities as OpportunitiesApi, OrgEmailIntegration } from '@/lib/api/endpoints';
import type { BulkOwnerAssignment, UserDirectoryItem, RemoteRecord, EmailIntegrationState } from '@/lib/api/endpoints';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { ExplainedHealthCard } from '@/components/shared/ExplainedHealthCard';
import { BookmarkToggle } from '@/components/shared/BookmarkToggle';
import { BriefButton } from '@/components/research/BriefButton';
import { NewsCard } from '@/components/research/NewsCard';
import { toContact, toOpportunity, unwrapList } from '@/lib/api/adapters';
import { ContactsGrid } from '@/components/contacts/ContactsGrid';
import { CreateContactModal } from '@/components/contacts/CreateContactModal';
import { ContactEditDrawer } from '@/components/contacts/ContactEditDrawer';
import { AttachmentPanel } from '@/components/shared/AttachmentPanel';
import {
  type AccountPickerItem,
  ROLE_OPTIONS,
  ROLE_LABEL,
  LIFECYCLE_OPTIONS,
  LEAD_STATUS_BY_LIFECYCLE,
  LEAD_STATUS_OPTIONS,
  PREFERRED_CHANNEL_OPTIONS,
  labelFor,
  normalizeUrl,
  roleColors,
} from '@/components/contacts/contactFormShared';
import {
  Search, Plus, Mail, Phone, Building, MapPin, X, Sparkles,
  MoreHorizontal, ChevronDown, ChevronUp, ArrowUp, ArrowDown,
  Table2, LayoutGrid, RefreshCw, Download, ExternalLink, Filter,
  Pencil, Settings, Copy, Undo2, SlidersHorizontal, Trash2,
  UserPlus, UserMinus, Calendar, Upload, Check,
  ArrowLeft, Star, Activity, Briefcase, ChevronRight, Users, HeartPulse,
  Linkedin, StickyNote,
} from 'lucide-react';
import { BRAND_NAME } from '@/lib/brand';

// ─── Constants ───────────────────────────────────────────────────────────────

const BANNER_DISMISS_KEY = 'contacts.email-banner.dismissed';

type SortKey =
  | 'name' | 'company' | 'role' | 'owner'
  | 'lastActivityAt' | 'createdAt' | 'leadStatus'
  | 'lifecycleStage' | 'preferredChannel' | 'lastInteractionAt';
type SortDir = 'asc' | 'desc';
type LayoutMode = 'table' | 'cards';

const SORT_OPTIONS: { key: SortKey; label: string }[] = [
  { key: 'name',              label: 'Name' },
  { key: 'company',           label: 'Primary company' },
  { key: 'role',              label: 'Role' },
  { key: 'owner',             label: 'Contact owner' },
  { key: 'leadStatus',        label: 'Lead status' },
  { key: 'lastActivityAt',    label: 'Last activity date' },
  { key: 'createdAt',         label: 'Create date' },
  { key: 'lifecycleStage',    label: 'Lifecycle stage' },
  { key: 'preferredChannel',  label: 'Preferred channel' },
  { key: 'lastInteractionAt', label: 'Last interaction date' },
];

// HubSpot writes empty cells as literal "--" (two dashes), not em-dash.
const NULL_VALUE = '--';

type DateRangeKey = 'all' | 'today' | 'yesterday' | 'last_7' | 'last_30' | 'last_90' | 'this_year';
const DATE_RANGE_OPTIONS: { key: DateRangeKey; label: string }[] = [
  { key: 'all',       label: 'All time' },
  { key: 'today',     label: 'Today' },
  { key: 'yesterday', label: 'Yesterday' },
  { key: 'last_7',    label: 'Last 7 days' },
  { key: 'last_30',   label: 'Last 30 days' },
  { key: 'last_90',   label: 'Last 90 days' },
  { key: 'this_year', label: 'This year' },
];

// Returns [startMs, endMs] for a preset range, or null for "all time".
const dateRangeBounds = (k: DateRangeKey): [number, number] | null => {
  if (k === 'all') return null;
  const now = new Date();
  const startOfDay = (d: Date) => {
    const x = new Date(d); x.setHours(0, 0, 0, 0); return x.getTime();
  };
  const endOfDay = (d: Date) => {
    const x = new Date(d); x.setHours(23, 59, 59, 999); return x.getTime();
  };
  if (k === 'today')     return [startOfDay(now), endOfDay(now)];
  if (k === 'yesterday') {
    const y = new Date(now); y.setDate(now.getDate() - 1);
    return [startOfDay(y), endOfDay(y)];
  }
  if (k === 'last_7')    {
    const s = new Date(now); s.setDate(now.getDate() - 7);
    return [startOfDay(s), endOfDay(now)];
  }
  if (k === 'last_30')   {
    const s = new Date(now); s.setDate(now.getDate() - 30);
    return [startOfDay(s), endOfDay(now)];
  }
  if (k === 'last_90')   {
    const s = new Date(now); s.setDate(now.getDate() - 90);
    return [startOfDay(s), endOfDay(now)];
  }
  if (k === 'this_year') {
    const s = new Date(now.getFullYear(), 0, 1);
    return [startOfDay(s), endOfDay(now)];
  }
  return null;
};

const dateInRange = (iso: string | null | undefined, range: DateRangeKey): boolean => {
  if (range === 'all') return true;
  if (!iso) return false;
  const bounds = dateRangeBounds(range);
  if (!bounds) return true;
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return false;
  return t >= bounds[0] && t <= bounds[1];
};

// HubSpot-style "Today at H:MM AM/PM" / "Jun 1, 2026". "Today"/"Yesterday" are
// bucketed in the SAME (preference) zone the time is shown in — never the
// device zone — so the label and the time can't contradict (e.g. "Yesterday at
// 7:30 AM" for an event that is today in the user's chosen zone).
const formatActivityDate = (iso: string | null | undefined): string => {
  if (!iso) return NULL_VALUE;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return NULL_VALUE;
  const day = localDayISO(d);          // the instant's calendar day, in-zone
  const today = localTodayISO();       // today, in the same zone
  const yStart = new Date(`${today}T00:00:00Z`);
  yStart.setUTCDate(yStart.getUTCDate() - 1);
  const yesterday = yStart.toISOString().slice(0, 10);
  const time = formatTime(d);
  if (day === today)     return `Today at ${time}`;
  if (day === yesterday) return `Yesterday at ${time}`;
  return d.toLocaleDateString(undefined, {
    timeZone: getUserTimeZone(), month: 'short', day: 'numeric', year: 'numeric',
  });
};

// ─── Column visibility ──────────────────────────────────────────────────────

type ColumnKey =
  | 'name' | 'email' | 'phone' | 'company' | 'role'
  | 'owner'
  | 'lastActivityAt' | 'leadStatus' | 'createdAt'
  // Migration 0026 — persisted contact properties that the create form
  // also collects. Off by default so the table stays uncluttered; the
  // gear icon (Column chooser) toggles them on.
  | 'lifecycleStage' | 'preferredChannel' | 'lastInteractionAt';

const COLUMN_DEFS: { key: ColumnKey; label: string; required?: boolean }[] = [
  { key: 'name',            label: 'Name',                required: true },
  { key: 'email',           label: 'Email' },
  { key: 'phone',           label: 'Phone' },
  { key: 'company',         label: 'Primary company' },
  { key: 'role',            label: 'Role' },
  { key: 'owner',           label: 'Contact owner' },
  { key: 'lastActivityAt',  label: 'Last activity date' },
  { key: 'leadStatus',      label: 'Lead status' },
  { key: 'createdAt',       label: 'Create date' },
  { key: 'lifecycleStage',    label: 'Lifecycle stage' },
  { key: 'preferredChannel',  label: 'Preferred channel' },
  { key: 'lastInteractionAt', label: 'Last interaction date' },
];

const COLUMN_VISIBILITY_KEY = 'contacts.column-visibility';
const SAVED_VIEWS_KEY       = 'contacts.saved-views';

const defaultColumnVisibility = (): Record<ColumnKey, boolean> => ({
  name: true, email: true, phone: true, company: true, role: true,
  owner: true,
  lastActivityAt: true, leadStatus: true, createdAt: true,
  // New columns default OFF — visible via the Column chooser.
  lifecycleStage: false, preferredChannel: false, lastInteractionAt: false,
});

// ─── Advanced filters ───────────────────────────────────────────────────────

type BooleanFlag = 'any' | 'yes' | 'no';

type AdvancedFilters = {
  emailContains: string;
  titleContains: string;
  hasPhone: BooleanFlag;
  isPrimary: BooleanFlag;
  isDecisionMaker: BooleanFlag;
  isInfluencer: BooleanFlag;
};

const emptyAdvancedFilters = (): AdvancedFilters => ({
  emailContains: '',
  titleContains: '',
  hasPhone: 'any',
  isPrimary: 'any',
  isDecisionMaker: 'any',
  isInfluencer: 'any',
});

const isAdvancedFilterActive = (a: AdvancedFilters): boolean =>
  a.emailContains.trim().length > 0
  || a.titleContains.trim().length > 0
  || a.hasPhone !== 'any'
  || a.isPrimary !== 'any'
  || a.isDecisionMaker !== 'any'
  || a.isInfluencer !== 'any';

const advancedFilterCount = (a: AdvancedFilters): number =>
  (a.emailContains.trim() ? 1 : 0)
  + (a.titleContains.trim() ? 1 : 0)
  + (a.hasPhone !== 'any' ? 1 : 0)
  + (a.isPrimary !== 'any' ? 1 : 0)
  + (a.isDecisionMaker !== 'any' ? 1 : 0)
  + (a.isInfluencer !== 'any' ? 1 : 0);

// ─── Saved views ─────────────────────────────────────────────────────────────

type SavedView = {
  id: string;
  name: string;
  view: 'all' | 'my' | 'unassigned';
  filters: {
    role: string | null;
    account: string | null;
    owner: string | null;
    leadStatus: string | null;
    createDateRange: DateRangeKey;
    lastActivityRange: DateRangeKey;
  };
  search: string;
  sort: { key: string; dir: 'asc' | 'desc' };
  columns: Record<string, boolean>;
};

// ─── Top-level component ─────────────────────────────────────────────────────

const Contacts = () => <ContactsInner />;

// ─── Page body — lean, server-driven grid (replaces the old client-capped
// table). The grid pages/sorts/filters on the server; this shell owns the
// grand detail view, the create-contact flow, and the email-integration
// banner. Bulk owner-assign lives in the grid's selection bar. ───────────────
const ContactsInner = () => {
  const { user } = useAuth();
  const currentUserId = user?.id ?? null;
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const canCreate = canWriteContacts(user?.role);
  // Import is admin-only for contacts (mirrors `_IMPORT_ROLES`), which is
  // a NARROWER gate than create - so it needs its own predicate, not
  // `canCreate` reused.
  const canImportContacts = canImport('contact', user?.role);
  const [showImport, setShowImport] = useState(false);

  const [showCreateModal, setShowCreateModal] = useState(false);
  // Edit an existing contact — the shared ContactEditDrawer (rule 12), also
  // used by ContactsGrid's row-action "Edit details". Previously a contact
  // was read-only after creation (a real dead-end); the backend
  // PATCH /contacts/{id} was fully built but never wired to a form.
  const [editingContactId, setEditingContactId] = useState<string | null>(null);
  // Bumped after a create so the grid refetches its current page.
  const [reloadKey, setReloadKey] = useState(0);

  // Selection lives in the URL ("?contact_id=", from Today/Activities/a
  // deal's buying committee, or just clicking a row here) — not a bare
  // useState. The old code read the param once then STRIPPED it, so a
  // normal row click never wrote the URL at all: reload always bounced
  // back to the list, and browser Back skipped over the whole Contacts
  // page because opening a contact never pushed a history entry. Deriving
  // straight from searchParams fixes both; call sites keep calling
  // setSelectedDetailId(id | null) unchanged. ContactDetailById already
  // fetches by id and handles a stale/deleted id via its own RemoteBoundary,
  // so no separate existence-validation effect is needed here.
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedDetailId = searchParams.get('contact_id');
  const setSelectedDetailId = useCallback((id: string | null) => {
    setSearchParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('contact_id', id); else p.delete('contact_id');
      return p;
    });
  }, [setSearchParams]);

  // Account deep-link filter — set from an account's "View all contacts" so a
  // big account's full contact list is reachable (server-paginated).
  const accountFilter = searchParams.get('account_id') || undefined;
  const clearAccountFilter = () => {
    const p = new URLSearchParams(searchParams);
    p.delete('account_id');
    setSearchParams(p, { replace: true });
  };

  // Account directory for the Create-contact account picker (lazy on open).
  const [accountDirectory, setAccountDirectory] = useState<AccountPickerItem[] | null>(null);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const ensureAccountDirectory = async () => {
    if (accountDirectory || loadingAccounts) return;
    setLoadingAccounts(true);
    try {
      const resp = await AccountsApi.list({ page_size: 200 }) as { items?: RemoteRecord[] };
      const items = (resp?.items ?? []).map((r) => ({
        id: String(r.id ?? ''),
        name: String(r.name ?? ''),
        domain: typeof r.domain === 'string' ? r.domain : null,
        region_name: typeof r.region_name === 'string' ? r.region_name : null,
        industry: typeof r.industry === 'string' ? r.industry : null,
      })).filter((a) => a.id && a.name);
      setAccountDirectory(items);
    } catch {
      toast.error('Failed to load accounts');
    } finally {
      setLoadingAccounts(false);
    }
  };

  // User directory for the Create-contact owner picker (lazy on open).
  const [userDirectory, setUserDirectory] = useState<UserDirectoryItem[] | null>(null);
  const [loadingDirectory, setLoadingDirectory] = useState(false);
  const ensureUserDirectory = async () => {
    if (userDirectory || loadingDirectory) return;
    setLoadingDirectory(true);
    try {
      // suppressErrorToast: this already shows its own specific message
      // below — without the flag, a sales_rep (correctly denied the full
      // directory) would see BOTH the generic global toast and this one.
      const list = await UsersApi.directory(undefined, { suppressErrorToast: true });
      setUserDirectory(list ?? []);
    } catch {
      toast.error('Failed to load user directory');
    } finally {
      setLoadingDirectory(false);
    }
  };
  useEffect(() => {
    if (showCreateModal) { void ensureAccountDirectory(); void ensureUserDirectory(); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showCreateModal]);

  // Org-wide email integration state + per-user banner dismiss.
  const [bannerDismissed, setBannerDismissed] = useState<boolean>(() => {
    try { return localStorage.getItem(BANNER_DISMISS_KEY) === '1'; } catch { return false; }
  });
  const [emailIntegration, setEmailIntegration] = useState<EmailIntegrationState | null>(null);
  const [showEmailIntegrationDialog, setShowEmailIntegrationDialog] = useState(false);
  useEffect(() => {
    (async () => {
      try { setEmailIntegration(await OrgEmailIntegration.get()); }
      catch { setEmailIntegration({ is_connected: false }); }
    })();
  }, []);
  const dismissBanner = () => {
    setBannerDismissed(true);
    try { localStorage.setItem(BANNER_DISMISS_KEY, '1'); } catch { /* ignore */ }
  };

  const [creatingContact, setCreatingContact] = useState(false);
  const handleCreateContact = async (
    e: React.FormEvent<HTMLFormElement>,
    opts: { addAnother?: boolean } = {},
  ) => {
    e.preventDefault();
    if (creatingContact) return;  // double-click = duplicate contacts
    setCreatingContact(true);
    const form = e.currentTarget;
    const fd = new FormData(form);
    const firstName = (fd.get('first_name') as string || '').trim();
    const lastName  = (fd.get('last_name')  as string || '').trim();
    const email     = (fd.get('email')      as string || '').trim();
    const accountId = (fd.get('account_id') as string || '').trim();
    const title     = (fd.get('title')      as string || '').trim();
    const phone     = (fd.get('phone')      as string || '').trim();
    const role      = (fd.get('role')       as string || 'user') as Contact['role'];
    const formOwnerId      = (fd.get('owner_user_id')     as string || '').trim();
    const lifecycleStage   = (fd.get('lifecycle_stage')   as string || '').trim();
    const formLeadStatus   = (fd.get('lead_status')       as string || '').trim();
    const preferredChannel = (fd.get('preferred_channel') as string || '').trim();
    const lastInteractionStr = (fd.get('last_interaction_at') as string || '').trim();

    if (!firstName || !lastName || !email || !accountId) {
      toast.error('First name, last name, email, and account are required.');
      setCreatingContact(false);
      return;
    }
    try {
      const body: Record<string, unknown> = {
        account_id: accountId, first_name: firstName, last_name: lastName, email,
      };
      // Phone/title/notes clear when blanked (send the empty string) so edits
      // can remove a wrong value; booleans + owner only set when present.
      body.phone = phone || null;
      body.title = title || null;
      body.is_decision_maker = role === 'decision-maker';
      body.is_influencer     = role === 'influencer';
      // Cleared when blanked, same as phone/title — a wrong profile URL has
      // to be removable, not just replaceable.
      body.linkedin_url = normalizeUrl(fd.get('linkedin_url') as string);
      body.notes = (fd.get('notes') as string || '').trim() || null;
      // getAll, not get: an unchecked box posts only the hidden "false", a
      // checked one posts both, so membership of "true" is the answer.
      body.is_primary = fd.getAll('is_primary').includes('true');
      if (formOwnerId)               body.owner_user_id = formOwnerId;
      if (lifecycleStage)            body.lifecycle_stage = lifecycleStage;
      if (formLeadStatus)            body.lead_status = formLeadStatus;
      if (preferredChannel)          body.preferred_channel = preferredChannel;
      if (lastInteractionStr) {
        const d = new Date(lastInteractionStr);
        if (!Number.isNaN(d.getTime())) body.last_interaction_at = d.toISOString();
      }
      await ContactsApi.create(body);
      toast.success('Contact created');
      if (opts.addAnother) {
        const reset = (n: string) => {
          const el = form.elements.namedItem(n);
          if (el && 'value' in el) (el as HTMLInputElement).value = '';
        };
        reset('first_name'); reset('last_name'); reset('email'); reset('phone');
        const firstEl = form.elements.namedItem('email');
        if (firstEl && 'focus' in firstEl) (firstEl as HTMLInputElement).focus();
      } else {
        setShowCreateModal(false);
      }
      setReloadKey((k) => k + 1);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to create contact')
        : 'Failed to create contact';
      toast.error(msg);
    } finally {
      setCreatingContact(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Connect Email banner — only when the org is NOT configured AND the
          user hasn't dismissed it. */}
      {!bannerDismissed && emailIntegration && !emailIntegration.is_connected && (
        <div className="flex items-start justify-between gap-4 rounded-lg border border-border bg-card p-5 shadow-sm">
          <div className="min-w-0">
            <p className="text-base font-semibold text-foreground">
              Connect your email to sync contacts and conversations in one place
            </p>
            <p className="mt-1.5 text-sm text-muted-foreground">
              {BRAND_NAME} uses this connection to organize communication history and enrich profiles.
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <button
                onClick={() => setShowEmailIntegrationDialog(true)}
                className="inline-flex items-center gap-2 rounded-md border border-input bg-background px-3 py-2 text-sm font-medium hover:bg-accent"
              >
                <span className="flex h-5 w-5 items-center justify-center rounded bg-[#0078D4]">
                  <Mail className="h-3 w-3 text-white" />
                </span>
                Connect Outlook
              </button>
              {!isAdmin && (
                <span className="text-xs text-muted-foreground">
                  Admin role required — ask your org admin to complete setup.
                </span>
              )}
            </div>
          </div>
          <button onClick={dismissBanner} className="rounded-md p-1 text-muted-foreground hover:bg-accent" aria-label="Dismiss">
            <X className="h-4 w-4" />
          </button>
        </div>
      )}
      {emailIntegration?.is_connected && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-success/30 bg-success/5 px-3 py-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="flex h-5 w-5 items-center justify-center rounded bg-[#0078D4]">
              <Mail className="h-3 w-3 text-white" />
            </span>
            <span className="font-medium text-foreground">Email integration connected</span>
            {emailIntegration.from_address && (
              <span className="text-muted-foreground">· {emailIntegration.from_address}</span>
            )}
          </div>
          {isAdmin && (
            <button onClick={() => setShowEmailIntegrationDialog(true)} className="text-xs text-muted-foreground hover:text-foreground hover:underline">
              Edit / disconnect
            </button>
          )}
        </div>
      )}

      {/* Grand contact workspace — a selected contact opens full-width with a
          Back link (fetched by id, so it works for any contact on any page —
          not just the first grid page). */}
      {selectedDetailId && (
        <div className="w-full space-y-4">
          <button
            onClick={() => setSelectedDetailId(null)}
            className="inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            <ArrowLeft className="h-4 w-4" /> Back to Contacts
          </button>
          <ContactDetailById id={selectedDetailId} reloadSignal={reloadKey} onClose={() => setSelectedDetailId(null)} onEdit={(c) => setEditingContactId(c.id)} />
        </div>
      )}

      {!selectedDetailId && (
        <>
          <PageHeader
            title="Contacts"
            icon={Users}
            className="mb-0"
            description="Search, sort, and filter every contact — select rows to reassign owners in bulk."
            actions={
              <div className="flex items-center gap-2">
                {canImportContacts && (
                  <button
                    onClick={() => setShowImport(true)}
                    className="inline-flex items-center gap-2 rounded-lg border border-border bg-card px-3.5 py-2 text-sm font-semibold hover:bg-accent"
                    title="Import contacts from a CSV or Excel file"
                  >
                    <Upload className="h-4 w-4" /> Import
                  </button>
                )}
                {canCreate && (
                  <button
                    onClick={() => setShowCreateModal(true)}
                    className="inline-flex items-center gap-2 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow"
                  >
                    <Plus className="h-4 w-4" /> New Contact
                  </button>
                )}
              </div>
            }
          />

          {accountFilter && (
            <div className="flex items-center justify-between gap-3 rounded-lg border border-primary/30 bg-primary/5 px-3 py-2 text-sm">
              <span className="text-foreground">Filtered to one account's contacts.</span>
              <button onClick={clearAccountFilter} className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs font-medium hover:bg-accent">
                <X className="h-3 w-3" /> Clear filter
              </button>
            </div>
          )}
          <ContactsGrid onOpen={(id) => setSelectedDetailId(id)} reloadSignal={reloadKey} accountId={accountFilter} />
        </>
      )}

      {showCreateModal && (
        <CreateContactModal
          submitting={creatingContact}
          source={null}
          accounts={accountDirectory}
          loadingAccounts={loadingAccounts}
          users={userDirectory}
          loadingUsers={loadingDirectory}
          defaultOwnerId={currentUserId}
          onClose={() => setShowCreateModal(false)}
          onSubmit={handleCreateContact}
        />
      )}

      <ContactEditDrawer
        open={!!editingContactId}
        contactId={editingContactId}
        defaultOwnerId={currentUserId}
        onClose={() => setEditingContactId(null)}
        onSaved={() => { setEditingContactId(null); setReloadKey((k) => k + 1); }}
      />

      {/* Import — THE shared flow, the same component Leads / Accounts /
          Opportunities mount (rule 12). Contacts need their account to exist
          first, which the field hint on the mapping step says. */}
      <ImportDataModal
        open={showImport}
        onClose={() => setShowImport(false)}
        entityType="contact"
        entityLabel="contacts"
        onImported={() => setReloadKey((k) => k + 1)}
      />

      {showEmailIntegrationDialog && (
        <EmailIntegrationDialog
          isAdmin={isAdmin}
          current={emailIntegration}
          onClose={() => setShowEmailIntegrationDialog(false)}
          onSaved={(next) => setEmailIntegration(next)}
          onCleared={() => setEmailIntegration({ is_connected: false })}
        />
      )}
    </div>
  );
};

// Grand detail — fetch the single contact by id (works for any contact, not
// just those on the current grid page) then render the shared detail panel.
const ContactDetailById = ({ id, onClose, onEdit, reloadSignal = 0 }: {
  id: string;
  onClose: () => void;
  onEdit?: (c: Contact) => void;
  reloadSignal?: number;
}) => {
  const state = useRemoteData(
    ['contact', 'detail', id, reloadSignal],
    () => ContactsApi.get(id).then((r) => toContact(r as RemoteRecord)),
    { enabled: !!id },
  );
  return (
    <RemoteBoundary state={state}>
      {(c) => <ContactDetailPanel contact={c} onClose={onClose} onEdit={onEdit} />}
    </RemoteBoundary>
  );
};

// ─── SortDropdown ────────────────────────────────────────────────────────────

const SortDropdown = ({
  sortKey,
  sortDir,
  onChange,
}: {
  sortKey: SortKey;
  sortDir: SortDir;
  onChange: (k: SortKey, d: SortDir) => void;
}) => {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (open && ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  const activeLabel = SORT_OPTIONS.find((o) => o.key === sortKey)?.label ?? 'Sort';

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1 rounded-md border border-input bg-background px-2.5 py-1.5 text-xs hover:bg-accent"
      >
        <Filter className="h-3.5 w-3.5" />
        Sort by: <span className="font-medium">{activeLabel}</span>
        {sortDir === 'asc' ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}
      </button>
      {open && (
        <div className="absolute right-0 top-full z-20 mt-1 w-56 overflow-hidden rounded-md border border-border bg-card shadow-md">
          {SORT_OPTIONS.map((o) => (
            <button
              key={o.key}
              onClick={() => { onChange(o.key, sortKey === o.key && sortDir === 'asc' ? 'desc' : 'asc'); }}
              className={`flex w-full items-center justify-between px-3 py-2 text-left text-xs hover:bg-accent ${sortKey === o.key ? 'bg-accent/50 font-medium' : ''}`}
            >
              <span>{o.label}</span>
              {sortKey === o.key && (sortDir === 'asc'
                ? <ArrowUp className="h-3 w-3" />
                : <ArrowDown className="h-3 w-3" />)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

// ─── FilterChip ──────────────────────────────────────────────────────────────

const FilterChip = ({
  label,
  value,
  displayValue,
  options,
  onChange,
  searchable = false,
  placeholder,
}: {
  label: string;
  value: string | null;
  displayValue?: string;
  options: { value: string; label: string }[];
  onChange: (v: string | null) => void;
  searchable?: boolean;
  placeholder?: string;
}) => {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (open && ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  const visible = q
    ? options.filter((o) => o.label.toLowerCase().includes(q.toLowerCase()))
    : options;

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        className={`inline-flex items-center gap-1 rounded-md border px-3 py-1.5 text-xs ${value ? 'border-primary/40 bg-primary/10 text-primary dark:bg-primary/15 dark:text-primary' : 'border-input bg-background hover:bg-accent'}`}
      >
        <span className="font-medium">{label}:</span>
        <span className={value ? 'font-semibold' : 'text-muted-foreground'}>
          {value ? displayValue : (placeholder ?? 'Any')}
        </span>
        <ChevronDown className="h-3 w-3 opacity-70" />
      </button>
      {open && (
        <div className="absolute left-0 top-full z-20 mt-1 w-60 overflow-hidden rounded-md border border-border bg-card shadow-md">
          {searchable && (
            <div className="border-b border-border p-2">
              <input
                autoFocus
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder={`Search ${label.toLowerCase()}…`}
                className="h-7 w-full rounded border border-input bg-background px-2 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            </div>
          )}
          <div className="max-h-60 overflow-y-auto">
            {visible.length === 0 ? (
              <p className="px-3 py-2 text-xs text-muted-foreground">No matches</p>
            ) : visible.map((o) => (
              <button
                key={o.value}
                onClick={() => { onChange(value === o.value ? null : o.value); setOpen(false); setQ(''); }}
                className={`flex w-full items-center justify-between px-3 py-2 text-left text-xs hover:bg-accent ${value === o.value ? 'bg-accent/50' : ''}`}
              >
                <span className="truncate">{o.label}</span>
                {value === o.value && <Check className="h-3 w-3 text-primary" />}
              </button>
            ))}
          </div>
          {value && (
            <button
              onClick={() => { onChange(null); setOpen(false); }}
              className="block w-full border-t border-border px-3 py-2 text-left text-xs text-muted-foreground hover:bg-accent"
            >
              Clear filter
            </button>
          )}
        </div>
      )}
    </div>
  );
};

// ─── ContactsTable ───────────────────────────────────────────────────────────

const ContactsTable = ({
  rows,
  columnVis,
  selectedRowIds,
  selectedDetailId,
  allVisibleSelected,
  sortKey,
  sortDir,
  onSort,
  onToggleSelectAll,
  onToggleRow,
  onSelectDetail,
}: {
  rows: Contact[];
  columnVis: Record<ColumnKey, boolean>;
  selectedRowIds: Set<string>;
  selectedDetailId: string | null;
  allVisibleSelected: boolean;
  sortKey: SortKey;
  sortDir: SortDir;
  onSort: (key: SortKey) => void;
  onToggleSelectAll: () => void;
  onToggleRow: (id: string) => void;
  onSelectDetail: (id: string) => void;
}) => {
  const SortHeader = ({ k, children, align = 'left' }: { k: SortKey; children: React.ReactNode; align?: 'left' | 'right' }) => (
    <th className={`px-3 py-2 ${align === 'right' ? 'text-right' : 'text-left'} align-middle whitespace-nowrap`}>
      <button
        onClick={() => onSort(k)}
        className="inline-flex items-center gap-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground hover:text-foreground"
      >
        {children}
        {sortKey === k && (sortDir === 'asc'
          ? <ChevronUp className="h-3 w-3" />
          : <ChevronDown className="h-3 w-3" />)}
      </button>
    </th>
  );

  return (
    <div className="overflow-x-auto rounded-xl border border-border bg-card shadow-card">
      <table className="w-full min-w-[800px] text-sm">
        <colgroup>
          <col className="w-[42px]" />     {/* checkbox */}
          <col className="w-[18%]" />      {/* Name */}
          {columnVis.email           && <col className="w-[18%]" />}
          {columnVis.phone           && <col className="w-[120px]" />}
          {columnVis.company         && <col className="w-[14%]" />}
          {columnVis.role            && <col className="w-[110px]" />}
          {columnVis.owner           && <col className="w-[150px]" />}
          {columnVis.lastActivityAt  && <col className="w-[150px]" />}
          {columnVis.leadStatus      && <col className="w-[120px]" />}
          {columnVis.createdAt       && <col className="w-[150px]" />}
          {columnVis.lifecycleStage  && <col className="w-[150px]" />}
          {columnVis.preferredChannel    && <col className="w-[140px]" />}
          {columnVis.lastInteractionAt   && <col className="w-[150px]" />}
        </colgroup>
        <thead className="bg-muted/40">
          <tr>
            <th className="px-3 py-2 align-middle">
              <input
                type="checkbox"
                aria-label="Select all"
                checked={allVisibleSelected}
                onChange={onToggleSelectAll}
                className="h-4 w-4 accent-primary"
              />
            </th>
            <SortHeader k="name">Name</SortHeader>
            {columnVis.email && (
              <th className="px-3 py-2 text-left align-middle text-xs font-semibold uppercase tracking-wide text-muted-foreground whitespace-nowrap">Email</th>
            )}
            {columnVis.phone && (
              <th className="px-3 py-2 text-left align-middle text-xs font-semibold uppercase tracking-wide text-muted-foreground whitespace-nowrap">Phone</th>
            )}
            {columnVis.company        && <SortHeader k="company">Primary company</SortHeader>}
            {columnVis.role           && <SortHeader k="role">Role</SortHeader>}
            {columnVis.owner          && <SortHeader k="owner">Contact owner</SortHeader>}
            {columnVis.lastActivityAt && <SortHeader k="lastActivityAt">Last activity date</SortHeader>}
            {columnVis.leadStatus     && <SortHeader k="leadStatus">Lead status</SortHeader>}
            {columnVis.createdAt      && <SortHeader k="createdAt">Create date</SortHeader>}
            {columnVis.lifecycleStage    && <SortHeader k="lifecycleStage">Lifecycle stage</SortHeader>}
            {columnVis.preferredChannel  && <SortHeader k="preferredChannel">Preferred channel</SortHeader>}
            {columnVis.lastInteractionAt && <SortHeader k="lastInteractionAt">Last interaction date</SortHeader>}
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => {
            const checked = selectedRowIds.has(c.id);
            const isOpen  = selectedDetailId === c.id;
            return (
              <tr
                key={c.id}
                className={`group cursor-pointer border-t border-border transition-colors ${isOpen ? 'bg-primary/5' : 'hover:bg-accent/40'}`}
                onClick={() => onSelectDetail(c.id)}
              >
                <td className="px-3 py-2 align-middle" onClick={(e) => e.stopPropagation()}>
                  <input
                    type="checkbox"
                    aria-label={`Select ${c.name}`}
                    checked={checked}
                    onChange={() => onToggleRow(c.id)}
                    className="h-4 w-4 accent-primary"
                  />
                </td>
                <td className="px-3 py-2 align-middle">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">
                      {c.avatar}
                    </div>
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-foreground group-hover:text-primary">
                        {c.name}
                      </p>
                      {c.title && (
                        <p className="truncate text-xs text-muted-foreground">{c.title}</p>
                      )}
                    </div>
                  </div>
                </td>
                {columnVis.email && (
                  <td className="px-3 py-2 align-middle">
                    {c.email ? (
                      <a
                        href={`mailto:${c.email}`}
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 truncate text-sm text-primary hover:underline"
                      >
                        <span className="truncate">{c.email}</span>
                        <ExternalLink className="h-3 w-3 shrink-0 opacity-60" />
                      </a>
                    ) : <span className="text-muted-foreground">{NULL_VALUE}</span>}
                  </td>
                )}
                {columnVis.phone && (
                  <td className="px-3 py-2 align-middle text-sm">
                    {c.phone || <span className="text-muted-foreground">{NULL_VALUE}</span>}
                  </td>
                )}
                {columnVis.company && (
                  <td className="px-3 py-2 align-middle">
                    {c.company ? (
                      <button
                        onClick={(e) => { e.stopPropagation(); /* Future: open account page */ }}
                        className="flex min-w-0 items-center gap-2 text-sm font-medium text-primary hover:underline"
                      >
                        <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-[#ff7a59]/15 text-[#ff7a59]">
                          <Building className="h-3 w-3" />
                        </span>
                        <span className="truncate">{c.company}</span>
                      </button>
                    ) : <span className="text-muted-foreground">{NULL_VALUE}</span>}
                  </td>
                )}
                {columnVis.role && (
                  <td className="px-3 py-2 align-middle">
                    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium capitalize ${roleColors[c.role] ?? roleColors.user}`}>
                      {ROLE_LABEL[c.role] ?? c.role}
                    </span>
                  </td>
                )}
                {columnVis.owner && (
                  <td className="px-3 py-2 align-middle">
                    {c.ownerName ? (
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold uppercase text-foreground">
                          {c.ownerName.split(/\s+/).map((s) => s[0] ?? '').join('').slice(0, 2)}
                        </span>
                        <span className="truncate text-sm">{c.ownerName}</span>
                      </div>
                    ) : (
                      <span className="text-sm text-muted-foreground">No owner</span>
                    )}
                  </td>
                )}
                {columnVis.lastActivityAt && (
                  <td className="px-3 py-2 align-middle whitespace-nowrap text-xs text-muted-foreground">
                    {formatActivityDate(c.lastActivityAt)}
                  </td>
                )}
                {columnVis.leadStatus && (
                  <td className="px-3 py-2 align-middle whitespace-nowrap text-xs">
                    {(() => {
                      // Prefer the user-set contactLeadStatus (set via the
                      // create / edit form) over the derived value from
                      // the most-recent related lead. Fall back to the
                      // derived label so existing data keeps reading.
                      const setLabel = labelFor(LEAD_STATUS_OPTIONS, c.contactLeadStatus);
                      const label = setLabel ?? c.leadStatusLabel ?? null;
                      return label ? (
                        <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-foreground">
                          {label}
                        </span>
                      ) : <span className="text-muted-foreground">{NULL_VALUE}</span>;
                    })()}
                  </td>
                )}
                {columnVis.createdAt && (
                  <td className="px-3 py-2 align-middle whitespace-nowrap text-xs text-muted-foreground">
                    {formatActivityDate(c.createdAt)}
                  </td>
                )}
                {columnVis.lifecycleStage && (
                  <td className="px-3 py-2 align-middle whitespace-nowrap text-xs">
                    {c.lifecycleStage ? (
                      <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-foreground">
                        {labelFor(LIFECYCLE_OPTIONS, c.lifecycleStage)}
                      </span>
                    ) : <span className="text-muted-foreground">{NULL_VALUE}</span>}
                  </td>
                )}
                {columnVis.preferredChannel && (
                  <td className="px-3 py-2 align-middle whitespace-nowrap text-xs">
                    {c.preferredChannel ? (
                      <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-foreground">
                        {labelFor(PREFERRED_CHANNEL_OPTIONS, c.preferredChannel)}
                      </span>
                    ) : <span className="text-muted-foreground">{NULL_VALUE}</span>}
                  </td>
                )}
                {columnVis.lastInteractionAt && (
                  <td className="px-3 py-2 align-middle whitespace-nowrap text-xs text-muted-foreground">
                    {formatActivityDate(c.lastInteractionAt)}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

// ─── ContactsCards ───────────────────────────────────────────────────────────

const ContactsCards = ({
  rows,
  selectedDetailId,
  onSelect,
}: {
  rows: Contact[];
  selectedDetailId: string | null;
  onSelect: (id: string) => void;
}) => (
  <div className={`grid gap-4 ${selectedDetailId ? 'sm:grid-cols-1 lg:grid-cols-2' : 'sm:grid-cols-2 lg:grid-cols-3'}`}>
    {rows.map((contact, i) => (
      <motion.div
        key={contact.id}
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: Math.min(i * 0.02, 0.2) }}
        onClick={() => onSelect(contact.id)}
        className={`group cursor-pointer rounded-xl border bg-card p-5 shadow-card transition-all hover:border-primary/30 hover:shadow-glow ${
          selectedDetailId === contact.id ? 'border-primary bg-primary/5' : 'border-border'
        }`}
      >
        <div className="flex items-start justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-full gradient-primary text-sm font-bold text-primary-foreground">
              {contact.avatar}
            </div>
            <div>
              <p className="font-semibold">{contact.name}</p>
              <p className="text-xs text-muted-foreground">{contact.title}</p>
            </div>
          </div>
        </div>
        <div className="mt-3 space-y-1.5">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Building className="h-3.5 w-3.5" /> {contact.company}
          </div>
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            {/* A migrated contact may have no address (0066). An icon with
                nothing beside it reads as a broken render, so name the gap. */}
            <Mail className="h-3.5 w-3.5" /> {contact.email || 'No email address'}
          </div>
        </div>
        <div className="mt-3 flex items-center justify-between">
          <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium capitalize ${roleColors[contact.role]}`}>
            {ROLE_LABEL[contact.role] ?? contact.role}
          </span>
          {contact.lastInteraction && (
            <span className="text-xs text-muted-foreground">
              Last contact {contact.lastInteraction}
            </span>
          )}
        </div>
      </motion.div>
    ))}
  </div>
);

// ─── ContactDetailPanel ──────────────────────────────────────────────────────

// Deals on the contact's account — closes the Contact → Deal round-trip so a
// user can pivot from a person to the pipeline they touch (and back).
const ContactDealsCard = ({ accountId }: { accountId: string | null }) => {
  const state = useRemoteData(
    ['contact-account-deals', accountId],
    () => OpportunitiesApi.list({ account_id: accountId, page_size: 50 }).then((r) => unwrapList(r, toOpportunity)),
    { enabled: !!accountId },
  );
  if (!accountId) return null;
  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-card">
      <h3 className="mb-4 flex items-center gap-2 text-sm font-semibold">
        <Briefcase className="h-4 w-4 text-muted-foreground" /> Deals on this account
      </h3>
      {state.status === 'loading' ? (
        <p className="text-sm text-muted-foreground">Loading deals…</p>
      ) : /* EMPTY IS NOT A FAILURE. `useRemoteData` reports `[]` as
             `status: 'empty'`, and this lumped every non-ok status together —
             so an account with no deals the viewer can see said "Couldn't
             load deals", and the correct copy two branches down was
             unreachable. An own-records-only rep hits this on any account
             whose opportunities somebody else owns (reported 2026-10-28). */
        state.status === 'empty' ? (
        <p className="text-sm text-muted-foreground">No opportunities on this account yet.</p>
      ) : state.status !== 'ok' && state.status !== 'partial' ? (
        <p className="text-sm text-muted-foreground">Couldn't load deals.</p>
      ) : state.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">No opportunities on this account yet.</p>
      ) : (
        <div className="space-y-2">
          {state.data.map((o) => (
            <Link
              key={o.id}
              to={`/deals/${o.id}`}
              className="group flex items-center justify-between rounded-lg border border-border p-2.5 transition-colors hover:border-primary/40 hover:bg-accent/40"
            >
              <div className="min-w-0">
                <p className="truncate text-sm font-medium group-hover:text-primary">{o.name}</p>
                <p className="text-xs capitalize text-muted-foreground">{String(o.stage).replace(/_/g, ' ')}</p>
              </div>
              <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
            </Link>
          ))}
        </div>
      )}
    </div>
  );
};

/**
 * Relationship health — replaces the "Relationship health pending" placeholder
 * that promised a score NOTHING computed (no field, no service, no job; it also
 * promised "sentiment", which exists nowhere in the platform).
 *
 * The score now comes from GET /contacts/{id}/relationship-health: deterministic
 * arithmetic over this contact's own logged activity rows, where the number is
 * the exact sum of the factors rendered beneath it. No model call, no
 * confidence — hence the honest `heuristic` source pill (rule 3), not `agent`.
 * A contact with nothing logged renders as `unestablished` (no number at all)
 * rather than a low score the evidence can't support.
 */
const RelationshipHealthCard = ({ contactId }: { contactId: string }) => {
  const state = useRemoteData(
    ['contact-relationship-health', contactId],
    () => ContactsApi.relationshipHealth(contactId),
    { enabled: !!contactId },
  );

  if (state.status === 'loading') {
    return (
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <h3 className="mb-4 flex items-center gap-2 text-sm font-semibold">
          <HeartPulse className="h-4 w-4 text-muted-foreground" /> Relationship health
        </h3>
        <p className="text-sm text-muted-foreground">Scoring interactions…</p>
      </div>
    );
  }
  if (state.status !== 'ok' && state.status !== 'partial') {
    return (
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <h3 className="mb-4 flex items-center gap-2 text-sm font-semibold">
          <HeartPulse className="h-4 w-4 text-muted-foreground" /> Relationship health
        </h3>
        <p className="text-sm text-muted-foreground">Couldn't load relationship health.</p>
      </div>
    );
  }

  const h = state.data;
  return (
    <ExplainedHealthCard
      title="Relationship health"
      score={h.score}
      band={h.band}
      factors={h.factors}
      why={h.why}
      verdict={h.verdict}
      nextAction={h.next_action}
      rubric={h.rubric}
      maxScore={h.max_score}
      honestGaps={h.honest_gaps}
      sourceLabel="heuristic"
      sourceTitle={
        'Deterministic arithmetic over this contact’s logged calls, meetings, '
        + 'emails and notes — the score is the exact sum of the factors below. '
        + 'No AI model, no confidence estimate.'
      }
      footer={
        h.last_interaction_at ? (
          <span className="text-muted-foreground">
            Last logged interaction{' '}
            <span className="font-medium text-foreground/80">
              {formatActivityDate(h.last_interaction_at)}
            </span>
          </span>
        ) : undefined
      }
    />
  );
};

const ContactDetailPanel = ({
  contact,
  onClose,
  onEdit,
}: {
  contact: Contact;
  onClose: () => void;
  onEdit?: (c: Contact) => void;
}) => {
  const roleLabel = ROLE_LABEL[contact.role] ?? contact.role;
  const lifecycleLabel = contact.lifecycleStage
    ? (LIFECYCLE_OPTIONS.find((o) => o.value === contact.lifecycleStage)?.label ?? contact.lifecycleStage)
    : null;
  // Labels for the fields the capture form collects. These were entered and
  // then had nowhere to be read back (2026-11-23) — the detail page rendered
  // four of the form's thirteen fields. `contactLeadStatus` is the value SET
  // on the contact; `leadStatus` is derived from its related leads, and the
  // two are deliberately different numbers, so this names the one a person
  // typed.
  const contactLeadStatusLabel = labelFor(LEAD_STATUS_OPTIONS, contact.contactLeadStatus);
  const channelLabel = labelFor(PREFERRED_CHANNEL_OPTIONS, contact.preferredChannel);

  // CRUD lifecycle — admin-only soft-delete (recoverable), the shared dialog.
  // Contacts have no active/inactive state, so no deactivate here.
  const { user } = useAuth();
  const canDelete = !!user && ['org_admin', 'super_admin'].includes(user.role);
  const invalidateContacts = useInvalidateEntity('contacts');
  const [showDelete, setShowDelete] = useState(false);
  const deleteContact = async () => {
    try {
      await ContactsApi.bulkDelete([contact.id]);
      toast.success('Contact deleted (recoverable)');
      // Drop the deleted row from every contacts cache (grid + page list) so it
      // disappears immediately without a manual refresh.
      invalidateContacts();
      onClose();
    } catch (err) {
      toast.error(err && typeof err === 'object' && 'message' in err ? String((err as { message?: string }).message) : 'Delete failed');
    }
  };

  return (
    <div className="w-full space-y-6">
      {/* Page-level header — avatar + name/title, contact-level actions. */}
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full gradient-primary text-lg font-bold text-primary-foreground">
              {contact.avatar}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="truncate text-2xl font-bold tracking-tight">{contact.name}</h2>
                {contact.isPrimary && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-warning/10 px-2 py-0.5 text-xs font-medium text-warning">
                    <Star className="h-3 w-3" /> Primary
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-sm text-muted-foreground">
                {contact.title}
                {contact.title && contact.company ? ' at ' : ''}
                {contact.accountId ? (
                  <Link
                    to={`/accounts?account_id=${contact.accountId}`}
                    className="font-medium text-primary hover:underline"
                  >
                    {contact.accountName ?? contact.company}
                  </Link>
                ) : (
                  <span className="font-medium text-foreground">{contact.company}</span>
                )}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <BriefButton kind="contacts" id={contact.id} />
            <BookmarkToggle entityType="contact" entityId={contact.id} label={contact.name} />
            {contact.email && (
              <a
                href={`mailto:${contact.email}`}
                className="inline-flex items-center gap-2 rounded-lg border border-input bg-background px-3 py-2 text-sm font-medium hover:bg-accent"
              >
                <Mail className="h-4 w-4" /> Email
              </a>
            )}
            {onEdit && (
              <button
                onClick={() => onEdit(contact)}
                className="inline-flex items-center gap-2 rounded-lg border border-input bg-background px-3 py-2 text-sm font-medium hover:bg-accent"
              >
                <Pencil className="h-4 w-4" /> Edit
              </button>
            )}
            {canDelete && (
              <button
                onClick={() => setShowDelete(true)}
                title="Delete this contact (soft — recoverable)"
                className="inline-flex items-center gap-1.5 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm font-medium text-destructive hover:bg-destructive/20 transition-colors"
              >
                <Trash2 className="h-4 w-4" /> Delete
              </button>
            )}
            <button
              onClick={onClose}
              className="rounded-md p-2 text-muted-foreground hover:bg-accent"
              aria-label="Close panel"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* CRUD lifecycle confirm — the shared dialog (rule 12/13). */}
        <ConfirmActionDialog
          open={showDelete}
          onClose={() => setShowDelete(false)}
          onConfirm={deleteContact}
          tone="danger"
          title="Delete contact?"
          confirmLabel="Delete"
          message={<><span className="font-medium text-foreground">{contact.name}</span> will be removed from lists and pickers. This is a soft delete — recoverable by an admin; nothing is permanently erased.</>}
        />

        {/* Stat / detail tile row — reuses the contact's summary fields. */}
        <div className="mt-6 grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="rounded-lg border border-border bg-background p-3">
            <p className="text-xs text-muted-foreground">Role</p>
            <p className="mt-1 text-sm font-semibold">{roleLabel}</p>
          </div>
          <div className="rounded-lg border border-border bg-background p-3">
            <p className="text-xs text-muted-foreground">Lifecycle</p>
            <p className="mt-1 text-sm font-semibold">{lifecycleLabel ?? '—'}</p>
          </div>
          <div className="rounded-lg border border-border bg-background p-3">
            <p className="text-xs text-muted-foreground">Open opportunities</p>
            <p className="mt-1 text-sm font-semibold">{contact.opportunities}</p>
          </div>
          <div className="rounded-lg border border-border bg-background p-3">
            <p className="text-xs text-muted-foreground">Owner</p>
            <p className="mt-1 truncate text-sm font-semibold">{contact.ownerName ?? 'Unassigned'}</p>
          </div>
        </div>
      </div>

      {/* Dashboard body — richer sections in MAIN, secondary in SIDEBAR. */}
      <div className="grid gap-6 lg:grid-cols-3">
        {/* MAIN */}
        <div className="space-y-6 lg:col-span-2">
          {/* Contact details */}
          <div className="rounded-xl border border-border bg-card p-5 shadow-card">
            <h3 className="mb-4 text-sm font-semibold">Contact details</h3>
            <div className="grid gap-3 sm:grid-cols-2">
              {contact.email && (
                <div className="flex items-center gap-2 text-sm">
                  <Mail className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <a href={`mailto:${contact.email}`} className="truncate text-primary hover:underline">{contact.email}</a>
                </div>
              )}
              {contact.phone && (
                <div className="flex items-center gap-2 text-sm">
                  <Phone className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="truncate">{contact.phone}</span>
                </div>
              )}
              {contact.region && (
                <div className="flex items-center gap-2 text-sm">
                  <MapPin className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="truncate">{contact.region}</span>
                </div>
              )}
              {contact.preferredChannel && (
                <div className="flex items-center gap-2 text-sm">
                  <MessageChannelIcon />
                  <span className="truncate">Prefers {channelLabel ?? contact.preferredChannel}</span>
                </div>
              )}
              {contact.linkedinUrl && (
                <div className="flex items-center gap-2 text-sm">
                  <Linkedin className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <a
                    href={normalizeUrl(contact.linkedinUrl) ?? '#'}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="truncate text-primary hover:underline"
                  >
                    {contact.linkedinUrl.replace(/^https?:\/\/(www\.)?/, '')}
                  </a>
                </div>
              )}
              {contactLeadStatusLabel && (
                <div className="flex items-center gap-2 text-sm">
                  <Activity className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="truncate">Lead status: {contactLeadStatusLabel}</span>
                </div>
              )}
              {contact.lastInteractionAt && (
                <div className="flex items-center gap-2 text-sm">
                  <Calendar className="h-4 w-4 shrink-0 text-muted-foreground" />
                  {/* The date a person RECORDED, which is not the measured
                      "Last interaction" in the Engagement card beside it. That
                      one counts logged activity; this one is hand-entered, is
                      deliberately not scored by relationship health, and had
                      no home on this page at all. Labelled so the two cannot
                      be mistaken for one another. */}
                  <span className="truncate">
                    Last interaction (recorded): {formatDateTime(contact.lastInteractionAt)}
                  </span>
                </div>
              )}
            </div>
          </div>

          {/* Deals this contact's account is working — Contact → Deal pivot. */}
          <ContactDealsCard accountId={contact.accountId ?? null} />

          {/* Notes — standing context. Rendered only when there is some: an
              empty card headed "Notes" on every contact in the book is
              furniture, and it pushes the sections that DO have content
              further down. `whitespace-pre-wrap` so the line breaks somebody
              typed survive the round trip. */}
          {contact.notes && (
            <div className="rounded-xl border border-border bg-card p-5 shadow-card">
              <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold">
                <StickyNote className="h-4 w-4 text-muted-foreground" /> Notes
              </h3>
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-foreground">
                {contact.notes}
              </p>
            </div>
          )}

          {/* Call-prep agent (AGT-04) is per-opportunity — keep the pointer. */}
          <div className="rounded-xl border border-primary/20 bg-card dark:bg-primary/5 p-5">
            <div className="mb-2 flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" />
              <span className="text-sm font-semibold">Pre-meeting brief</span>
            </div>
            <p className="text-sm leading-relaxed text-muted-foreground">
              Call-prep briefs are generated per-opportunity. Open one of this contact's deals, then click{' '}
              <span className="font-medium text-foreground">Generate brief</span> on the deal page.
            </p>
          </div>
        </div>

        {/* SIDEBAR */}
        <div className="space-y-6">
          {/* Account link */}
          <div className="rounded-xl border border-border bg-card p-5 shadow-card">
            <h3 className="mb-4 flex items-center gap-2 text-sm font-semibold">
              <Building className="h-4 w-4 text-muted-foreground" /> Account
            </h3>
            {contact.accountId ? (
              <Link
                to={`/accounts?account_id=${contact.accountId}`}
                className="flex items-center justify-between rounded-lg border border-border bg-background p-3 text-sm hover:bg-accent"
              >
                <span className="min-w-0 truncate font-medium">{contact.accountName ?? contact.company}</span>
                <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
              </Link>
            ) : (
              <p className="text-sm text-muted-foreground">
                {contact.company || 'No account linked.'}
              </p>
            )}
          </div>

          {/* Engagement */}
          <div className="rounded-xl border border-border bg-card p-5 shadow-card">
            <h3 className="mb-4 flex items-center gap-2 text-sm font-semibold">
              <Activity className="h-4 w-4 text-muted-foreground" /> Engagement
            </h3>
            <dl className="space-y-3 text-sm">
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Open opportunities</dt>
                <dd className="inline-flex items-center gap-1 font-semibold">
                  <Briefcase className="h-3.5 w-3.5 text-muted-foreground" /> {contact.opportunities}
                </dd>
              </div>
              <div className="flex items-center justify-between">
                <dt className="text-muted-foreground">Last interaction</dt>
                <dd className="font-medium">{formatActivityDate(contact.lastInteraction)}</dd>
              </div>
            </dl>
          </div>

          {/* Relationship health — the REAL explained score (see the card). */}
          <RelationshipHealthCard contactId={contact.id} />
        </div>
      </div>

      {/* Documents — first-class StaffMind documents for this contact. */}
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <AttachmentPanel entityType="contact" entityId={contact.id} />
      </div>

      {/* News on the contact's company; renders only while research is on. */}
      <NewsCard compact kind="contacts" recordId={contact.id} />
    </div>
  );
};

// Small inline icon so the preferred-channel row has a leading glyph without
// pulling in another lucide import name.
const MessageChannelIcon = () => (
  <MoreHorizontal className="h-4 w-4 shrink-0 text-muted-foreground" />
);

// ─── ViewTab ─────────────────────────────────────────────────────────────────

const ViewTab = ({
  active,
  onClick,
  icon,
  label,
  count,
}: {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  label: string;
  count?: number;
}) => (
  <button
    onClick={onClick}
    className={`inline-flex items-center gap-1.5 px-3 py-3 text-sm transition-colors ${active ? 'border-b-2 border-primary font-semibold text-primary -mb-px' : 'text-muted-foreground hover:text-foreground'}`}
    aria-current={active ? 'page' : undefined}
  >
    <span>{label}</span>
    {typeof count === 'number' && (
      <span className={`rounded-full px-1.5 py-0.5 text-xs ${active ? 'bg-primary/15 text-primary dark:bg-primary/20 dark:text-primary' : 'bg-muted text-muted-foreground'}`}>{count}</span>
    )}
  </button>
);

// ─── LayoutModeDropdown ──────────────────────────────────────────────────────

const LayoutModeDropdown = ({
  layoutMode,
  onChange,
}: {
  layoutMode: LayoutMode;
  onChange: (m: LayoutMode) => void;
}) => {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (open && ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        className="inline-flex h-9 items-center gap-1 rounded-full border border-input bg-background px-2.5 text-xs hover:bg-accent"
        aria-haspopup="menu"
        aria-expanded={open}
        title="View type"
      >
        {layoutMode === 'table' ? <Table2 className="h-3.5 w-3.5" /> : <LayoutGrid className="h-3.5 w-3.5" />}
        <ChevronDown className="h-3 w-3 opacity-70" />
      </button>
      {open && (
        <div className="absolute right-0 top-full z-20 mt-1 w-40 overflow-hidden rounded-md border border-border bg-card shadow-md">
          <button
            onClick={() => { onChange('table'); setOpen(false); }}
            className={`flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-accent ${layoutMode === 'table' ? 'bg-accent/50 font-medium' : ''}`}
          >
            <Table2 className="h-3.5 w-3.5" /> Table view
          </button>
          <button
            onClick={() => { onChange('cards'); setOpen(false); }}
            className={`flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-accent ${layoutMode === 'cards' ? 'bg-accent/50 font-medium' : ''}`}
          >
            <LayoutGrid className="h-3.5 w-3.5" /> Card view
          </button>
        </div>
      )}
    </div>
  );
};

// ─── DateRangeChip ───────────────────────────────────────────────────────────

const DateRangeChip = ({
  label,
  value,
  onChange,
  placeholder,
}: {
  label: string;
  value: DateRangeKey;
  onChange: (v: DateRangeKey) => void;
  placeholder?: string;
}) => {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (open && ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [open]);

  const active = value !== 'all';
  const display = DATE_RANGE_OPTIONS.find((o) => o.key === value)?.label;

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((v) => !v)}
        className={`inline-flex items-center gap-1 rounded-md border px-3 py-1.5 text-xs ${active ? 'border-primary/40 bg-primary/10 text-primary dark:bg-primary/15 dark:text-primary' : 'border-input bg-background hover:bg-accent'}`}
      >
        <span className="font-medium">{label}:</span>
        <span className={active ? 'font-semibold' : 'text-muted-foreground'}>
          {active && display ? display : (placeholder ?? 'Any time')}
        </span>
        <ChevronDown className="h-3 w-3 opacity-70" />
      </button>
      {open && (
        <div className="absolute left-0 top-full z-20 mt-1 w-48 overflow-hidden rounded-md border border-border bg-card shadow-md">
          {DATE_RANGE_OPTIONS.map((o) => (
            <button
              key={o.key}
              onClick={() => { onChange(o.key); setOpen(false); }}
              className={`flex w-full items-center justify-between px-3 py-2 text-left text-xs hover:bg-accent ${value === o.key ? 'bg-accent/50 font-medium' : ''}`}
            >
              <span>{o.label}</span>
              {value === o.key && <Check className="h-3 w-3 text-primary" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

// ─── SavedViewTab ────────────────────────────────────────────────────────────

const SavedViewTab = ({
  view,
  active,
  onClick,
  onDelete,
}: {
  view: SavedView;
  active: boolean;
  onClick: () => void;
  onDelete: () => void;
}) => (
  <div
    className={`group inline-flex items-center gap-1 ${active ? 'border-b-2 border-primary -mb-px' : ''}`}
  >
    <button
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 py-2 pl-3 text-sm transition-colors ${active ? 'font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
    >
      <Table2 className="h-3.5 w-3.5 text-muted-foreground" />
      {view.name}
    </button>
    <button
      onClick={(e) => { e.stopPropagation(); onDelete(); }}
      className="mr-2 rounded p-0.5 text-muted-foreground opacity-0 transition-opacity hover:bg-accent hover:text-foreground group-hover:opacity-100"
      title="Remove view"
      aria-label="Remove view"
    >
      <X className="h-3 w-3" />
    </button>
  </div>
);

// ─── EmailIntegrationDialog ──────────────────────────────────────────────────



export default Contacts;
