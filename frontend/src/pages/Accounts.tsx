import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { PageHeader, AiInsightsDrawer, MetricCard, type AiInsightsDrawerHandle } from '@/components/enterprise';
import { toast } from 'sonner';
import { useAuth } from '@/contexts/AuthContext';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { ImportDataModal } from '@/components/shared/ImportDataModal';
import { AccountDedupWarning, useAccountDedup } from '@/components/shared/AccountDedupWarning';
import { BookmarkToggle } from '@/components/shared/BookmarkToggle';
// This page has its own "Add contact" form that posts the same contact
// columns, so it uses the same normalizer the Contacts forms use (rule 12).
import { normalizeUrl } from '@/components/contacts/contactFormShared';
import { PanelNote } from '@/components/shared/PanelNote';
import { ExplainedHealthCard, humanizeHealthCode } from '@/components/shared/ExplainedHealthCard';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import {
  Building, DollarSign, Users, Briefcase, Trash2,
  AlertTriangle, Plus, X, UserPlus2, Loader2, Mail, Phone, Linkedin,
  ChevronRight, Star, Inbox, Sparkles, Pencil, MessageSquarePlus,
  Activity, CheckCircle2, HeartPulse, FileText, RefreshCw, TrendingUp,
  ListChecks, Clock, ShieldCheck, ArrowLeft, Target,
  CalendarClock, Upload,
} from 'lucide-react';
import { formatCurrency, formatDate, formatDateTime, type Currency } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import { countryName } from '@/lib/countries';
import { canAddRegion, canImport, canWritePipeline } from '@/lib/roles';
import { EntityKpis } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Accounts as AccountsApi,
  Agents as AgentsApi,
  Contacts as ContactsApi,
  CustomerWorkspace as CustomerWorkspaceApi,
  Decisions as DecisionsApi,
  Goals as GoalsApi,
  Opportunities as OpportunitiesApi,
} from '@/lib/api/endpoints';
import type { CustomerWorkspaceRecord } from '@/lib/api/endpoints';
import { toAccount, toContact, toOpportunity, unwrapList, type AccountLike } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import { RegionPicker, AccountPicker, IndustryTypePicker } from '@/components/pickers';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { IndustryQuickCreateModal } from '@/components/shared/IndustryQuickCreateModal';
import { AccountIntelligencePanel } from '@/components/accounts/AccountIntelligencePanel';
import { BriefButton } from '@/components/research/BriefButton';
import { NewsCard } from '@/components/research/NewsCard';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { GoalQuickCreateModal, toGoalLike, type GoalLike } from '@/components/shared/GoalQuickCreateModal';
import { GoalProgressBar, toGoalRollup, type GoalRollup } from '@/components/shared/GoalProgressBar';
import { AccountsGrid } from '@/components/accounts/AccountsGrid';
import { AccountEditDrawer } from '@/components/accounts/AccountEditDrawer';
import { ActivityTimeline } from '@/components/ActivityTimeline';
import { RecordHistoryCard } from '@/components/shared/RecordHistoryCard';
import { AttachmentPanel, type AttachmentPanelHandle } from '@/components/shared/AttachmentPanel';
import { LogActivityModal } from '@/components/LogActivityModal';
import type { Contact, Opportunity } from '../lib/types';

// The enrichment agent sometimes answers a field with an explained non-
// answer ("unknown — multiple unrelated 'TestCom' entities found...")
// rather than leaving it null. That string is truthy, so a plain "is it
// set" check would offer it up as something Accept writes verbatim into
// the account — apply_enrichment blindly truncates+writes industry with
// no semantic check (action_engine.py), so this is the only guard. Revenue
// band has its own backend guard (invalid enum value raises), but the same
// client-side check keeps the dialog's own "will be saved" claim honest
// for both fields.
// Live-verified gap: the agent doesn't always lead with "unknown" — it can
// write a full explanation instead ("Multiple ambiguous matches found: (1)
// Electric Power Engineering ... (2) Technical Testing & Analysis ...").
// A real industry/revenue-band value is a short label; an explanation reads
// like prose (long, enumerated, or naming its own uncertainty) — catch that
// shape rather than just a fixed set of leading words.
const ENRICH_EXPLANATION_PATTERN =
  /\b(multiple|ambiguous|cannot|can't|unable|without a|disambiguat|no single|not (be )?determin|uncertain|entities)\b/i;
const isUnusableEnrichValue = (v: unknown): boolean => {
  // Accepts `unknown` because it is fed straight from model output. A
  // non-string that reaches here is by definition not a usable field value —
  // and the previous `string` signature meant an object crashed on .trim().
  if (!v) return true;
  if (typeof v !== 'string') return true;
  const t = v.trim();
  if (t.length === 0) return true;
  const lower = t.toLowerCase();
  if (/^unknown\b/.test(lower)) return true;
  if (['n/a', 'na', 'none', 'unclear', 'not available', 'cannot determine'].includes(lower)) return true;
  if (t.length > 60) return true;
  if (/[;:]/.test(t)) return true;
  if (/\(\d+\)/.test(t)) return true;
  return ENRICH_EXPLANATION_PATTERN.test(t);
};

const tierLabel = (band: string): string => {
  switch (band) {
    case 'over_1b': return 'enterprise';
    case 'from_250m_to_1b': return 'strategic';
    case 'from_50m_to_250m': return 'growth';
    case 'under_50m': return 'growth';
    default: return 'growth';
  }
};

const tierColors: Record<string, string> = {
  enterprise: 'bg-primary/10 text-primary border-primary/20',
  strategic: 'bg-warning/10 text-warning border-warning/20',
  growth: 'bg-info/10 text-info border-info/20',
};

// ─── Customer Workspace (MVP-4) render helpers ────────────────────────────────
// The health card itself now lives in components/shared/ExplainedHealthCard
// (rule 12 — one card for every explained score), which owns the band→colour
// mapping. Colour is still keyed off the BACKEND band, never a client
// threshold; health is the backend EXPLAINED score; renewal is never a
// probability.
type CustomerHealthBand = 'healthy' | 'watch' | 'at_risk';

// snake_case / code → readable title. Re-exported from the shared card so this
// page and the card can never humanize the same label two different ways.
const cwHumanize = humanizeHealthCode;

const Accounts = () => {
  const state = useRemoteData(
    ['accounts', 'list'],
    () => AccountsApi.list({ page_size: 200 }).then((r) => unwrapList(r, toAccount)),
    // Empty list is a valid "ok" — the inner page renders an Add Account
    // button even on an empty org so the first account can be created.
    { isEmpty: () => false },
  );

  return (
    <RemoteBoundary state={state}>
      {(rows) => <AccountsInner remoteAccounts={rows} retry={state.retry} />}
    </RemoteBoundary>
  );
};

const AccountsInner = ({
  remoteAccounts, retry,
}: {
  remoteAccounts: AccountLike[];
  retry: () => void;
}) => {
  const { user } = useAuth();
  const canCreate = canWritePipeline(user?.role);
  const canImportAccounts = canImport('account', user?.role);
  const [showImport, setShowImport] = useState(false);

  // Selection lives in the URL (`?account_id=`), not a bare useState — the
  // old code read the param once then STRIPPED it ("so refresh doesn't keep
  // re-opening it"), which meant a normal row click never wrote the URL at
  // all: reload always bounced back to the list, and browser Back skipped
  // over the whole Accounts page because opening an account never pushed a
  // history entry. Deriving straight from searchParams fixes both; every
  // call site below keeps calling setSelectedAccountId(id | null) unchanged.
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedAccountId = searchParams.get('account_id');
  const setSelectedAccountId = useCallback((id: string | null) => {
    setSearchParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('account_id', id); else p.delete('account_id');
      return p;
    });
  }, [setSearchParams]);

  // A stale/deleted account_id is NOT validated against `remoteAccounts`
  // here on purpose — that list refetches asynchronously (e.g. right after
  // creating a new account, via `retry()`), so checking membership against
  // whatever snapshot happens to be in scope at this instant raced a
  // freshly-created account's own id and wrongly declared it "not found"
  // before the refetch had caught up. `AccountDetailById` already does its
  // own authoritative GET /accounts/{id} and renders a real 404 through
  // RemoteBoundary — that's the one place a bad id gets caught.
  const lastScrolledAccountIdRef = useRef<string | null>(null);
  useEffect(() => {
    const requested = searchParams.get('account_id');
    if (!requested) { lastScrolledAccountIdRef.current = null; return; }
    if (lastScrolledAccountIdRef.current === requested) return;
    // The /activities calendar always appends this hash — scrollIntoView
    // once the detail panel has had a tick to mount (the section isn't in
    // the DOM yet when the browser's own hash-scroll fires).
    if (window.location.hash === '#activity-history') {
      lastScrolledAccountIdRef.current = requested;
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const el = document.getElementById('activity-history');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        if (window.location.hash) {
          history.replaceState(null, '', window.location.pathname + window.location.search);
        }
      }));
    }
  }, [searchParams]);

  // Inline create-account modal state
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [draftName, setDraftName] = useState('');
  const [draftRegionId, setDraftRegionId] = useState('');
  // UAT fix 2026-08-25: was free text; now the catalog FK behind a searchable picker.
  const [draftIndustryTypeId, setDraftIndustryTypeId] = useState('');
  const [draftDomain, setDraftDomain] = useState('');
  // Account fundamentals captured up-front (0044) — all optional.
  const [draftWebsite, setDraftWebsite] = useState('');
  const [draftPhone, setDraftPhone] = useState('');
  const [draftEmployees, setDraftEmployees] = useState('');
  const [draftRevenue, setDraftRevenue] = useState('');
  const [draftParentId, setDraftParentId] = useState('');
  const [draftDescription, setDraftDescription] = useState('');
  // Optional goal, set up in the same breath as the account — a goal needs
  // a real account_id to attach to, so this fires as a second call right
  // after the account is created (still one form, one submit, from the
  // user's side). Leave the name blank to skip it entirely.
  const [draftGoalName, setDraftGoalName] = useState('');
  const [draftGoalFiscalYear, setDraftGoalFiscalYear] = useState(String(new Date().getFullYear()));
  const [draftGoalCurrency, setDraftGoalCurrency] = useState('USD');
  const [draftGoalTargetTcv, setDraftGoalTargetTcv] = useState('');
  const [savingAccount, setSavingAccount] = useState(false);
  const createGuard = useFieldGuard<'name' | 'region'>();
  // Inline "+ New" from the create form's pickers (rule 12 shared modals).
  // Region create is a catalog write — admin-gated; parent-account create is
  // open to anyone who can create accounts. reloadKey bumps force the picker
  // to refetch so the freshly-created value appears + is auto-selected.
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const [showNewRegion, setShowNewRegion] = useState(false);
  const [showNewParent, setShowNewParent] = useState(false);
  const [showNewIndustry, setShowNewIndustry] = useState(false);
  const [regionReload, setRegionReload] = useState(0);
  const [parentReload, setParentReload] = useState(0);
  const [industryReload, setIndustryReload] = useState(0);
  // Advisory fuzzy near-match check while typing the new account's name.
  const createDupes = useAccountDedup(draftName, showCreateModal);

  const accounts = remoteAccounts.map((r) => ({ ...r, tier: tierLabel(r.revenueBand) }));

  // SUMMARY DECK from the server (2026-08-21). These five tiles summed the
  // fetched array, capped at page_size=200, under a strapline that says "backed
  // by live aggregates": a 1,000-account book showed "Total Accounts 200",
  // "Total Contacts 208", and an Open Pipeline Value of $150 — the open deals
  // of the first 200 accounts. The page fallback below keeps the deck alive
  // while the aggregate loads, and it is explicitly the page, not the book.
  const deckState = useRemoteData(['kpis', 'accounts'], () => EntityKpis.accounts());
  const deck = deckState.status === 'ok' ? deckState.data : undefined;

  const pageTotalTcv = accounts.reduce((s, a) => s + a.totalOpenTcv, 0);
  const totalAccountValue = deck?.open_tcv ?? pageTotalTcv;
  const totalOpenOpps = deck?.open_opportunities
    ?? accounts.reduce((s, a) => s + a.openOpps, 0);
  const totalContacts = deck?.contacts
    ?? accounts.reduce((s, a) => s + a.contacts, 0);
  const recentlyActive = deck?.active_last_30d ?? accounts.filter((a) => {
    if (!a.lastActivity) return false;
    const ts = new Date(a.lastActivity).getTime();
    return Number.isFinite(ts) && (Date.now() - ts) < 1000 * 60 * 60 * 24 * 30;
  }).length;
  const totalAccounts = deck?.total ?? accounts.length;
  // The band -> tier mapping lives in `tierLabel` only, so counting
  // "enterprise" means asking it which bands carry that label.
  const enterpriseCount = deck
    ? Object.entries(deck.bands)
        .filter(([band]) => tierLabel(band) === 'enterprise')
        .reduce((sum, [, n]) => sum + n, 0)
    : accounts.filter((a) => a.tier === 'enterprise').length;

  const selected = accounts.find(a => a.id === selectedAccountId) ?? null;

  const openCreate = () => {
    setDraftName('');
    setDraftRegionId('');
    setDraftIndustryTypeId('');
    setDraftDomain('');
    setDraftWebsite('');
    setDraftPhone('');
    setDraftEmployees('');
    setDraftRevenue('');
    setDraftParentId('');
    setDraftDescription('');
    setDraftGoalName('');
    setDraftGoalFiscalYear(String(new Date().getFullYear()));
    setDraftGoalCurrency('USD');
    setDraftGoalTargetTcv('');
    setShowCreateModal(true);
  };

  const submitCreate = async () => {
    const name = draftName.trim();
    if (name.length < 1) return createGuard.block('name', 'Account name is required.');
    if (!draftRegionId) return createGuard.block('region', 'Pick a region.');
    createGuard.clear();
    setSavingAccount(true);
    try {
      const body: Record<string, unknown> = { name, region_id: draftRegionId };
      if (draftIndustryTypeId) body.industry_type_id = draftIndustryTypeId;
      if (draftDomain.trim()) body.domain = draftDomain.trim();
      if (draftWebsite.trim()) body.website = draftWebsite.trim();
      if (draftPhone.trim()) body.phone = draftPhone.trim();
      if (draftEmployees.trim()) body.employee_count = Number(draftEmployees);
      if (draftRevenue.trim()) body.public_revenue_usd = Number(draftRevenue);
      if (draftParentId) body.parent_account_id = draftParentId;
      if (draftDescription.trim()) body.description = draftDescription.trim();
      const saved = await AccountsApi.create(body);
      const newId = String(saved.id ?? '');
      retry(); // refetch the list so aggregates land too
      toast.success(`Account "${name}" created`);

      // Optional goal — only fires if the user actually typed a name; a
      // failure here doesn't undo the account (it's already real), but it
      // does need its own honest error rather than a silent drop.
      const goalName = draftGoalName.trim();
      if (newId && goalName) {
        try {
          await GoalsApi.create({
            account_id: newId,
            name: goalName,
            target_currency: draftGoalCurrency.trim().toUpperCase() || 'USD',
            fiscal_year: Number(draftGoalFiscalYear) || new Date().getFullYear(),
            target_tcv: draftGoalTargetTcv.trim() ? Number(draftGoalTargetTcv) : null,
          });
          toast.success(`Goal "${goalName}" created`);
        } catch (err) {
          toast.error(formatApiError(err, 'Account created, but the goal failed to save — add it from the account page'));
        }
      }

      if (newId) setSelectedAccountId(newId);
      setShowCreateModal(false);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create account'));
    } finally {
      setSavingAccount(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Accounts"
        icon={Building}
        className="mb-0"
        description="360° view of your accounts, backed by live aggregates"
        actions={
          <div className="flex items-center gap-2">
            {/* Import is admin-only for accounts (mirrors `_IMPORT_ROLES`);
                creating one is not. Two gates, two controls. */}
            {canImportAccounts && (
              <button
                onClick={() => setShowImport(true)}
                className="inline-flex items-center gap-2 rounded-lg border border-border bg-card px-3.5 py-2 text-sm font-semibold hover:bg-accent"
                title="Import accounts from a CSV or Excel file"
              >
                <Upload className="h-4 w-4" /> Import
              </button>
            )}
            {canCreate && (
              <button
                onClick={openCreate}
                className="inline-flex items-center gap-2 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow"
              >
                <Plus className="h-4 w-4" /> New Account
              </button>
            )}
          </div>
        }
      />

      {/* Grand account workspace — a selected account opens as a full-width
          page (reusing AccountDetailPanel) with a Back link, instead of the
          cramped side column. The list + summary hide while viewing one. */}
      {selectedAccountId && (
        <div className="w-full space-y-4">
          <button
            onClick={() => setSelectedAccountId(null)}
            className="inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
          >
            <ArrowLeft className="h-4 w-4" /> Back to Accounts
          </button>
          {/* Fetch the account BY ID so the detail is stable — it no longer
              unmounts (resetting its tabs) when the list query refetches. */}
          <AccountDetailById
            id={selectedAccountId}
            onClose={() => setSelectedAccountId(null)}
            onContactChanged={retry}
          />
        </div>
      )}

      {!selectedAccountId && (
      <>
      {/* Summary deck — the enterprise-standard MetricCard (rule 12: one
          canonical stat-tile surface, matching Book of Business / Quota
          Attainment / Regional Performance). */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <MetricCard
          icon={Building}
          tone="primary"
          label="Total Accounts"
          value={totalAccounts.toString()}
          sublabel={`${enterpriseCount} enterprise`}
        />
        <MetricCard
          icon={Briefcase}
          tone="info"
          label="Owned Opportunities"
          value={totalOpenOpps.toString()}
          sublabel="open, across all accounts"
        />
        <MetricCard
          icon={DollarSign}
          tone="success"
          label="Open Pipeline Value"
          value={formatCurrency(totalAccountValue)}
          sublabel="Total Contract Value across open opportunities"
        />
        <MetricCard
          icon={Users}
          tone="info"
          label="Total Contacts"
          value={totalContacts.toString()}
          sublabel="across all accounts"
        />
        <MetricCard
          icon={AlertTriangle}
          tone="warning"
          label="Active last 30d"
          value={recentlyActive.toString()}
          sublabel="accounts with activity"
        />
      </div>

      <AccountsGrid onOpen={(id) => setSelectedAccountId(id)} />
      </>
      )}

      {/* Create account modal — shadcn Dialog (rule 10: no hand-rolled overlays). */}
      <Dialog open={showCreateModal} onOpenChange={(o) => { if (!o && !savingAccount) setShowCreateModal(false); }}>
        <DialogContent className="max-h-[85vh] max-w-xl overflow-y-auto">
              <DialogHeader>
                <DialogTitle>New account</DialogTitle>
              </DialogHeader>
              {(() => {
                const inp = "w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary";
                const lbl = "text-xs font-medium text-muted-foreground mb-1 block";
                return (
                <div className="space-y-3">
                  <div>
                    <label className={lbl}>Account name *</label>
                    <input value={draftName} onChange={(e) => setDraftName(e.target.value)} autoFocus
                      {...createGuard.mark('name')}
                      placeholder="e.g. Acme Inc." className={inp} />
                  </div>
                  {/* Advisory fuzzy near-match check (the server still 409s exact dupes). */}
                  <AccountDedupWarning candidates={createDupes} />
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={lbl}>Website</label>
                      <input value={draftWebsite} onChange={(e) => setDraftWebsite(e.target.value)}
                        placeholder="e.g. https://acme.com" className={inp} />
                    </div>
                    <div>
                      <label className={lbl}>Phone</label>
                      <input value={draftPhone} onChange={(e) => setDraftPhone(e.target.value)}
                        placeholder="e.g. +1 415 555 0100" className={inp} />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={lbl}>Industry</label>
                      {/* Searchable catalog picker with self-serve "+ Add new
                          industry" in the popover footer (UAT fix 2026-08-25) —
                          a missing industry is never a dead end. */}
                      <IndustryTypePicker
                        value={draftIndustryTypeId}
                        reloadKey={industryReload}
                        onChange={(id) => setDraftIndustryTypeId(id)}
                        onAddNew={() => setShowNewIndustry(true)}
                      />
                    </div>
                    <div>
                      <label className={lbl}>Domain</label>
                      <input value={draftDomain} onChange={(e) => setDraftDomain(e.target.value)}
                        placeholder="e.g. acme.com" className={inp} />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={lbl}>Employees</label>
                      <input type="number" min={0} value={draftEmployees} onChange={(e) => setDraftEmployees(e.target.value)}
                        placeholder="e.g. 4200" className={inp} />
                    </div>
                    <div>
                      <label className={lbl}>Annual revenue (USD)</label>
                      <input type="number" min={0} value={draftRevenue} onChange={(e) => setDraftRevenue(e.target.value)}
                        placeholder="e.g. 180000000" className={inp} />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={lbl}>Region *</label>
                      <div {...createGuard.markGroup('region')} className={cn(createGuard.badGroup('region'))}>
                        <RegionPicker
                          value={draftRegionId}
                          onChange={(id) => setDraftRegionId(id)}
                          reloadKey={regionReload}
                          onAddNew={canAddRegion(user?.role) ? () => setShowNewRegion(true) : undefined}
                        />
                      </div>
                      <FieldError guard={createGuard} field="region" />
                    </div>
                    <div>
                      <label className={lbl}>Parent account</label>
                      <AccountPicker
                        value={draftParentId}
                        onChange={(id) => setDraftParentId(id)}
                        reloadKey={parentReload}
                        onAddNew={() => setShowNewParent(true)}
                      />
                    </div>
                  </div>
                  <div>
                    <label className={lbl}>About (optional)</label>
                    <textarea value={draftDescription} onChange={(e) => setDraftDescription(e.target.value)} rows={2}
                      placeholder="What this account is, the relationship, key context…"
                      className={`${inp} resize-none`} />
                  </div>

                  {/* Optional goal — set up for the account in the same
                      submit, so a goal doesn't require a separate trip back
                      to the account's page afterward. Leave the name blank
                      to skip it. */}
                  <div className="rounded-lg border border-dashed border-border p-3">
                    <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                      <Target className="h-3 w-3 text-primary" /> Set a goal (optional)
                    </p>
                    <div>
                      <label className={lbl}>Goal name</label>
                      <input value={draftGoalName} onChange={(e) => setDraftGoalName(e.target.value)}
                        placeholder="e.g. Grow to $2M ARR" className={inp} />
                    </div>
                    {draftGoalName.trim() && (
                      <div className="mt-3 grid grid-cols-3 gap-3">
                        <div>
                          <label className={lbl}>Fiscal year *</label>
                          <input type="number" value={draftGoalFiscalYear} onChange={(e) => setDraftGoalFiscalYear(e.target.value)}
                            className={inp} />
                        </div>
                        <div>
                          <label className={lbl}>Currency *</label>
                          <input value={draftGoalCurrency} maxLength={3}
                            onChange={(e) => setDraftGoalCurrency(e.target.value.toUpperCase())}
                            className={`${inp} uppercase`} />
                        </div>
                        <div>
                          <label className={lbl}>Target TCV</label>
                          <input type="number" min="0" value={draftGoalTargetTcv} onChange={(e) => setDraftGoalTargetTcv(e.target.value)}
                            placeholder="optional" className={inp} />
                        </div>
                      </div>
                    )}
                  </div>

                  <p className="text-xs text-muted-foreground">Address, ownership, and primary contact can be added from the account's <span className="font-medium">Edit</span> once it's created.</p>
                </div>
                );
              })()}
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowCreateModal(false)} disabled={savingAccount}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={submitCreate} disabled={savingAccount || !draftName.trim() || !draftRegionId}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 inline-flex items-center gap-1.5">
                  {savingAccount ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Creating…</> : <>Create account</>}
                </button>
              </div>
        </DialogContent>
      </Dialog>

      {/* Inline "+ New" from the create form's Region / Parent-account pickers
          — the ONE shared quick-create modals (rule 12). onCreated selects the
          new value and bumps the picker's reloadKey so it appears immediately. */}
      <RegionQuickCreateModal
        open={showNewRegion}
        onClose={() => setShowNewRegion(false)}
        onCreated={(r) => { setDraftRegionId(r.id); setRegionReload((k) => k + 1); }}
      />
      <AccountQuickCreateModal
        open={showNewParent}
        onClose={() => setShowNewParent(false)}
        onCreated={(a) => { setDraftParentId(a.id); setParentReload((k) => k + 1); }}
      />
      <IndustryQuickCreateModal
        open={showNewIndustry}
        onClose={() => setShowNewIndustry(false)}
        onCreated={(i) => { setDraftIndustryTypeId(i.id); setIndustryReload((k) => k + 1); }}
      />

      {/* Import — THE shared flow (file -> mapping -> preview -> confirm),
          the same component Leads mounts and the same governed backend as
          Settings -> Bulk Import. Not a per-page copy (rule 12). */}
      <ImportDataModal
        open={showImport}
        onClose={() => setShowImport(false)}
        entityType="account"
        entityLabel="accounts"
        onImported={() => { retry(); deckState.retry(); }}
      />
    </div>
  );
};

// ─── Customer Intelligence (MVP-4 Customer Workspace) ─────────────────────────
// Rendered inside the account detail panel ONLY when the account is an active
// customer. ONE read (GET /customer-workspace/{id}) returns the AI-composed
// customer operating system; every element traces to that payload. Read-only.
// COMPOSITION only — no client-side recompute of health / renewal / revenue.
// Honest-absence states are rendered explicitly (no contract, unknown renewal,
// no expansion, empty timeline) rather than faked or spun forever.
// Shared "loading/down/forbidden" chrome for every card that reads the
// customer-workspace query — kept in ONE place so the four cards that
// subscribe to it (health/contract/renewal tiles below + this deep-dive
// section) render identical non-ok states instead of four hand-rolled
// copies. All four share the SAME cache entry (react-query, keyed on
// ['customer-workspace', accountId]) — this is more subscribers to one
// read, never a second fetch.
const CustomerWorkspaceSlot = ({
  accountId, title, icon: Icon, children,
}: {
  accountId: string;
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  children: (ws: CustomerWorkspaceRecord, retry: () => void) => React.ReactNode;
}) => {
  const state = useRemoteData<CustomerWorkspaceRecord>(
    ['customer-workspace', accountId],
    () => CustomerWorkspaceApi.get(accountId),
    { enabled: !!accountId },
  );
  const heading = (
    <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
      <Icon className="h-3 w-3 text-primary" /> {title}
    </p>
  );
  if (state.status === 'loading') {
    return (
      <div className="rounded-xl border border-border bg-card p-4 shadow-card">
        {heading}
        <PanelNote>
          <Loader2 className="h-3 w-3 animate-spin" /> Loading…
        </PanelNote>
      </div>
    );
  }
  if (state.status === 'down') {
    return (
      <div className="rounded-xl border border-border bg-card p-4 shadow-card">
        {heading}
        <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 px-3 py-2 text-xs text-destructive">
          Couldn't load.
          <button onClick={state.retry} className="ml-2 underline hover:no-underline">Retry</button>
        </div>
      </div>
    );
  }
  if (state.status === 'forbidden') {
    return (
      <div className="rounded-xl border border-border bg-card p-4 shadow-card">
        {heading}
        <p className="text-xs text-muted-foreground italic">Restricted for your role.</p>
      </div>
    );
  }
  if (state.status !== 'ok' && state.status !== 'partial') return null;
  return <>{children(state.data, state.retry)}</>;
};

// Explained Health — same anatomy as the Deal Workspace / Contact
// Relationship Health (rule 12, ONE shared card). No outer wrapper here:
// ExplainedHealthCard already renders its own full card chrome.
const CustomerHealthCard = ({ accountId }: { accountId: string }) => (
  <CustomerWorkspaceSlot accountId={accountId} title="Account Health" icon={HeartPulse}>
    {(ws) => (
      <ExplainedHealthCard
        title="Account Health"
        score={ws.health.score}
        band={ws.health.band as CustomerHealthBand}
        factors={ws.health.factors}
        sourceLabel="intelligence"
        sourceTitle="Source: Customer Intelligence — the score is the exact sum of the factors below"
        rubric={ws.health.rubric}
        maxScore={ws.health.max_score}
      />
    )}
  </CustomerWorkspaceSlot>
);

// Contract status — honest absence when no won contract yet.
const CustomerContractCard = ({ accountId }: { accountId: string }) => (
  <CustomerWorkspaceSlot accountId={accountId} title="Contract Summary" icon={FileText}>
    {(ws) => {
      const contract = ws.contract_status;
      return (
        <div className="rounded-xl border border-border bg-card p-4 shadow-card">
          <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
            <FileText className="h-3 w-3 text-primary" /> Contract Summary
          </p>
          {contract.status === null ? (
            <PanelNote>{contract.note ?? 'No won contract yet.'}</PanelNote>
          ) : (
            <div className="space-y-1.5 text-xs">
              <div className="flex justify-between gap-2">
                <span className="text-muted-foreground">Status</span>
                <span className="text-right font-medium capitalize">{cwHumanize(contract.status)}</span>
              </div>
              {contract.contract_number && (
                <div className="flex justify-between gap-2">
                  <span className="text-muted-foreground">Contract #</span>
                  <span className="text-right font-medium">{contract.contract_number}</span>
                </div>
              )}
              {contract.value && (
                <div className="flex justify-between gap-2">
                  <span className="text-muted-foreground">Value</span>
                  <span className="text-right font-medium">
                    {formatCurrency(Number(contract.value), (contract.currency ?? 'USD') as Currency)}
                  </span>
                </div>
              )}
              {contract.effective_date && (
                <div className="flex justify-between gap-2">
                  <span className="text-muted-foreground">Effective</span>
                  <span className="text-right font-medium">{formatDate(contract.effective_date)}</span>
                </div>
              )}
              {contract.expiration_date && (
                <div className="flex justify-between gap-2">
                  <span className="text-muted-foreground">Expires</span>
                  <span className="text-right font-medium">
                    {formatDate(contract.expiration_date)}
                    {typeof contract.days_to_expiration === 'number' && (
                      <span className="ml-1 text-muted-foreground">({contract.days_to_expiration}d)</span>
                    )}
                  </span>
                </div>
              )}
              {contract.opportunity_id && (
                <Link
                  to={`/deals/${contract.opportunity_id}`}
                  className="mt-1 block text-primary hover:underline"
                >
                  View the opportunity carrying this contract →
                </Link>
              )}
            </div>
          )}
        </div>
      );
    }}
  </CustomerWorkspaceSlot>
);

// Renewal readiness — NEVER a probability. 'unknown' ⇒ no executed
// contract dates synced from CLM yet (honest absence).
const CustomerRenewalCard = ({ accountId }: { accountId: string }) => (
  <CustomerWorkspaceSlot accountId={accountId} title="Renewal Readiness" icon={RefreshCw}>
    {(ws) => {
      const renewal = ws.renewal;
      return (
        <div className="rounded-xl border border-border bg-card p-4 shadow-card">
          <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
            <RefreshCw className="h-3 w-3 text-primary" /> Renewal Readiness
          </p>
          {renewal.status === 'unknown' ? (
            <PanelNote>
              No executed-contract dates synced from CLM yet — renewal timing is unknown.
            </PanelNote>
          ) : (
            <div className="space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted-foreground">
                  {renewal.in_window ? 'In renewal window' : 'Not due yet'}
                  {typeof renewal.days_to_renewal === 'number' && (
                    <span className="ml-1 text-foreground/80">· {renewal.days_to_renewal}d to renewal</span>
                  )}
                </span>
                <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${
                  renewal.ready ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning'
                }`}>
                  {renewal.ready ? 'Ready' : 'Not ready'}
                </span>
              </div>
              {renewal.reasons.length > 0 && (
                <ul className="ml-3 list-disc space-y-0.5 text-foreground/90">
                  {renewal.reasons.map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              )}
              {renewal.blockers.length > 0 && (
                <div className="border-t border-border/60 pt-1.5">
                  <p className="mb-0.5 text-xs font-medium text-destructive">Blockers</p>
                  <ul className="ml-3 list-disc space-y-0.5 text-destructive/90">
                    {renewal.blockers.map((b, i) => <li key={i}>{b}</li>)}
                  </ul>
                </div>
              )}
              {renewal.risks.length > 0 && (
                <div className="border-t border-border/60 pt-1.5">
                  <p className="mb-0.5 text-xs font-medium text-warning">Risks</p>
                  <ul className="ml-3 list-disc space-y-0.5 text-foreground/90">
                    {renewal.risks.map((r, i) => <li key={i}>{r}</li>)}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      );
    }}
  </CustomerWorkspaceSlot>
);

// Deep-dive AI surface (Expansion / Commitments / Next Best Action / Risks /
// Timeline / Memory) — opens on demand in the shared AiInsightsDrawer from
// the hero's "…" menu, never stapled above the calm essentials (rule 10).
const CustomerIntelligenceDeepDive = ({ accountId }: { accountId: string }) => {
  const state = useRemoteData<CustomerWorkspaceRecord>(
    ['customer-workspace', accountId],
    () => CustomerWorkspaceApi.get(accountId),
    { enabled: !!accountId },
  );

  const heading = (
    <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
      <HeartPulse className="h-3 w-3 text-primary" />
      Customer Intelligence
    </p>
  );

  if (state.status === 'loading') {
    return (
      <div>
        <div className="mb-2">{heading}</div>
        <PanelNote>
          <Loader2 className="h-3 w-3 animate-spin" /> Loading customer intelligence…
        </PanelNote>
      </div>
    );
  }
  if (state.status === 'down') {
    return (
      <div>
        <div className="mb-2">{heading}</div>
        <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 px-3 py-2 text-xs text-destructive">
          Couldn't load customer intelligence.
          <button onClick={state.retry} className="ml-2 underline hover:no-underline">Retry</button>
        </div>
      </div>
    );
  }
  if (state.status === 'forbidden') {
    return (
      <div>
        <div className="mb-2">{heading}</div>
        <p className="text-xs text-muted-foreground italic">
          Customer intelligence on this account is restricted for your role.
        </p>
      </div>
    );
  }
  if (state.status !== 'ok' && state.status !== 'partial') return null;

  const ws = state.data;
  const nba = ws.recommendations.next_best_action;

  return (
    <div className="space-y-4">
      {/* Expansion signals — honest absence when there is no whitespace. */}
      <div>
        <div className="mb-2">
          <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
            <TrendingUp className="h-3 w-3 text-primary" /> Expansion signals
          </p>
        </div>
        {ws.expansion.length === 0 ? (
          <PanelNote>
            No expansion signals detected on this customer yet.
          </PanelNote>
        ) : (
          <div className="space-y-2">
            {ws.expansion.map((e, i) => (
              <div key={`${e.code}-${i}`} className="rounded-lg border border-border p-2.5 text-xs">
                <p className="font-medium">{cwHumanize(e.code)}</p>
                <p className="mt-0.5 text-muted-foreground">{e.evidence}</p>
                <p className="mt-0.5 text-foreground/80">→ {e.action}</p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Open commitments — with overdue flag. */}
      <div>
        <div className="mb-2">
          <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
            <ListChecks className="h-3 w-3 text-primary" /> Open commitments
            {ws.onboarding.overdue_commitments > 0 && (
              <span className="rounded-full bg-destructive/10 px-1.5 text-xs font-medium text-destructive">
                {ws.onboarding.overdue_commitments} overdue
              </span>
            )}
          </p>
        </div>
        {ws.open_commitments.length === 0 ? (
          <PanelNote>
            No open commitments on this customer.
          </PanelNote>
        ) : (
          <div className="space-y-2">
            {ws.open_commitments.map((c) => (
              <div key={c.id} className="flex items-start gap-2 rounded-lg border border-border p-2 text-xs">
                <CheckCircle2 className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${c.overdue ? 'text-destructive' : 'text-muted-foreground'}`} />
                <div className="min-w-0 flex-1">
                  <p className="text-foreground/90">{c.description}</p>
                  {c.due_date && (
                    <p className={`mt-0.5 inline-flex items-center gap-1 text-xs ${c.overdue ? 'text-destructive' : 'text-muted-foreground'}`}>
                      <Clock className="h-3 w-3" /> Due {formatDate(c.due_date)}{c.overdue ? ' · overdue' : ''}
                    </p>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Next best action — action + why + source pill. */}
      <div className="rounded-xl border border-primary/25 bg-card dark:bg-primary/5 p-4 shadow-card">
        <div className="mb-2 flex items-center gap-2">
          <TrendingUp className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold">Next best action</h3>
          <span
            className="shrink-0 rounded-full bg-primary/10 px-1.5 text-xs font-medium uppercase tracking-wide text-primary"
            title="Source: Customer Intelligence — relayed from the source below"
          >
            {cwHumanize(nba.source)}
          </span>
        </div>
        <p className="text-sm font-medium leading-snug text-foreground/90">{nba.action}</p>
        {nba.why && <p className="mt-1 text-xs text-muted-foreground">{nba.why}</p>}
        {nba.evidence && (
          <p className="mt-2 border-t border-border/60 pt-2 text-xs leading-relaxed text-muted-foreground">
            {nba.evidence}
          </p>
        )}
      </div>

      {/* Risks — relayed verbatim from the Deal Coach (never re-derived). */}
      {ws.risks.length > 0 && (
        <div>
          <div className="mb-2">
            <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
              <ShieldCheck className="h-3 w-3 text-primary" /> Risks
            </p>
          </div>
          <div className="space-y-2">
            {ws.risks.map((r, i) => (
              <div key={`${r.code}-${i}`} className="rounded-lg border border-border p-2.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <p className="font-medium">{r.code ? cwHumanize(r.code) : 'Risk'}</p>
                  {r.severity && (
                    <span className="shrink-0 rounded-full bg-warning/10 px-1.5 text-xs font-medium capitalize text-warning">
                      {r.severity}
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-muted-foreground">{r.opportunity}</p>
                {r.evidence && <p className="mt-0.5 text-foreground/80">{r.evidence}</p>}
                {r.action && <p className="mt-0.5 text-foreground/80">→ {r.action}</p>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Living timeline (compact) — newest-first; honest absence when empty. */}
      <div>
        <div className="mb-2">
          <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
            <Activity className="h-3 w-3 text-primary" /> Customer timeline
          </p>
        </div>
        {ws.timeline.length === 0 ? (
          <PanelNote>
            No timeline events on this customer yet.
          </PanelNote>
        ) : (
          <ol className="space-y-1.5">
            {ws.timeline.slice(0, 8).map((ev) => (
              <li key={`${ev.ref.type}-${ev.ref.id}`} className="flex items-start gap-2 text-xs">
                <span className="mt-0.5 shrink-0 rounded-full bg-muted px-1.5 text-xs font-medium">
                  {cwHumanize(ev.kind)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-foreground/90">{ev.title}</p>
                  <p className="text-xs text-muted-foreground">
                    {formatDate(ev.ts)} · {cwHumanize(ev.source)}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        )}
      </div>

      {/* Memory — meeting summaries composed from the customer's opportunities. */}
      <div>
        <div className="mb-2">
          <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
            <Sparkles className="h-3 w-3 text-primary" /> Customer memory
          </p>
        </div>
        {ws.memory.meetings.length === 0 ? (
          <PanelNote>
            No meeting memory captured on this customer yet.
          </PanelNote>
        ) : (
          <div className="space-y-2">
            {ws.memory.meetings.slice(0, 5).map((m) => (
              <div key={m.cite} className="rounded-lg border border-border p-2.5 text-xs">
                <p className="text-xs font-medium text-muted-foreground">{formatDate(m.date)}</p>
                {m.summary && (
                  // The composer feeds this from the Scribe's `summary_markdown`
                  // (customer_workspace_service), so it goes through the shared
                  // renderer — raw `##`/`**` must never reach the card. Height
                  // clamp instead of line-clamp: line-clamp needs a single text
                  // box and can't clamp the renderer's block children.
                  <div className="mt-0.5 max-h-[3.4rem] overflow-hidden text-foreground/90">
                    <Markdown text={m.summary} />
                  </div>
                )}
              </div>
            ))}
            {ws.memory.note && (
              <p className="text-xs italic text-muted-foreground">{ws.memory.note}</p>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

// Fetch a single account by id → the grand detail. Decoupled from the paged
// list query, so a list refetch never unmounts the open workspace.
const AccountDetailById = ({ id, onClose, onContactChanged }: {
  id: string;
  onClose: () => void;
  onContactChanged: () => void;
}) => {
  const state = useRemoteData<AccountLike & { tier: string }>(
    ['account', 'detail', id],
    () => AccountsApi.get(id).then((r) => {
      const a = toAccount(r);
      return { ...a, tier: tierLabel(a.revenueBand) };
    }),
    { enabled: !!id },
  );
  return (
    <RemoteBoundary state={state}>
      {(acct) => (
        <AccountDetailPanel
          account={acct}
          onClose={onClose}
          onContactChanged={() => { state.retry(); onContactChanged(); }}
        />
      )}
    </RemoteBoundary>
  );
};

/**
 * One label/value row in the AI-enrichment readout.
 *
 * A fixed label column with a LEFT-aligned value, rather than
 * `justify-between` + `text-right`: the enrichment's values vary wildly in
 * length — "unknown" next to a full sentence explaining why no company could be
 * identified — and right-aligning prose leaves a ragged left edge. Extracted
 * because three rows shared the markup verbatim.
 */
/**
 * Anything the agent returned, as text React can actually render.
 *
 * The enrichment output is free-form JSON from a language model, not a typed
 * contract. `notes` is declared `string` and arrives as an OBJECT — the model
 * decided to nest {revenue, employee_count, domain, country, headquarters}
 * under it — and rendering that crashed the whole Accounts page with
 * "Objects are not valid as a React child". The TypeScript types describe the
 * shape we ASKED for; only this guards the shape we GET.
 *
 * Objects become `key: value` lines rather than "[object Object]": the agent
 * put real research in there, and swallowing it to avoid a crash would throw
 * away the thing the panel exists to show.
 */
const asText = (v: unknown): string => {
  if (v === null || v === undefined) return '';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) return v.map(asText).filter(Boolean).join('\n');
  if (typeof v === 'object') {
    return Object.entries(v as Record<string, unknown>)
      .filter(([, val]) => val !== null && val !== undefined && val !== '')
      .map(([k, val]) => `${k.replace(/_/g, ' ')}: ${asText(val)}`)
      .join('\n');
  }
  return String(v);
};

const EnrichRow = ({ label, value }: { label: string; value: unknown }) => (
  <div className="flex gap-3">
    <span className="w-28 shrink-0 text-muted-foreground">{label}</span>
    {/* asText, not `value`: every caller here is passing model output. */}
    <span className="min-w-0 flex-1 whitespace-pre-wrap font-medium">{asText(value)}</span>
  </div>
);

const AccountDetailPanel = ({
  account, onClose, onContactChanged,
}: {
  account: AccountLike & { tier: string };
  onClose: () => void;
  onContactChanged: () => void;
}) => {
  const { user } = useAuth();
  const canDelete = !!user && ['sales_manager', 'exec', 'org_admin', 'super_admin'].includes(user.role);
  // CRUD lifecycle (soft-delete-only). One confirm dialog drives all three.
  const [lifecycleAction, setLifecycleAction] = useState<null | 'deactivate' | 'reactivate' | 'delete'>(null);
  const isInactive = account.status === 'inactive';
  const runLifecycle = async () => {
    try {
      if (lifecycleAction === 'deactivate') { await AccountsApi.deactivate(account.id); toast.success('Account deactivated'); onContactChanged(); }
      else if (lifecycleAction === 'reactivate') { await AccountsApi.reactivate(account.id); toast.success('Account reactivated'); onContactChanged(); }
      else if (lifecycleAction === 'delete') { await AccountsApi.remove(account.id); toast.success('Account deleted (recoverable)'); onClose(); onContactChanged(); }
    } catch (err) {
      toast.error(formatApiError(err, 'Action failed'));
    }
  };

  const contactsState = useRemoteData<Contact[]>(
    ['contacts', 'by-account', account.id],
    () => ContactsApi.list({ account_id: account.id, page_size: 50 }).then((r) => unwrapList(r, toContact)),
    { enabled: !!account.id },
  );

  const oppsState = useRemoteData<Opportunity[]>(
    ['opportunities', 'by-account', account.id],
    () => OpportunitiesApi.list({ account_id: account.id, page_size: 50 }).then((r) => unwrapList(r, toOpportunity)),
    { enabled: !!account.id },
  );

  // Goals — account-level aspirations (rule: created here, TAGGED onto
  // opportunities from the Deal Goals card, never created from a deal).
  const goalsState = useRemoteData<GoalLike[]>(
    ['goals', 'by-account', account.id],
    () => GoalsApi.list({ account_id: account.id, page_size: 50 }).then((r) => unwrapList(r, toGoalLike)),
    { enabled: !!account.id },
  );
  const [showAddGoal, setShowAddGoal] = useState(false);
  const [editingGoal, setEditingGoal] = useState<GoalLike | null>(null);
  // Per-goal rollup (target vs won vs gap) — GET /goals/{id}/rollup, fetched
  // once the goal list lands. Rule 5: gap is computed ONCE server-side via
  // the Formula Library; this is display-only, never re-derived here.
  const [goalRollups, setGoalRollups] = useState<Record<string, GoalRollup>>({});
  const [rollupsLoading, setRollupsLoading] = useState(false);
  const goalsForRollup = goalsState.status === 'ok' || goalsState.status === 'partial' ? goalsState.data : null;
  useEffect(() => {
    if (!goalsForRollup || goalsForRollup.length === 0) return;
    setRollupsLoading(true);
    Promise.all(goalsForRollup.map((g) => GoalsApi.rollup(g.id).then((r) => [g.id, toGoalRollup(r as Record<string, unknown>)] as const)))
      .then((pairs) => setGoalRollups(Object.fromEntries(pairs)))
      .catch(() => {})
      .finally(() => setRollupsLoading(false));
  }, [goalsForRollup]);

  // ─── Edit-account modal ───────────────────────────────────────────
  // Edit form is the shared AccountEditDrawer (rule 12 — one canonical edit
  // implementation, also used by AccountsGrid's row-action "Edit details").
  const [showEditAccount, setShowEditAccount] = useState(false);

  // ─── AGT-01 Enrichment ─────────────────────────────────────────────
  // Click "Enrich with AI" → calls POST /agents/enrich with account_id →
  // shows the LLM's structured guess (industry / revenue_band /
  // employee_count / decision_makers / recent_news) below the button.
  // Result is informational; admin can copy individual fields into the
  // account via the existing edit flow.
  type EnrichResult = {
    industry?: string | null;
    revenue_band?: string | null;
    employee_count?: number | string | null;
    decision_makers?: Array<string | { name?: string; title?: string; source_url?: string }> | null;
    // Claude returns recent_news as either:
    //   • a plain string,
    //   • an array of strings,
    //   • an array of objects (typically { title/headline, date, source/url, summary }).
    // The renderer below normalises all three shapes to a readable string per item.
    recent_news?: Array<string | Record<string, unknown>> | string | null;
    sources?: string[] | null;
    confidence_self_assessment?: number | null;
    // `unknown`, not `string`: the model returns whatever it likes here —
    // observed as a nested object of research notes. Rendered via asText().
    notes?: unknown;
    _meta?: { web_search_used?: boolean };
  };
  const [enriching, setEnriching] = useState(false);
  // Seconds spent on the current run. A live web-search research call takes up
  // to ~220s server-side (claude_adapter caps tools calls there; nginx and the
  // client both allow 240s), and the dialog used to show a bare "Researching…"
  // for the whole time — so a slow run and a stuck one looked identical, which
  // is what "sometimes it just keeps searching" was. Showing the clock does not
  // make it faster; it makes it legible, and it means the user can tell the
  // difference between working and hung.
  const [enrichElapsed, setEnrichElapsed] = useState(0);
  useEffect(() => {
    if (!enriching) return;
    setEnrichElapsed(0);
    const started = Date.now();
    const t = setInterval(() => {
      setEnrichElapsed(Math.round((Date.now() - started) / 1000));
    }, 1000);
    return () => clearInterval(t);
  }, [enriching]);
  const [enrichResult, setEnrichResult] = useState<EnrichResult | null>(null);
  // True while we look up the cached prior-run result; lets the UI show
  // "Loading saved enrichment…" instead of the empty "click Run" state
  // momentarily before the cached payload arrives.
  const [loadingCachedEnrich, setLoadingCachedEnrich] = useState(false);
  // Captured at the moment of the cached run so the UI can label "Saved
  // <date>" alongside the result — makes it clear when the data was pulled.
  const [enrichedAt, setEnrichedAt] = useState<string | null>(null);
  // Bumped when an enrichment is ACCEPTED so the stored-intelligence panel
  // refetches — approving is exactly when new intelligence appears.
  const [intelReloadKey, setIntelReloadKey] = useState(0);
  // Collapse-by-default — the enrichment can be tall (decision-makers,
  // recent news, sources). Show ~4 lines, then user clicks Show more.
  const [enrichExpanded, setEnrichExpanded] = useState(false);
  // The floating "full size" review dialog — moved out of its own grid card
  // (rule 10, AI-on-demand) and into a header trigger instead.
  const [showEnrichDialog, setShowEnrichDialog] = useState(false);
  // The AgentDecision this result lives in, so Accept/Decline can act on
  // the SAME governed record the backend already tracks — never a
  // parallel apply-my-own-PATCH path. hitl_status mirrors the decision's
  // real state (pending/approved/rejected) so a re-opened, already-decided
  // result doesn't ask the user to decide twice.
  const [enrichDecisionId, setEnrichDecisionId] = useState<string | null>(null);
  const [enrichDecisionStatus, setEnrichDecisionStatus] = useState<string | null>(null);
  const [applyingEnrichDecision, setApplyingEnrichDecision] = useState(false);

  const handleEnrich = async () => {
    setEnriching(true);
    setEnrichResult(null);
    setEnrichExpanded(false);
    setEnrichDecisionId(null);
    setEnrichDecisionStatus(null);
    try {
      const resp = await AgentsApi.enrich({ account_id: account.id }) as {
        decision_id?: string;
        output?: EnrichResult;
      };
      setEnrichResult(resp.output ?? null);
      setEnrichDecisionId(resp.decision_id ?? null);
      setEnrichDecisionStatus('pending');
      setEnrichedAt(new Date().toISOString());
      toast.success("Enrichment ready — review it, then Accept or Decline. Nothing is saved to the account yet.");
    } catch (err) {
      toast.error(formatApiError(err, 'Enrichment failed'));
    } finally {
      setEnriching(false);
    }
  };

  // Accept = approve the SAME AgentDecision the backend already created;
  // approving executes apply_enrichment through the Action Execution
  // Engine in one governed step (never a separate ad-hoc PATCH here). Only
  // industry + revenue_band are ever written by that intent — the dialog
  // below says so explicitly, so Accept never promises more than it does.
  const handleAcceptEnrichment = async () => {
    if (!enrichDecisionId) return;
    setApplyingEnrichDecision(true);
    try {
      await DecisionsApi.accept(enrichDecisionId);
      setEnrichDecisionStatus('approved');
      setIntelReloadKey((k) => k + 1);
      toast.success('Applied to the account — Industry and Revenue band updated.');
      onContactChanged(); // refetches this account's own fields + the outer list
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to apply the enrichment'));
    } finally {
      setApplyingEnrichDecision(false);
    }
  };

  const handleDeclineEnrichment = async () => {
    if (!enrichDecisionId) return;
    setApplyingEnrichDecision(true);
    try {
      await DecisionsApi.dismiss(enrichDecisionId);
      setEnrichDecisionStatus('rejected');
      toast.success('Declined — nothing on the account changed.');
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to decline'));
    } finally {
      setApplyingEnrichDecision(false);
    }
  };

  // When the user opens a different account, clear the prior result and
  // attempt to load any cached AGT-01 decision for the new account.
  // Cached payloads come from agent_decisions (every run is logged there),
  // so the user sees the last enrichment instantly without re-paying the
  // LLM cost. If there's no prior decision, the empty state shows the
  // "Run AGT-01" CTA as before.
  useEffect(() => {
    let cancelled = false;
    setEnrichResult(null);
    setEnrichedAt(null);
    setEnrichExpanded(false);
    setEnrichDecisionId(null);
    setEnrichDecisionStatus(null);
    setLoadingCachedEnrich(true);
    (async () => {
      try {
        const dec = await DecisionsApi.latest('AGT-01', 'accounts', account.id) as
          | { id?: string; output?: EnrichResult; created_at?: string; hitl_status?: string }
          | null;
        if (cancelled) return;
        if (dec && dec.output) {
          setEnrichResult(dec.output);
          setEnrichedAt(dec.created_at ?? null);
          setEnrichDecisionId(dec.id ?? null);
          setEnrichDecisionStatus(dec.hitl_status ?? null);
        }
      } catch {
        // Silently ignore — empty state still renders the Run button.
      } finally {
        if (!cancelled) setLoadingCachedEnrich(false);
      }
    })();
    return () => { cancelled = true; };
  }, [account.id]);

  // ─── Activity Timeline + Log Activity modal ───────────────────────
  // Bumps on every successful Log Activity → triggers a refetch in the
  // ActivityTimeline below so the newly logged entry appears without a
  // page refresh.
  const [showLogActivity, setShowLogActivity] = useState(false);
  // Quick Actions' "Add Note" / "Schedule Meeting" are this SAME modal,
  // just opened with a different starting activity type (rule 12 — one
  // log-activity surface, not a parallel one per shortcut).
  const [logActivityInitialType, setLogActivityInitialType] = useState<'call' | 'note' | 'meeting'>('call');
  const [activityRefreshKey, setActivityRefreshKey] = useState(0);
  // "…" menu → AI intelligence opens the SAME drawer via a ref (hideTrigger)
  // instead of its own button, now that tabs are gone.
  const aiIntelRef = useRef<AiInsightsDrawerHandle>(null);
  // Quick Actions' "Upload Document" opens the SAME Documents panel's
  // picker directly (rule 12), instead of a second upload surface.
  const attachmentPanelRef = useRef<AttachmentPanelHandle>(null);

  // Add-contact modal state
  const [showAddContact, setShowAddContact] = useState(false);
  const [cFirst, setCFirst] = useState('');
  const [cLast, setCLast] = useState('');
  const [cEmail, setCEmail] = useState('');
  const [cPhone, setCPhone] = useState('');
  const [cTitle, setCTitle] = useState('');
  const [cLinkedIn, setCLinkedIn] = useState('');
  const [cIsPrimary, setCIsPrimary] = useState(false);
  const [cIsDecisionMaker, setCIsDecisionMaker] = useState(false);
  const [cIsInfluencer, setCIsInfluencer] = useState(false);
  const [savingContact, setSavingContact] = useState(false);
  const contactGuard = useFieldGuard<'first' | 'last' | 'email'>();

  const openAddContact = () => {
    setCFirst(''); setCLast(''); setCEmail(''); setCPhone(''); setCTitle(''); setCLinkedIn('');
    setCIsPrimary(false); setCIsDecisionMaker(false); setCIsInfluencer(false);
    setShowAddContact(true);
  };

  /** Promote a researched decision-maker into a real Contact.
   *
   *  Opens the SAME add-contact modal as the panel's own button (rule 12), just
   *  pre-filled. Deliberately NOT a silent create: the agent found a name and a
   *  title on the public web and no email, and the form requires one — so a
   *  human confirms who this is and how to reach them before they land in every
   *  contact picker. The name is split first-token / remainder, which is a guess
   *  the human sees and can correct, not a guess we store.
   */
  const openAddContactFromResearch = (person: { name: string; title?: string }) => {
    const parts = (person.name || '').trim().split(/\s+/).filter(Boolean);
    setCFirst(parts[0] ?? '');
    setCLast(parts.slice(1).join(' '));
    setCEmail(''); setCPhone(''); setCLinkedIn('');
    setCTitle(person.title ?? '');
    setCIsPrimary(false);
    // They were surfaced BECAUSE they are a decision-maker; pre-ticking it saves
    // the step without asserting anything the research did not say.
    setCIsDecisionMaker(true);
    setCIsInfluencer(false);
    contactGuard.clear();
    setShowAddContact(true);
  };

  const submitAddContact = async () => {
    if (!cFirst.trim()) return contactGuard.block('first', 'First name is required.');
    if (!cLast.trim()) return contactGuard.block('last', 'Last name is required.');
    if (!cEmail.trim() || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cEmail.trim())) {
      return contactGuard.block('email', 'Valid email is required.');
    }
    contactGuard.clear();
    setSavingContact(true);
    try {
      const body: Record<string, unknown> = {
        account_id: account.id,
        first_name: cFirst.trim(),
        last_name: cLast.trim(),
        email: cEmail.trim(),
        is_primary: cIsPrimary,
        is_decision_maker: cIsDecisionMaker,
        is_influencer: cIsInfluencer,
      };
      if (cPhone.trim()) body.phone = cPhone.trim();
      if (cTitle.trim()) body.title = cTitle.trim();
      // Same normalizer the Contacts forms use (rule 12) — this form posts
      // the same column, so it must accept the same input.
      if (cLinkedIn.trim()) body.linkedin_url = normalizeUrl(cLinkedIn);
      await ContactsApi.create(body);
      contactsState.retry();
      onContactChanged(); // refresh outer list so the contact count updates
      setShowAddContact(false);
      toast.success(`Contact "${cFirst.trim()} ${cLast.trim()}" added`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add contact'));
    } finally {
      setSavingContact(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      className="w-full"
    >
      <div className="space-y-6">
        {/* Grand-record hero — one standard across Lead / Opportunity /
            Account / Contact: a bordered hero card, an h-12 tinted icon, an
            h2 title + subtitle, compact actions top-right. */}
        <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex items-start justify-between">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-primary/10">
              <Building className="h-6 w-6 text-primary" />
            </div>
            <div className="min-w-0">
              <h2 className="truncate text-2xl font-bold tracking-tight">{account.name}</h2>
              <p className="flex flex-wrap items-center gap-x-1.5 text-sm text-muted-foreground">
                <span>{account.region} · {account.industry} · <span className="capitalize">{account.tier} Tier</span></span>
                {account.primaryContactName && (
                  <>
                    <span className="text-border">·</span>
                    <Users className="h-3.5 w-3.5" />
                    {account.primaryContactId ? (
                      <Link
                        to={`/contacts?contact_id=${account.primaryContactId}`}
                        className="underline-offset-2 transition-colors hover:text-foreground hover:underline"
                        title={`Open ${account.primaryContactName}`}
                      >
                        {account.primaryContactName}
                      </Link>
                    ) : account.primaryContactName}
                  </>
                )}
              </p>
            </div>
          </div>
          <div className="flex flex-col items-end gap-1.5">
            {/* Row 1 — record lifecycle (view/edit/enable-disable/delete/close). */}
            <div className="flex items-center gap-1">
              <BriefButton kind="accounts" id={account.id} />
              <BookmarkToggle entityType="account" entityId={account.id} label={account.name} />
              <button
                onClick={() => setShowEditAccount(true)}
                title="Edit account details"
                className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium hover:bg-accent"
              >
                <Pencil className="h-3 w-3" /> Edit
              </button>
              {/* CRUD lifecycle (soft-delete-only) — enable/disable + delete. */}
              {isInactive ? (
                <button onClick={() => setLifecycleAction('reactivate')}
                  title="Re-enable this account"
                  className="inline-flex items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary hover:bg-primary/20">
                  Reactivate
                </button>
              ) : (
                <button onClick={() => setLifecycleAction('deactivate')}
                  title="Disable this account (reversible)"
                  className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium hover:bg-accent">
                  Deactivate
                </button>
              )}
              {canDelete && (
                <button onClick={() => setLifecycleAction('delete')}
                  title="Delete this account (soft — recoverable)"
                  className="inline-flex items-center gap-1 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive hover:bg-destructive/20">
                  <Trash2 className="h-3 w-3" /> Delete
                </button>
              )}
              <button onClick={onClose} className="rounded-md p-1 hover:bg-accent text-muted-foreground"><X className="h-4 w-4" /></button>
            </div>
            {/* Row 2 — the two AI surfaces on this page, kept apart from
                lifecycle actions and from each other's function: Enrich
                (governed, writes industry/revenue_band on Accept) vs. AI
                intelligence (read-only Customer Workspace deep-dive —
                Expansion/Commitments/Next-Best-Action/Risks/Memory). Neither
                is stapled above the data (rule 10) — both open on demand. */}
            <div className="flex items-center gap-1">
              {account.status === 'active_customer' && (
                <button
                  onClick={() => aiIntelRef.current?.open()}
                  title="Open the Customer Workspace deep-dive (Expansion, Commitments, Next Best Action, Risks, Memory) — read-only"
                  className="inline-flex items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary hover:bg-primary/20"
                >
                  <Sparkles className="h-3 w-3" /> AI Intelligence
                </button>
              )}
            </div>
          </div>
        </div>
        </div>

        {/* What a PREVIOUS approved run left behind — decision-makers, news and
            their sources. Stored data about the account, not the transient
            output of a run: closing the dialog used to be the moment all of it
            was lost.

            MOVED here 2026-08-19: it used to sit inside the header's right-hand
            ACTION column, so it shared a flex row with the account name. As
            plain text that only left it oddly right-aligned; once it became a
            card with a two-column body it demanded real width and squeezed the
            name to "A…". A full-width sibling below the header cannot disturb
            either. */}
        <AccountIntelligencePanel
          accountId={account.id}
          reloadKey={intelReloadKey}
          onEnrich={() => setShowEnrichDialog(true)}
          enriching={enriching}
          onAddContact={openAddContactFromResearch}
          // `contactsState` is already loaded for the Contacts panel below;
          // passing it lets the research list label people the StaffMind already
          // knows instead of offering to add them a second time. While it is
          // loading (or if it failed, or is a partial page) we pass nothing, so
          // every person shows "Add" — the safe direction: a duplicate the user
          // can see beats silently hiding the only way to add someone.
          existingContacts={
            contactsState.status === 'ok' || contactsState.status === 'partial'
              ? contactsState.data
              : undefined
          }
          accountIndustry={account.industry}
        />

        {/* Mini stat row — the enterprise-standard MetricCard (rule 12),
            matching the Deal Workspace's equivalent row. Each tile keeps its
            explanatory tooltip via a wrapping title="" (hover anywhere on
            the card, not just the label). */}
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-6">
          <div title="Sum of Total Contract Value across every open opportunity on this account. Click to view them.">
            <MetricCard
              label="Open Total Contract Value"
              value={formatCurrency(account.totalOpenTcv)}
              sublabel={`Across ${account.openOpps} opportunit${account.openOpps === 1 ? 'y' : 'ies'}`}
              href={`/opportunities?account_id=${account.id}&open_only=true`}
            />
          </div>
          <div title="Number of opportunities on this account that have not yet been won or lost. Click to view them.">
            <MetricCard
              label="Open Opportunities"
              value={account.openOpps}
              sublabel="View opportunities"
              href={`/opportunities?account_id=${account.id}&open_only=true`}
            />
          </div>
          {/* Closed history (2026-08-04) — how many deals this account has
              won/lost is a first-class question; open-only tiles hid it. */}
          <div title="Opportunities on this account closed as Won. Click to view them.">
            <MetricCard label="Won" value={account.wonOpps} sublabel="View won deals"
              href={`/opportunities?account_id=${account.id}&filter=closed_won`} />
          </div>
          <div title="Opportunities on this account closed as Lost. Click to view them.">
            <MetricCard label="Lost" value={account.lostOpps} sublabel="View lost deals"
              href={`/opportunities?account_id=${account.id}&filter=closed_lost`} />
          </div>
          <div title="Total contacts registered on this account. Click to view them.">
            <MetricCard
              label="Contacts"
              value={account.contacts}
              sublabel="View contacts"
              href={`/contacts?account_id=${account.id}`}
            />
          </div>
          <div title="Revenue-band tier for this account.">
            <MetricCard label="Tier" value={<span className="capitalize">{account.tier}</span>} sublabel="Account tier"
              info="Derived from the account's revenue band: Enterprise = over $1B · Strategic = $250M–$1B · Growth = under $250M. Growth is also the default shown when no revenue band has been set yet (e.g. before Enrich with AI or a manual edit) — so 'Growth' can mean either a smaller company or simply an unknown one." />
          </div>
        </div>

        {/* Flat dashboard grid (replaces the old Overview/Activity tab
            split — one page, no tabs). Health/Contract/Renewal only exist
            once there's a customer workspace to read (active_customer);
            for a prospect they're an honest omission, not a fake card, so
            the grid naturally reflows to 2 rows of 3 instead of 3. Activity
            History + Documents follow as their own full-width rows below —
            always visible now, never tab-gated. */}
        <div className="grid gap-4 lg:grid-cols-3">
          {account.status === 'active_customer' && <CustomerHealthCard accountId={account.id} />}

          {/* Account details — the enterprise field set (0044). Always shown,
              prospect or customer, so the fundamentals are never buried. */}
          {(() => {
            const addr = [account.addressStreet1, account.addressStreet2, account.addressCity,
              account.addressState, account.addressPostalCode, countryName(account.country)]
              .filter(Boolean).join(', ');
            const rows: Array<[string, React.ReactNode]> = [];
            if (account.website) rows.push(['Website', <a href={account.website.startsWith('http') ? account.website : `https://${account.website}`} target="_blank" rel="noreferrer" className="text-primary hover:underline">{account.website}</a>]);
            if (account.phone) rows.push(['Phone', account.phone]);
            rows.push(['Industry', account.industryRaw ?? '—']);
            if (account.ownership) rows.push(['Ownership', account.ownership]);
            if (account.employeeCount != null) rows.push(['Employees', account.employeeCount.toLocaleString()]);
            if (account.annualRevenue != null) rows.push(['Annual revenue', formatCurrency(account.annualRevenue)]);
            if (account.domain) rows.push(['Domain', account.domain]);
            if (account.parentAccountId) rows.push(['Parent account', <Link to={`/accounts?account_id=${account.parentAccountId}`} className="text-primary hover:underline">{account.parentAccountName ?? 'View'}</Link>]);
            if (account.primaryContactId) rows.push(['Primary contact', <Link to={`/contacts?contact_id=${account.primaryContactId}`} className="text-primary hover:underline">{account.primaryContactName ?? 'View'}</Link>]);
            if (addr) rows.push(['Address', addr]);
            return (
              <div className="rounded-xl border border-border bg-card p-4 shadow-card">
                <div className="mb-3 flex items-center justify-between">
                  <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <Building className="h-3.5 w-3.5 text-primary" /> Account details
                  </p>
                  <button onClick={() => setShowEditAccount(true)} className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium hover:bg-accent">
                    <Pencil className="h-3 w-3" /> Edit
                  </button>
                </div>
                <div className="space-y-2">
                  {rows.map(([k, v], i) => (
                    <div key={i} className="flex items-start justify-between gap-3 text-sm">
                      <span className="shrink-0 text-muted-foreground">{k}</span>
                      <span className="min-w-0 flex-1 break-words text-right font-medium">{v}</span>
                    </div>
                  ))}
                </div>
                {account.description && (
                  <p className="mt-3 rounded-md bg-muted/40 p-2 text-sm leading-relaxed text-foreground">{account.description}</p>
                )}
              </div>
            );
          })()}

          <div className="rounded-xl border border-border bg-card p-4 shadow-card">
            <div className="mb-2 flex items-center justify-between">
              <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <Users className="h-3 w-3 text-primary" />
                {/* "Contacts", not "Key Stakeholders" — users coming from D365
                    look for the word Contacts and read its absence as a broken
                    account↔contact mapping (2026-08-04). */}
                Contacts{account.contacts ? ` (${account.contacts})` : ''}
              </p>
              <button
                onClick={openAddContact}
                className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
              >
                <UserPlus2 className="h-3 w-3" /> Add contact
              </button>
            </div>
            {contactsState.status === 'loading' ? (
              <PanelNote>
                <Loader2 className="h-3 w-3 animate-spin" /> Loading contacts…
              </PanelNote>
            ) : contactsState.status === 'down' ? (
              <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 px-3 py-2 text-xs text-destructive">
                Couldn't load contacts.
                <button onClick={contactsState.retry} className="ml-2 underline hover:no-underline">Retry</button>
              </div>
            ) : contactsState.status === 'forbidden' ? (
              <p className="text-xs text-muted-foreground italic">Contacts on this account are restricted for your role.</p>
            ) : (() => {
              const rows = contactsState.status === 'ok' || contactsState.status === 'partial' ? contactsState.data : [];
              if (rows.length === 0) {
                return (
                  <PanelNote>
                    No contacts on this account yet — use <span className="font-medium">Add contact</span> above to register the first one.
                  </PanelNote>
                );
              }
              return (
                // A long stakeholder list scrolls WITHIN the card instead of
                // growing it — every card in the 3-col grid keeps a
                // consistent height regardless of contact count.
                <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                  {rows.map(contact => (
                    <Link
                      key={contact.id}
                      to={`/contacts?contact_id=${contact.id}`}
                      title={`Open ${contact.name}`}
                      className="flex items-center gap-2 rounded-lg border border-border p-2 transition-colors hover:border-primary/40 hover:bg-accent/40"
                    >
                      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">
                        {contact.avatar}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="flex items-center gap-1 text-xs font-medium truncate">
                          <span className="truncate">{contact.name}</span>
                          {contact.isPrimary && (
                            <Star className="h-3 w-3 shrink-0 fill-warning text-warning" aria-label="Primary contact" />
                          )}
                        </p>
                        <p className="text-xs text-muted-foreground truncate">{contact.title || contact.email}</p>
                      </div>
                      <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs capitalize ${
                        contact.role === 'decision-maker' ? 'bg-primary/10 text-primary' :
                        contact.role === 'champion' ? 'bg-success/10 text-success' :
                        contact.role === 'influencer' ? 'bg-info/10 text-info' :
                        'bg-muted text-muted-foreground'
                      }`}>{contact.role.replace('-', ' ')}</span>
                    </Link>
                  ))}
                  {account.contacts > rows.length && (
                    <Link
                      to={`/contacts?account_id=${account.id}`}
                      className="block rounded-lg border border-dashed border-border px-3 py-2 text-center text-xs font-medium text-primary hover:bg-accent"
                    >
                      Showing {rows.length} of {account.contacts} — View all contacts →
                    </Link>
                  )}
                </div>
              );
            })()}
          </div>

          <div className="rounded-xl border border-border bg-card p-4 shadow-card">
            <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
              <Briefcase className="h-3 w-3 text-primary" />
              Opportunities
            </p>
            {oppsState.status === 'loading' ? (
              <PanelNote>
                <Loader2 className="h-3 w-3 animate-spin" /> Loading opportunities…
              </PanelNote>
            ) : oppsState.status === 'down' ? (
              <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 px-3 py-2 text-xs text-destructive">
                Couldn't load opportunities.
                <button onClick={oppsState.retry} className="ml-2 underline hover:no-underline">Retry</button>
              </div>
            ) : (() => {
              const rows = oppsState.status === 'ok' || oppsState.status === 'partial' ? oppsState.data : [];
              const open = rows.filter((o) => o.stage !== 'closed_won' && o.stage !== 'closed_lost');
              const won = rows.filter((o) => o.stage === 'closed_won');
              const lost = rows.filter((o) => o.stage === 'closed_lost');
              if (rows.length === 0) {
                return (
                  <PanelNote>
                    <Inbox className="mr-1 inline h-3 w-3" />
                    No opportunities on this account yet. Promote a qualified lead from <Link to="/leads" className="font-medium text-primary hover:underline">Leads</Link> to create one.
                  </PanelNote>
                );
              }
              // A closed deal's history is part of the account's story — an
              // account with 12 lost deals and 0 open is NOT "no opportunities"
              // (2026-08-04: post-D365-import, whole account books were
              // invisible here because only ACTIVE deals rendered).
              const CLOSED_SHOWN = 6;
              const closed = [...won, ...lost];
              return (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="rounded-full border border-border px-2 py-0.5 font-medium">{open.length} open</span>
                    <span className="rounded-full border border-border px-2 py-0.5 font-medium text-emerald-600 dark:text-emerald-400">{won.length} won</span>
                    {/* Lost is RED, not gray — gray read as neutral next to the
                        green Won and the two were indistinguishable at a glance. */}
                    <span className="rounded-full border border-border px-2 py-0.5 font-medium text-destructive">{lost.length} lost</span>
                  </div>
                  {open.map(opp => (
                    <Link
                      to={`/deals/${opp.id}`}
                      key={opp.id}
                      className="group block rounded-lg border border-border p-2 transition-all hover:border-primary/40 hover:bg-accent/30"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <p className="truncate text-xs font-medium group-hover:text-primary">{opp.name}</p>
                        <div className="flex items-center gap-1 shrink-0">
                          <span className="text-xs font-bold">{formatCurrency(opp.value, (opp.currency ?? 'USD') as Currency)}</span>
                          <ChevronRight className="h-3 w-3 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
                        </div>
                      </div>
                      <div className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
                        <span className="capitalize">{opp.stage.replace('_', ' ')}</span>
                        <span>·</span>
                        <span>{opp.probability}%</span>
                      </div>
                    </Link>
                  ))}
                  {closed.slice(0, CLOSED_SHOWN).map(opp => (
                    <Link
                      to={`/deals/${opp.id}`}
                      key={opp.id}
                      className="group block rounded-lg border border-border/60 p-2 opacity-80 transition-all hover:border-primary/40 hover:bg-accent/30 hover:opacity-100"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <p className="truncate text-xs font-medium group-hover:text-primary">{opp.name}</p>
                        <div className="flex items-center gap-1.5 shrink-0">
                          <span className="text-xs font-bold">{formatCurrency(opp.value, (opp.currency ?? 'USD') as Currency)}</span>
                          <span className={`rounded px-1.5 py-0.5 text-xs font-semibold uppercase ${opp.stage === 'closed_won' ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' : 'bg-destructive/10 text-destructive'}`}>
                            {opp.stage === 'closed_won' ? 'Won' : 'Lost'}
                          </span>
                        </div>
                      </div>
                    </Link>
                  ))}
                  {(closed.length > CLOSED_SHOWN || account.openOpps > open.length) && (
                    <Link
                      to={`/opportunities?account_id=${account.id}`}
                      className="block rounded-lg border border-dashed border-border px-3 py-2 text-center text-xs font-medium text-primary hover:bg-accent"
                    >
                      View all {rows.length} opportunities on this account →
                    </Link>
                  )}
                </div>
              );
            })()}
          </div>

          {/* Goals — account-level aspirations. This is the ONE place a goal is
              created (rule 12); the Deal Goals card on an opportunity only
              tags/untags goals that already exist here, scoped to this same
              account. */}
          <div className="rounded-xl border border-border bg-card p-4 shadow-card">
            <div className="mb-2 flex items-center justify-between">
              <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <Target className="h-3 w-3 text-primary" />
                Goals{goalsState.status === 'ok' || goalsState.status === 'partial' ? ` (${goalsState.data.length})` : ''}
              </p>
              <button
                onClick={() => setShowAddGoal(true)}
                className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
              >
                <Plus className="h-3 w-3" /> Add goal
              </button>
            </div>
            {goalsState.status === 'loading' ? (
              <PanelNote>
                <Loader2 className="h-3 w-3 animate-spin" /> Loading goals…
              </PanelNote>
            ) : goalsState.status === 'down' ? (
              <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 px-3 py-2 text-xs text-destructive">
                Couldn't load goals.
                <button onClick={goalsState.retry} className="ml-2 underline hover:no-underline">Retry</button>
              </div>
            ) : (() => {
              const rows = goalsState.status === 'ok' || goalsState.status === 'partial' ? goalsState.data : [];
              if (rows.length === 0) {
                return (
                  <PanelNote>
                    No goals set for this account yet — use <span className="font-medium">Add goal</span> above to set the first one.
                  </PanelNote>
                );
              }
              return (
                <div className="space-y-2">
                  {rows.map((g) => (
                    <div key={g.id} className="group rounded-lg border border-border p-2">
                      <div className="flex items-center justify-between gap-2">
                        <p className="truncate text-xs font-medium">{g.name}</p>
                        <span className="flex shrink-0 items-center gap-1.5">
                          <span className={`rounded-full px-2 py-0.5 text-xs capitalize ${
                            g.status === 'achieved' ? 'bg-success/10 text-success'
                            : g.status === 'abandoned' ? 'bg-muted text-muted-foreground'
                            : 'bg-primary/10 text-primary'
                          }`}>{g.status}</span>
                          <button
                            onClick={() => setEditingGoal(g)}
                            title="Edit goal"
                            className="rounded p-0.5 text-muted-foreground opacity-0 transition-opacity hover:bg-accent hover:text-foreground group-hover:opacity-100"
                          >
                            <Pencil className="h-3 w-3" />
                          </button>
                        </span>
                      </div>
                      <p className="text-xs text-muted-foreground">FY{g.fiscal_year}</p>
                      <GoalProgressBar
                        rollup={goalRollups[g.id] ?? null}
                        loading={rollupsLoading && !goalRollups[g.id]}
                        currency={g.target_currency}
                      />
                    </div>
                  ))}
                </div>
              );
            })()}
          </div>

          {/* Quick Actions — three real actions, not four decorative ones.
              "Schedule Meeting" is deliberately NOT a calendar integration —
              this app only ever INGESTS Graph calendar data (006-INTEGRATIONS
              §4: Calendars.Read, never write); it opens the SAME Log Activity
              modal preset to a future-dated 'meeting', which the modal itself
              already labels "Activity scheduled" on submit. "Add Note" is the
              same modal preset to 'note'. Reusing the ONE log-activity surface
              (rule 12), not three parallel fake buttons. */}
          <div className="rounded-xl border border-border bg-card p-4 shadow-card">
            <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
              <Sparkles className="h-3 w-3 text-primary" /> Quick Actions
            </p>
            <div className="space-y-1.5">
              <button
                onClick={() => { setLogActivityInitialType('call'); setShowLogActivity(true); }}
                className="group flex w-full items-center justify-between rounded-lg border border-border p-2 text-xs font-medium transition-colors hover:border-primary/40 hover:bg-accent/40"
              >
                <span className="inline-flex items-center gap-2"><MessageSquarePlus className="h-3.5 w-3.5 text-primary" /> Log Activity</span>
                <ChevronRight className="h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
              <button
                onClick={() => { setLogActivityInitialType('note'); setShowLogActivity(true); }}
                className="group flex w-full items-center justify-between rounded-lg border border-border p-2 text-xs font-medium transition-colors hover:border-primary/40 hover:bg-accent/40"
              >
                <span className="inline-flex items-center gap-2"><FileText className="h-3.5 w-3.5 text-primary" /> Add Note</span>
                <ChevronRight className="h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
              <button
                onClick={() => { setLogActivityInitialType('meeting'); setShowLogActivity(true); }}
                className="group flex w-full items-center justify-between rounded-lg border border-border p-2 text-xs font-medium transition-colors hover:border-primary/40 hover:bg-accent/40"
              >
                <span className="inline-flex items-center gap-2"><CalendarClock className="h-3.5 w-3.5 text-primary" /> Schedule Meeting</span>
                <ChevronRight className="h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
              <button
                onClick={() => attachmentPanelRef.current?.openUploadPicker()}
                className="group flex w-full items-center justify-between rounded-lg border border-border p-2 text-xs font-medium transition-colors hover:border-primary/40 hover:bg-accent/40"
              >
                <span className="inline-flex items-center gap-2"><Upload className="h-3.5 w-3.5 text-primary" /> Upload Document</span>
                <ChevronRight className="h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
            </div>
          </div>

          {account.status === 'active_customer' && (<>
            <CustomerRenewalCard accountId={account.id} />
            <CustomerContractCard accountId={account.id} />
          </>)}
        </div>

      {/* Activity History + Documents — always visible now, no tab gate.
          The Activity card is now the SHARED RecordHistoryCard, which adds a
          Changes segment (audit history) beside the activity list. The card
          owns the heading, so ActivityTimeline is told not to print its own. */}
      {/* History + Documents side by side — the same pairing the Lead and the
          Deal use, so all three records read alike (one design, all entities).
          `fill` pins the history card to a fixed height so a long change list
          scrolls INSIDE it rather than stretching the row and dragging
          Documents down with it; `lg:items-stretch` keeps the pair level. */}
      <div className="grid gap-4 lg:grid-cols-2 lg:items-stretch">
        <RecordHistoryCard
          entityType="accounts"
          entityId={account.id}
          changesRefreshKey={activityRefreshKey}
          fill
          className="p-5"
          headerActions={(
            <button
              onClick={() => { setLogActivityInitialType('call'); setShowLogActivity(true); }}
              className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
            >
              <MessageSquarePlus className="h-3 w-3" /> Log Activity
            </button>
          )}
          activity={(
            <ActivityTimeline
              accountId={account.id}
              refreshKey={activityRefreshKey}
              showHeader={false}
              fill
            />
          )}
        />
        {/* Card, matching Documents on Lead / Contact / Deal (one design,
            all entities — the UX consistency mandate). */}
        <div className="flex h-full min-h-0 flex-col overflow-y-auto rounded-xl border border-border bg-card p-5 shadow-card">
          <AttachmentPanel ref={attachmentPanelRef} entityType="account" entityId={account.id} />
        </div>
      </div>

      {/* News on the company, under its history; renders only while research is on. */}
      <NewsCard compact kind="accounts" recordId={account.id} />

      {/* Deep-dive AI surface (Expansion/Commitments/Next Best Action/Risks/
          Memory) — opened on demand from the hero's "…" menu, hideTrigger
          keeps this the ONE drawer instance (no parallel copy). */}
      {account.status === 'active_customer' && (
        <AiInsightsDrawer
          ref={aiIntelRef}
          hideTrigger
          title="Customer intelligence"
          description="Health, risks, renewal, expansion and memory for this account — composed by the Customer Workspace."
        >
          <CustomerIntelligenceDeepDive accountId={account.id} />
        </AiInsightsDrawer>
      )}
      </div>

      {/* Enrich with AI — the floating review dialog (rule 10: AI-on-demand,
          triggered from the header, never stapled above the data). Accept
          approves the SAME AgentDecision the backend already created,
          which executes apply_enrichment through the governed Action
          Execution Engine — never a parallel ad-hoc PATCH here. Since
          2026-08-19 that intent ALSO writes employee_count onto the account
          and stores decision-makers / news / sources as account
          intelligence, so this dialog no longer describes them as
          "not saved" — it used to, and saying so now would be a lie about
          what Accept does. */}
      <Dialog open={showEnrichDialog} onOpenChange={(o) => { if (!o) setShowEnrichDialog(false); }}>
        <DialogContent className="max-h-[85vh] max-w-2xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-primary" /> Enrich with AI
            </DialogTitle>
          </DialogHeader>

          {loadingCachedEnrich && !enrichResult && (
            <p className="inline-flex items-center justify-center gap-1.5 py-8 text-center text-sm italic text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading saved enrichment…
            </p>
          )}

          {!loadingCachedEnrich && !enrichResult && !enriching && (
            <div className="py-6 text-center">
              <p className="mx-auto mb-3 max-w-sm text-sm text-muted-foreground">
                Ask the agent to research this account and suggest Industry, Revenue band, Employee count, Decision-makers and Recent news.
              </p>
              <button
                onClick={handleEnrich}
                className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow"
              >
                Run enrichment
              </button>
            </div>
          )}

          {enriching && (
            <div className="py-8 text-center">
              <p className="inline-flex items-center justify-center gap-1.5 text-sm italic text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" /> Researching…
                {/* The elapsed clock is the whole point: a research call that
                    searches the web legitimately runs for minutes, and without
                    a moving number a slow run is indistinguishable from a dead
                    one. */}
                <span className="not-italic tabular-nums">{enrichElapsed}s</span>
              </p>
              <p className="mx-auto mt-2 max-w-sm text-xs text-muted-foreground">
                {enrichElapsed < 30
                  ? 'The agent is searching the web and reading sources. This usually takes 20–60 seconds.'
                  : enrichElapsed < 150
                    ? 'Still going — a thorough search on a large company can take a couple of minutes.'
                    : 'Taking unusually long. It will stop on its own at about 4 minutes; you can close this and run it again.'}
              </p>
            </div>
          )}

          {enrichResult && !enriching && (
            <div className="space-y-3 text-sm">
              {/* `web_search_used` records that the request was ALLOWED to
                  search, not that anything was found or cited — so the "sources
                  cited below" half of the claim has to be checked against the
                  sources that are actually there. It promised citations over an
                  empty result, which is the quiet kind of fake AI rule 3
                  forbids. */}
              {enrichResult._meta?.web_search_used === true ? (
                (Array.isArray(enrichResult.sources) && enrichResult.sources.length > 0) ? (
                  <p className="rounded-md border border-success/30 bg-success/10 px-2 py-1 text-xs text-success">
                    Live web search · sources cited below
                  </p>
                ) : (
                  <p className="rounded-md border border-warning/30 bg-warning/10 px-2 py-1 text-xs text-warning">
                    Live web search ran, but returned no citations · treat anything below as unverified
                  </p>
                )
              ) : enrichResult._meta?.web_search_used === false ? (
                <p className="rounded-md border border-warning/30 bg-warning/10 px-2 py-1 text-xs text-warning">
                  Training-data only (web search unavailable) · may be stale, verify manually
                </p>
              ) : null}

              {/* Will be written by apply_enrichment (the ONLY two fields
                  that intent maps — see action_engine.py) if Accepted. An
                  "unknown"-style non-answer is truthy but not a real value —
                  isUnusableEnrichValue keeps this claim honest (it also
                  drives the Accept button's disabled state below). */}
              {(() => {
                const industryUsable = !isUnusableEnrichValue(enrichResult.industry);
                const revenueBandUsable = !isUnusableEnrichValue(enrichResult.revenue_band);
                // Mirrors _as_headcount server-side: a real integer or
                // nothing. "about 5,000" counts, "unknown" and "50-200" do
                // not — so the dialog promises exactly what will land.
                const headcount = (() => {
                  const raw = enrichResult.employee_count;
                  if (typeof raw === 'number') return Number.isFinite(raw) && raw >= 1 ? raw : null;
                  if (typeof raw !== 'string') return null;
                  const m = /^(?:about|approx\.?|~|over|under)?(\d+)\+?$/i.exec(raw.replace(/[,\s]/g, ''));
                  return m ? Number(m[1]) : null;
                })();
                return (
                  <div className="rounded-lg border border-primary/20 bg-primary/5 p-3">
                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-primary">
                      Will be saved to the account if you Accept
                    </p>
                    <div className="space-y-1.5">
                      {industryUsable ? (
                        <EnrichRow label="Industry" value={enrichResult.industry as string} />
                      ) : (
                        <p className="text-xs italic text-muted-foreground">
                          {enrichResult.industry ? "No usable industry — the agent couldn't determine one (see reference below)." : 'No industry suggested.'}
                        </p>
                      )}
                      {headcount !== null && (
                        <EnrichRow label="Employees" value={String(headcount)} />
                      )}
                      {revenueBandUsable ? (
                        <EnrichRow label="Revenue band" value={String(enrichResult.revenue_band)} />
                      ) : (
                        <p className="text-xs italic text-muted-foreground">
                          {enrichResult.revenue_band ? "No usable revenue band — the agent couldn't determine one." : 'No revenue band suggested.'}
                        </p>
                      )}
                    </div>
                  </div>
                );
              })()}

              {/* Decision-makers, news and sources are now KEPT — they are
                  stored as account intelligence rather than written onto
                  account columns (they are time-varying observations with
                  provenance, not attributes of the account). This block also
                  still surfaces an unusable industry/revenue_band answer, so
                  nothing the agent said is hidden; it just isn't offered as
                  something Accept will write into a field. */}
              <div className="rounded-lg border border-border p-3">
                <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Kept as account intelligence · the agent's notes are not written into fields
                </p>
                <div className="space-y-2 text-xs">
                  {enrichResult.industry && isUnusableEnrichValue(enrichResult.industry) && (
                    <EnrichRow label="Industry (agent's note)" value={enrichResult.industry} />
                  )}
                  {enrichResult.revenue_band && isUnusableEnrichValue(enrichResult.revenue_band) && (
                    <EnrichRow label="Revenue band (agent's note)" value={String(enrichResult.revenue_band)} />
                  )}
                  {Array.isArray(enrichResult.decision_makers) && enrichResult.decision_makers.length > 0 && (
                    <div>
                      <p className="text-muted-foreground mb-0.5">Decision-makers</p>
                      <ul className="ml-3 list-disc">
                        {enrichResult.decision_makers.slice(0, 5).map((dm, i) => (
                          <li key={i}>{typeof dm === 'string' ? dm : `${dm.name ?? '—'}${dm.title ? ` (${dm.title})` : ''}`}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {enrichResult.recent_news && (() => {
                    const formatItem = (n: unknown): string => {
                      if (typeof n === 'string') return n;
                      if (n && typeof n === 'object') {
                        const o = n as Record<string, unknown>;
                        const title = String(o.title ?? o.headline ?? o.summary ?? o.text ?? '').trim();
                        const date = o.date ?? o.published_at ?? o.timestamp;
                        const source = o.source ?? o.publisher ?? o.url;
                        const parts: string[] = [];
                        if (title) parts.push(title);
                        const meta: string[] = [];
                        if (date) meta.push(String(date));
                        if (source) meta.push(String(source));
                        if (meta.length) parts.push(`(${meta.join(' · ')})`);
                        if (parts.length) return parts.join(' ');
                        try { return JSON.stringify(o); } catch { return '—'; }
                      }
                      return String(n ?? '');
                    };
                    const items = Array.isArray(enrichResult.recent_news)
                      ? enrichResult.recent_news.map(formatItem).filter((s) => s.length > 0)
                      : [String(enrichResult.recent_news)];
                    if (items.length === 0) return null;
                    return (
                      <div>
                        <p className="text-muted-foreground mb-0.5">Recent news</p>
                        <ul className="ml-3 list-disc space-y-0.5 text-foreground/90">
                          {items.map((line, i) => <li key={i}>{line}</li>)}
                        </ul>
                      </div>
                    );
                  })()}
                  {enrichResult.notes && (
                    <div>
                      <p className="text-muted-foreground mb-0.5">Notes</p>
                      <p className="whitespace-pre-wrap text-foreground/90">{asText(enrichResult.notes)}</p>
                    </div>
                  )}
                  {Array.isArray(enrichResult.sources) && enrichResult.sources.length > 0 && (
                    <div>
                      <p className="text-muted-foreground mb-0.5">Sources</p>
                      <ul className="ml-3 list-disc space-y-0.5 break-all">
                        {enrichResult.sources.slice(0, 8).map((url, i) => (
                          <li key={i}>
                            <a href={url} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">{url}</a>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </div>

              {/* Decide — Accept executes apply_enrichment (governed,
                  audited); Decline rejects the same decision. Never
                  auto-applied just by running the agent. */}
              {enrichDecisionStatus === 'pending' && (
                <div className="flex items-center justify-between gap-3 border-t border-border pt-3">
                  <p className="text-xs text-muted-foreground">Review the fields above, then decide.</p>
                  <div className="flex shrink-0 gap-2">
                    <button
                      onClick={handleDeclineEnrichment}
                      disabled={applyingEnrichDecision}
                      className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent disabled:opacity-50"
                    >
                      Decline
                    </button>
                    {(() => {
                      const nothingUsable = isUnusableEnrichValue(enrichResult.industry) && isUnusableEnrichValue(enrichResult.revenue_band);
                      return (
                        <button
                          onClick={handleAcceptEnrichment}
                          disabled={applyingEnrichDecision || nothingUsable}
                          title={nothingUsable ? "Nothing to apply — the agent didn't return a usable industry or revenue band." : undefined}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-success px-3 py-1.5 text-sm font-medium text-white hover:bg-success/90 disabled:opacity-50"
                        >
                          {applyingEnrichDecision ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Applying…</> : <>Accept & apply</>}
                        </button>
                      );
                    })()}
                  </div>
                </div>
              )}
              {enrichDecisionStatus === 'approved' && (
                <div className="flex items-center gap-2 border-t border-border pt-3 text-xs font-medium text-success">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Applied to the account.
                </div>
              )}
              {enrichDecisionStatus === 'rejected' && (
                <div className="flex items-center gap-2 border-t border-border pt-3 text-xs font-medium text-muted-foreground">
                  <X className="h-3.5 w-3.5" /> Declined — nothing changed.
                </div>
              )}

              <div className="flex items-center justify-between border-t border-border pt-3">
                <p className="text-xs italic text-muted-foreground">
                  {enrichedAt && <>Last run <span className="font-medium not-italic text-foreground/80">{formatDateTime(enrichedAt)}</span></>}
                </p>
                <button
                  onClick={handleEnrich}
                  disabled={enriching}
                  className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs font-medium hover:bg-accent disabled:opacity-50"
                >
                  <RefreshCw className="h-3 w-3" /> Re-enrich
                </button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>

      <GoalQuickCreateModal
        open={showAddGoal || !!editingGoal}
        goal={editingGoal}
        onClose={() => { setShowAddGoal(false); setEditingGoal(null); }}
        accountId={account.id}
        accountName={account.name}
        onCreated={() => goalsState.retry()}
        onUpdated={() => goalsState.retry()}
      />

      {/* CRUD lifecycle confirm — the shared dialog (no per-page copy). */}
      <ConfirmActionDialog
        open={lifecycleAction !== null}
        onClose={() => setLifecycleAction(null)}
        onConfirm={runLifecycle}
        tone={lifecycleAction === 'delete' ? 'danger' : 'default'}
        title={
          lifecycleAction === 'delete' ? 'Delete account?'
          : lifecycleAction === 'reactivate' ? 'Reactivate account?'
          : 'Deactivate account?'
        }
        confirmLabel={
          lifecycleAction === 'delete' ? 'Delete'
          : lifecycleAction === 'reactivate' ? 'Reactivate'
          : 'Deactivate'
        }
        message={
          lifecycleAction === 'delete'
            ? <><span className="font-medium text-foreground">{account.name}</span> will be removed from lists. This is a soft delete — it can be recovered by an admin; nothing is permanently erased.</>
          : lifecycleAction === 'reactivate'
            ? <>Re-enable <span className="font-medium text-foreground">{account.name}</span> and return it to the active list.</>
            : <>Disable <span className="font-medium text-foreground">{account.name}</span>. It stays on file and can be reactivated anytime; open work is unaffected.</>
        }
      />

      <LogActivityModal
        open={showLogActivity}
        onClose={() => setShowLogActivity(false)}
        onLogged={() => setActivityRefreshKey((k) => k + 1)}
        accountId={account.id}
        anchorLabel={account.name}
        initialType={logActivityInitialType}
      />

      {/* Edit-account drawer — the ONE canonical edit implementation
          (AccountsGrid's row-action "Edit details" uses the same component). */}
      <AccountEditDrawer
        open={showEditAccount}
        accountId={showEditAccount ? account.id : null}
        onClose={() => setShowEditAccount(false)}
        onSaved={() => { onContactChanged(); setShowEditAccount(false); }}
      />

      {/* Add-contact modal */}
      <Dialog open={showAddContact} onOpenChange={(o) => { if (!o && !savingContact) setShowAddContact(false); }}>
        <DialogContent className="max-w-md gap-0 rounded-2xl sm:rounded-2xl border-border bg-card shadow-2xl">
              <div className="mb-4 flex items-center gap-2">
                <UserPlus2 className="h-5 w-5 text-primary" />
                <DialogTitle className="text-lg font-bold">Add contact</DialogTitle>
              </div>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Creates a contact on <span className="font-medium text-foreground">{account.name}</span>.
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">First name *</label>
                    <input value={cFirst} onChange={(e) => setCFirst(e.target.value)} autoFocus
                      placeholder="e.g. Ada"
                      {...contactGuard.mark('first')}
                      className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                    contactGuard.bad('first'))} />
                    <FieldError guard={contactGuard} field="first" />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Last name *</label>
                    <input value={cLast} onChange={(e) => setCLast(e.target.value)}
                      placeholder="e.g. Lovelace"
                      {...contactGuard.mark('last')}
                      className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                    contactGuard.bad('last'))} />
                    <FieldError guard={contactGuard} field="last" />
                  </div>
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Email *</label>
                  <div className="relative">
                    <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                    <input value={cEmail} onChange={(e) => setCEmail(e.target.value)} type="email"
                      placeholder="e.g. ada@example.com"
                      {...contactGuard.mark('email')}
                      className={cn('w-full rounded-lg border border-border bg-background pl-9 pr-3 py-2 text-sm outline-none focus:border-primary',
                                    contactGuard.bad('email'))} />
                  </div>
                  <FieldError guard={contactGuard} field="email" />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Title</label>
                    <input value={cTitle} onChange={(e) => setCTitle(e.target.value)}
                      placeholder="e.g. VP of Engineering"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Phone</label>
                    <div className="relative">
                      <Phone className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                      <input value={cPhone} onChange={(e) => setCPhone(e.target.value)}
                        placeholder="e.g. +1 555 0100"
                        className="w-full rounded-lg border border-border bg-background pl-8 pr-3 py-2 text-sm outline-none focus:border-primary" />
                    </div>
                  </div>
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">LinkedIn URL</label>
                  <div className="relative">
                    <Linkedin className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                    <input value={cLinkedIn} onChange={(e) => setCLinkedIn(e.target.value)}
                      placeholder="e.g. https://linkedin.com/in/…"
                      className="w-full rounded-lg border border-border bg-background pl-8 pr-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                </div>
                <div className="space-y-1.5 rounded-lg border border-border bg-muted/30 p-3">
                  <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <CheckCircle2 className="h-3 w-3 text-primary" />
                    Role on Account
                  </p>
                  <label className="flex items-center gap-2 text-xs cursor-pointer">
                    <input type="checkbox" checked={cIsPrimary} onChange={(e) => setCIsPrimary(e.target.checked)} className="h-3.5 w-3.5 accent-primary" />
                    Primary contact
                  </label>
                  <label className="flex items-center gap-2 text-xs cursor-pointer">
                    <input type="checkbox" checked={cIsDecisionMaker} onChange={(e) => setCIsDecisionMaker(e.target.checked)} className="h-3.5 w-3.5 accent-primary" />
                    Decision maker
                  </label>
                  <label className="flex items-center gap-2 text-xs cursor-pointer">
                    <input type="checkbox" checked={cIsInfluencer} onChange={(e) => setCIsInfluencer(e.target.checked)} className="h-3.5 w-3.5 accent-primary" />
                    Influencer
                  </label>
                </div>
              </div>
              <div className="mt-6 flex justify-end gap-3">
                <button onClick={() => setShowAddContact(false)} disabled={savingContact}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={submitAddContact} disabled={savingContact || !cFirst.trim() || !cLast.trim() || !cEmail.trim()}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 inline-flex items-center gap-1.5">
                  {savingContact ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Adding…</> : <><UserPlus2 className="h-3.5 w-3.5" /> Add contact</>}
                </button>
              </div>
        </DialogContent>
      </Dialog>
    </motion.div>
  );
};

export default Accounts;
