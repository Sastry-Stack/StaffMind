import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { nextStepFor } from '@/lib/leadNextStep';
import { opportunityNameFromLead } from '@/lib/leadPromotion';
import { AccountDedupWarning, useAccountDedup } from '@/components/shared/AccountDedupWarning';
import { BookmarkToggle } from '@/components/shared/BookmarkToggle';
import { BriefButton } from '@/components/research/BriefButton';
import { NewsCard } from '@/components/research/NewsCard';
import { useQueryClient } from '@tanstack/react-query';
import { motion, AnimatePresence } from 'framer-motion';
import { toast } from 'sonner';
import type { Lead, LeadStatus } from '../lib/types';
import { useAuth } from '@/contexts/AuthContext';
import { canAddCatalogEntry, canAddRegion, canApproveMqlAtCreate, canApproveSqlAtCreate, canWriteLeads, isManagerPlus, LEAD_OWNER_ROLES } from '@/lib/roles';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Activities as ActivitiesApi,
  Agents,
  Leads as LeadsApi,
  LeadSources as LeadSourcesApi,
  LeadSubChannels as LeadSubChannelsApi,
  type LeadSubChannelRow,
  LeadStatuses as LeadStatusesApi,
  ServiceOfferings,
  Accounts as AccountsApi,
  Contacts as ContactsApi,
  Regions as RegionsApi,
  type LeadSourceRow,
  type LeadStatusDisplayRow,
} from '@/lib/api/endpoints';
import { toLead, unwrapList } from '@/lib/api/adapters';
import { LeadsGrid } from '@/components/leads/LeadsGrid';
import { LeadEditDrawer } from '@/components/leads/LeadEditDrawer';
import { LeadCompanyFields, EMPTY_LEAD_COMPANY } from '@/components/leads/LeadCompanyFields';
import { NeedsAttentionPanel, isLeadWaiting } from '@/components/leads/NeedsAttentionPanel';
import { apiErrorField, formatApiError } from '@/lib/api/formatError';
import {
  Plus, Search, MoreHorizontal,
  Mail, Phone, Building, MapPin,
  CheckCircle2, AlertCircle, AlertTriangle, X, ShieldCheck, ShieldX, ShieldAlert,
  Pencil, UserPlus2, ArchiveX, Clock, Sparkles, Loader2, Activity,
  MessageSquarePlus, Trash2, ArrowUpRight, ArrowLeft,
  Check, ChevronRight, Upload, ListChecks, Users2,
  MessageCircle, Rocket, XCircle, Package, Zap, BarChart3,
  type LucideIcon,
} from 'lucide-react';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { PromptDialog } from '@/components/ui/PromptDialog';
import { ImportDataModal } from '@/components/shared/ImportDataModal';
import { PageHeader } from '@/components/enterprise';
import { EntityKpiStrip } from '@/components/kpi/EntityKpiStrip';
import { EntityKpis, kpiRangeKey } from '@/lib/api/endpoints';
import { formatCurrency, formatDate, formatDateTime, localInputToUtc, type Currency } from '@/lib/format';
import { CURRENCY_OPTIONS, formatCurrencyOption } from '@/lib/currencies';
import { AccountPicker, ContactPicker, RegionPicker, ServiceOfferingPicker } from '@/components/pickers';
import { ReassignOwnerModal } from '@/components/shared/ReassignOwnerModal';
import { BantCriterionCheck } from '@/components/shared/BantCriterionCheck';
import { FieldError } from '@/components/shared/FieldError';
import { DateField } from '@/components/shared/DateField';
import { MultiSelectField } from '@/components/shared/MultiSelectField';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import { OfferingQuickCreateModal } from '@/components/shared/OfferingQuickCreateModal';
import {
  Select, SelectTrigger, SelectValue, SelectContent, SelectItem,
} from '@/components/ui/select';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { ActivityTimeline } from '@/components/ActivityTimeline';
import { RecordHistoryCard } from '@/components/shared/RecordHistoryCard';
import { AttachmentPanel, type AttachmentPanelHandle } from '@/components/shared/AttachmentPanel';
import { AnalyticsAction, NeedsAttentionAction } from '@/components/shared/PageHeaderActions';
import { SupportingDocuments } from '@/components/shared/SupportingDocuments';
import { LeadPipeline, type LeadFilter } from '@/components/LeadPipeline';

// Map a lead-funnel chip to the server facets the List grid understands, so
// clicking a stage / MQL / SQL chip filters the grid. Every compact chip maps.
function leadFunnelFacets(f: LeadFilter): Record<string, string> {
  if (f === 'all') return {};
  if (f === 'mql_pending') return { mql_status: 'pending' };
  if (f === 'mql_approved') return { mql_status: 'approved' };
  if (f === 'mql_rejected') return { mql_status: 'rejected' };
  if (f === 'sql_approved') return { sql_status: 'approved' };
  if (f === 'sql_rejected') return { sql_status: 'rejected' };
  return { status: f }; // a LeadStatus value
}
import { LeadKanbanCard } from '@/components/leads/LeadKanbanCard';

// ─── Status display config — Phase 1 thin-slice ─────────────────────────────
// The label / color / icon / KPI-card visibility for each LeadStatus now lives
// in the `lead_statuses_display` table (per-org, admin-editable). The page
// fetches it on mount via GET /api/v1/lead-statuses. The hardcoded maps that
// used to live here are kept ONLY as last-resort fallbacks for the brief
// window before /lead-statuses resolves — and to keep types tight.

const FALLBACK_STATUS_LABEL: Record<LeadStatus, string> = {
  new: 'New',
  attempting_contact: 'Attempting Contact',
  engaged: 'Engaged',
  qualified: 'Qualified',
  // Industry-standard StaffMind term (matches Salesforce / HubSpot / Dynamics).
  // Aligns with the backend status enum value ('converted'), so the same
  // word appears in the UI, the API responses, and the audit log.
  converted: 'Converted',
  disqualified: 'Disqualified',
};

// Map color tokens (`info`/`warning`/`success`/`destructive`/`primary`/`muted`)
// — the same tokens the admin picks in System Settings → Lead Statuses — to
// the actual Tailwind utility classes used on the pill badge.
const STATUS_PILL_BG: Record<string, string> = {
  info:        'bg-info/10 text-info',
  warning:     'bg-warning/10 text-warning',
  success:     'bg-success/10 text-success',
  destructive: 'bg-destructive/10 text-destructive',
  primary:     'bg-primary/10 text-primary',
  muted:       'bg-muted text-muted-foreground',
};

const pillClassFor = (color: string): string =>
  STATUS_PILL_BG[color] ?? STATUS_PILL_BG.muted;

// FR-L-09 stale-lead computation. Uses first_contact_at when present
// (signals "first interaction happened"); falls back to created_at so a
// lead the salesperson never touches still surfaces as stale. Returns null
// for fresh-looking leads (< STALE_WARNING_DAYS days) so the badge hides.
const STALE_WARNING_DAYS = 7;
const STALE_ESCALATE_DAYS = 14;

type StaleInfo = { days: number; level: 'warn' | 'escalate' };

// Lifecycle helpers — used in many gating decisions on the side panel.
const TERMINAL_STATUSES: LeadStatus[] = ['converted', 'disqualified'];
const isTerminal = (lead: Lead): boolean =>
  TERMINAL_STATUSES.includes(lead.status);

const computeStale = (lead: Lead): StaleInfo | null => {
  // Stale alerts are meaningless on terminal leads — the work is done.
  if (isTerminal(lead)) return null;
  const sourceTs = lead.firstContactAt ?? lead.createdAt;
  if (!sourceTs) return null;
  // The Lead `createdAt` adapter sometimes stores a relative string
  // ("Just now") for optimistic rows — parse only ISO-shaped timestamps.
  const ms = Date.parse(sourceTs);
  if (!Number.isFinite(ms)) return null;
  const days = Math.floor((Date.now() - ms) / 86_400_000);
  if (days < STALE_WARNING_DAYS) return null;
  return { days, level: days >= STALE_ESCALATE_DAYS ? 'escalate' : 'warn' };
};

// Lead source display config — Phase 1 slice 2 moved this to the admin-
// managed `lead_sources` table. The page fetches the rows on first paint
// and derives icon/label lookups + the create-modal dropdown from them.
// These fallbacks only kick in for the very first render before the GET
// resolves, or if the endpoint is down — they keep the UI from flashing
// blank source pills.

const FALLBACK_SOURCE_OPTIONS: { value: string; label: string; icon: string }[] = [
  { value: 'inbound_marketing',       label: 'Inbound Marketing',         icon: '' },
  { value: 'outbound_marketing',      label: 'Outbound Marketing',        icon: '' },
  { value: 'sister_company_referral', label: 'Sister Company Referral',   icon: '' },
  { value: 'salesperson_contacts',    label: 'Salesperson Contacts',      icon: '' },
  { value: 'partner_referral',        label: 'Partner Referral',          icon: '' },
  { value: 'internal_referral',       label: 'Internal Referral',         icon: '' },
  { value: 'account_farming',         label: 'Account Farming',           icon: '' },
  { value: 'rfp_rfi_inbound',         label: 'RFP / RFI Inbound',         icon: '' },
];

// MQL→SQL qualification criteria. Phase 0 keeps it advisory (the real gate is
// the backend SQL approval); Phase 1 moves to `qualification_criteria` config.
const qualificationCriteria = [
  { id: 'budget',      label: 'Budget Confirmed',            required: true },
  { id: 'authority',   label: 'Decision Maker Identified',   required: true },
  { id: 'need',        label: 'Business Need Validated',     required: true },
  { id: 'timeline',    label: 'Timeline Established',        required: false },
  { id: 'competitive', label: 'Competitive Landscape Known', required: false },
];

/** The three that gate a clean SQL approval. DERIVED, never a second list --
 *  `required: true` above stays the only place that fact is written. */
const requiredQualificationCriteria = qualificationCriteria.filter((c) => c.required);

// ─── Lead card ──────────────────────────────────────────────────────────────

type StatusCfg = {
  label: string;
  pillClass: string;
};

type SourceCfg = {
  label: string;
  icon: string;
};

const LeadCard = ({
  lead, onSelect, statusCfg, sourceCfg,
}: {
  lead: Lead;
  onSelect: () => void;
  statusCfg: StatusCfg;
  sourceCfg: SourceCfg;
}) => (
  <motion.div
    initial={{ opacity: 0, y: 10 }}
    animate={{ opacity: 1, y: 0 }}
    onClick={onSelect}
    className="group cursor-pointer rounded-xl border border-border bg-card p-4 shadow-card transition-all hover:border-primary hover:shadow-glow hover:-translate-y-0.5"
  >
    <div className="flex items-start justify-between">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-full gradient-primary text-sm font-bold text-primary-foreground">
          {lead.name.split(' ').map((n) => n[0]).join('').slice(0, 2).toUpperCase()}
        </div>
        <div>
          <p className="text-sm font-semibold">{lead.name}</p>
          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <Building className="h-3 w-3" /> {lead.company}
          </div>
        </div>
      </div>
      <button className="rounded-md p-1 opacity-0 group-hover:opacity-100 hover:bg-accent">
        <MoreHorizontal className="h-4 w-4 text-muted-foreground" />
      </button>
    </div>

    <div className="mt-3 flex items-center justify-between gap-2">
      <div className="flex items-center gap-1.5 min-w-0">
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${statusCfg.pillClass}`}>
          {statusCfg.label}
        </span>
        {(() => {
          const state = (lead.bantState ?? {}) as Record<string, boolean>;
          const ticked = qualificationCriteria.filter((c) => state[c.id]).length;
          const requiredMet = qualificationCriteria.filter((c) => c.required).every((c) => state[c.id]);
          if (ticked === 0) return null;
          const tone = requiredMet
            ? 'bg-success/10 text-success'
            : 'bg-info/10 text-info';
          return (
            <span
              title={requiredMet ? 'BANT required criteria complete' : `${ticked} of ${qualificationCriteria.length} BANT criteria ticked`}
              className={`rounded-full px-1.5 py-0.5 text-xs font-medium whitespace-nowrap ${tone}`}
            >
              BANT {ticked}/{qualificationCriteria.length}
            </span>
          );
        })()}
      </div>
      <span className="text-sm font-bold whitespace-nowrap">{formatCurrency(lead.value, (lead.currency ?? 'USD') as Currency)}</span>
    </div>

    <div className="mt-3 flex items-center gap-2">
      <div className="flex-1">
        <div className="flex items-center justify-between text-xs text-muted-foreground mb-1">
          <span>Lead Score</span>
          <span className="font-medium text-foreground">
            {lead.score === null ? <span className="text-muted-foreground italic">Not scored</span> : lead.score}
          </span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-secondary">
          {lead.score !== null ? (
            <div
              className={`h-full rounded-full transition-all ${lead.score >= 80 ? 'gradient-success' : lead.score >= 60 ? 'gradient-primary' : 'gradient-accent'}`}
              style={{ width: `${lead.score}%` }}
            />
          ) : null}
        </div>
      </div>
    </div>

    <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
      <div className="flex items-center gap-1 min-w-0">
        <span className="truncate">{sourceCfg.label}</span>
        {lead.subChannel && (
          <span className="ml-1 rounded bg-secondary px-1.5 py-0.5 text-xs text-muted-foreground truncate">
            {lead.subChannel}
          </span>
        )}
      </div>
      <div className="flex items-center gap-1 shrink-0">
        <MapPin className="h-3 w-3" /> {lead.region}
      </div>
    </div>
    <div className="mt-1.5 flex items-center justify-between text-xs text-muted-foreground">
      <span className="truncate">Owner: {lead.assignedTo}</span>
    </div>
  </motion.div>
);

// ─── Page shell ─────────────────────────────────────────────────────────────

const Leads = () => {
  // include_terminal=true pulls in converted + disqualified leads (the
  // converted ones are soft-deleted on the backend so they'd otherwise
  // be invisible). Required so the pipeline + qualification funnel
  // counts reflect the real lifecycle. The active card grid still hides
  // terminal leads by default; clicking a terminal deck filters to them.
  // isEmpty override: a genuinely empty list still needs its OWN toolbar to
  // mount (the "+ New Lead" trigger lives inside LeadsInner) — the generic
  // empty-state takeover left a fresh org with zero leads and no way to
  // create the first one. LeadsInner already renders a real, honest empty
  // treatment (a zeroed funnel + an empty board) once mounted.
  const state = useRemoteData(
    ['leads', 'list'],
    () => LeadsApi.list({ page_size: 200, include_terminal: true })
      .then((r) => unwrapList(r, toLead)),
    { isEmpty: () => false },
  );

  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No leads yet"
      emptyMessage="No leads in the system. Create one or wait for inbound leads to come in via email / web form."
    >
      {(remoteLeads) => <LeadsInner remoteLeads={remoteLeads} />}
    </RemoteBoundary>
  );
};

type ServiceOfferingRow = { id: string; code: string; name: string; is_active: boolean };

const LeadsInner = ({ remoteLeads }: { remoteLeads: Lead[] }) => {
  const { user } = useAuth();
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const canCreate = canWriteLeads(user?.role);
  // Import rides the SAME gate as create (org decision 2026-08-19: whoever can
  // create leads can import them). Reusing canWriteLeads rather than a second
  // predicate means the button and the server's LEAD_WRITE_ROLES check cannot
  // drift into showing a control that 403s.
  const [showImport, setShowImport] = useState(false);
  // Role gates for the lead detail panel (Sales Rep / Marketing Lead).
  // MQL (marketing_lead + manager-plus only, per LeadService.mql_approve/
  // mql_reject) and Reassign (manager-plus only, per LeadService FR-L-07) have
  // NO owner exception in the backend — a Sales Rep never has access, on any
  // lead, regardless of who owns it.
  const isSalesRep = user?.role === 'sales_rep';
  const isMarketingLead = user?.role === 'marketing_lead';
  // LeadService.reassign is exactly this role list, no owner exception at
  // all (not even the current owner can reassign themselves — reassignment
  // is a manager decision). sales_ops/restricted_partner are NOT manager-
  // plus, so they're correctly excluded here too, not just Sales Rep and
  // Marketing Lead.
  const canSeeReassign = isManagerPlus(user?.role);
  // "Upload Documents" in What You Can Do opens the file picker directly
  // (via AttachmentPanel's imperative handle) instead of just scrolling to
  // the Documents card and leaving the user to find the Upload button.
  const attachmentPanelRef = useRef<AttachmentPanelHandle>(null);
  // React Query cache handle — used to invalidate Settings → Regions and the
  // Accounts page list when this page creates one inline, so the new record
  // shows up there too (no stale-data window across modules).
  const qc = useQueryClient();
  // PIPELINE COUNTS from the server (2026-08-21). The funnel used to count
  // `allLeads`, which is one page — capped at page_size=200 — so with 732 leads
  // every chip read "200" next to a grid that said 732. These are full-
  // population counts from the same aggregate the KPI strip uses, and they are
  // period-INDEPENDENT (a pipeline chip asks "how many are in this state", not
  // "how many this quarter"), which is why the range is fixed.
  //
  // Same react-query key the strip already uses, so this is served from cache
  // rather than firing a second request.
  const pipelineState = useRemoteData(
    ['kpis', 'leads', kpiRangeKey({ period: 'quarter' })],
    () => EntityKpis.leads({ period: 'quarter' }),
  );
  const pipelineCounts = pipelineState.status === 'ok'
    ? pipelineState.data.pipeline
    : undefined;
  // Refetch BOTH the board (['leads','list']) and the List grid (['leads',
  // 'grid',…]) after any lead mutation — invalidateQueries matches by key
  // prefix. The optimistic setAllLeads updates the board instantly; this makes
  // the server-driven grid (a separate query) reflect creates/edits too, which
  // it previously never did (new/edited leads only appeared after a reload).
  const invalidateLeads = () => qc.invalidateQueries({ queryKey: ['leads'] });
  const [deleting, setDeleting] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  // Declared here (not further down) because `statusFilter` below reads it
  // in the component body — a later `const` would be a TDZ crash on mount.
  const [searchParams, setSearchParams] = useSearchParams();
  // Lead filter is now a union of 'all' | LeadStatus | gate filters
  // ('mql_approved' / 'sql_approved'), so the new <LeadPipeline> can
  // drive both lifecycle and gate-based filtering from a single state.
  //
  // Lives in the URL (mirroring Opportunities' `?filter=`) so a KPI tile can
  // drill straight to the deck it counts — "Qualified 14" now lands on the
  // qualified leads, not the unfiltered list, which was a click that appeared
  // to do nothing. Also makes the filtered view linkable and back-button-able.
  // ─── KPI-drill facets. A period- or lens-scoped tile must land on exactly
  //    the leads it counted, so it drills with the SERVER facet it was computed
  //    from (created-date window, status, terminal inclusion) rather than a
  //    funnel token. "New this quarter" counts by creation date across every
  //    status; `?filter=new` filtered status='new' and silently dropped leads
  //    that had since progressed.
  const drillFacets: Record<string, string> = Object.fromEntries(
    (['status', 'date_from', 'date_to', 'include_terminal', 'mql_status', 'sql_status'] as const)
      .map((k) => [k, searchParams.get(k)])
      .filter((e): e is [string, string] => !!e[1]),
  );
  const hasDrill = Object.keys(drillFacets).length > 0;
  const clearDrill = () => {
    setSearchParams((prev) => {
      const p = new URLSearchParams(prev);
      ['status', 'date_from', 'date_to', 'include_terminal', 'mql_status', 'sql_status']
        .forEach((k) => p.delete(k));
      return p;
    }, { replace: true });
  };

  const statusFilter: LeadFilter = (searchParams.get('filter') as LeadFilter) || 'all';
  const setStatusFilter = useCallback((next: LeadFilter) => {
    setSearchParams((prev) => {
      const p = new URLSearchParams(prev);
      if (!next || next === 'all') p.delete('filter');
      else p.set('filter', next);
      return p;
    }, { replace: true });
  }, [setSearchParams]);
  // Lead analytics panel — owned here because its trigger is in the KPI
  // strip while the panel renders inside LeadsGrid.
  const [showLeadAnalytics, setShowLeadAnalytics] = useState(false);
  // Lives in the URL (`?lead_id=`), not local state — a lead selection is a
  // navigable view, same as the filter/drill facets above. Previously this
  // was a bare useState, and the ONE effect that ever touched the URL for it
  // (the deep-link consumer below) deliberately STRIPPED the param right
  // after reading it ("so a manual page refresh doesn't keep re-selecting
  // it") — which meant a normal row click never wrote the URL at all: reload
  // always lost the selection back to the list, and Back skipped over the
  // whole Leads page because opening a lead never pushed a history entry.
  // Deriving straight from searchParams fixes both — every call site below
  // keeps calling setSelectedLead(id) / setSelectedLead(null) unchanged.
  const selectedLead = searchParams.get('lead_id');
  const setSelectedLead = useCallback((id: string | null) => {
    setSearchParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('lead_id', id); else p.delete('lead_id');
      return p;
    });
  }, [setSearchParams]);
  // "Needs you now" panel → governed action. The panel selects a lead then
  // parks the intent here; an effect fires the EXISTING convert / log-activity
  // opener once `selected` resolves to that lead (setSelectedLead is async, so
  // the opener can't read the fresh `selected` in the same tick).
  const [pendingAttnAction, setPendingAttnAction] = useState<{ id: string; kind: 'promote' | 'contact' } | null>(null);
  // "Needs you now" is opt-in: hidden until the user opens it from the header,
  // and dismissible. Default closed so the page opens on the data, not a queue.
  const [showNeedsAttention, setShowNeedsAttention] = useState(false);
  const [qualChecks, setQualChecks] = useState<Record<string, boolean>>({});
  const [showCreateModal, setShowCreateModal] = useState(false);
  // View toggle — 'board' (default kanban by lifecycle status) or
  // 'list' (vertical card stack). Defaults to Board to match the
  // Pipeline page and to lead with the more actionable workflow view.
  const [view, setView] = useState<'board' | 'list'>('list');
  const [dragOverStatus, setDragOverStatus] = useState<LeadStatus | null>(null);
  const [allLeads, setAllLeads] = useState<Lead[]>(remoteLeads);
  const [showConvertModal, setShowConvertModal] = useState(false);
  const [convertServiceOfferingId, setConvertServiceOfferingId] = useState<string>('');
  // Additional (non-primary) offerings for a multi-service promotion — the
  // primary above still owns the revenue; these are captured as informational.
  const [convertAdditionalIds, setConvertAdditionalIds] = useState<string[]>([]);
  // Slice B.1 — when the lead has no account, the user can stub-create one
  // inline via auto_account_name. Defaults to '' (= prompt the user).
  const [convertAutoAccountName, setConvertAutoAccountName] = useState<string>('');
  // Promote flow: chosen EXISTING account (picker) when the lead has none.
  // Attached to the lead just before convert. Empty = nothing picked yet.
  const [convertAccountId, setConvertAccountId] = useState<string>('');
  // Notes typed in the convert dialog, for a lead that arrived WITHOUT any --
  // imports, webhooks and email capture legitimately have none, since there was
  // nobody to prompt. Written onto the lead by `convert_lead`, not just used to
  // pass a check.
  const [convertNotes, setConvertNotes] = useState('');
  // Which surface opened the shared AccountQuickCreateModal, so onCreated
  // routes the new account to the right place (New Lead form vs Promote).
  const [accountCreateFor, setAccountCreateFor] = useState<'lead' | 'convert' | 'inline-edit'>('lead');
  // Inline-edit panel's "+ New contact" — a SHARED ContactQuickCreateModal
  // instance separate from the create-lead flow's bespoke one (rule 12).
  const [inlineNewContact, setInlineNewContact] = useState(false);
  const [inlineContactReloadKey, setInlineContactReloadKey] = useState(0);

  // Slice B.2 — MQL approve modal (manual score + rationale entry) +
  // AGT-03 agent scoring panel. The agent panel shows the LLM's score,
  // recommended_action, and rationale; clicking "Use this score" opens
  // the approve modal pre-filled with the agent's values.
  const [showMqlApproveModal, setShowMqlApproveModal] = useState(false);
  const [mqlScoreInput, setMqlScoreInput] = useState<string>('');
  const [mqlRationaleInput, setMqlRationaleInput] = useState<string>('');
  const [savingMql, setSavingMql] = useState(false);
  const [scoringWithAi, setScoringWithAi] = useState(false);
  // Collapse the AGT-03 result by default — the rationale paragraph can
  // run several hundred chars. Score + recommended-action chips stay
  // visible up top; rationale clamps to ~3 lines until expanded.
  const [agentScoreExpanded, setAgentScoreExpanded] = useState(false);
  type AgentScoreResult = {
    mqlScore: number | null;
    recommendedAction: string;
    rationale: string;
    hitlRequired: boolean;
  };
  const [agentScore, setAgentScore] = useState<AgentScoreResult | null>(null);
  // The assessment opens as a modal the moment it's ready — a fresh AI
  // result is a decision point, not something to notice by scrolling.
  // Closing it (either button, or the X) leaves `agentScore` set, so the
  // same read-out stays visible inline below, per the existing card.
  const [aiModalOpen, setAiModalOpen] = useState(false);

  // Edit form is the shared LeadEditDrawer (rule 12 — one canonical edit
  // implementation, also used by LeadsGrid's row-action "Edit details").
  const [showEditModal, setShowEditModal] = useState(false);
  const [showReassignModal, setShowReassignModal] = useState(false);
  const [showCloseModal, setShowCloseModal] = useState(false);
  const [closeReason, setCloseReason] = useState('');

  // V&R Option C companion — log an activity from the side panel. Triggers
  // the same backend auto-bump as any other activity entry (new →
  // attempting_contact after 1, → engaged after 3). Slice C will replace
  // this with a full activity timeline; the modal is the minimal viable
  // surface to test the auto-bump path from the UI today.
  // Inline edit of Lead Details fields (click a field to edit in place — no
  // modal hunt). One field open at a time.
  const [inlineEdit, setInlineEdit] = useState<null | 'account' | 'contact' | 'source' | 'value' | 'region'>(null);
  const [inlineSaving, setInlineSaving] = useState(false);
  const [valueDraft, setValueDraft] = useState('');
  const [valueCurrencyDraft, setValueCurrencyDraft] = useState('USD');
  const [scoreDraft, setScoreDraft] = useState('');
  const [showLogActivityModal, setShowLogActivityModal] = useState(false);
  const [showSqlApproveModal, setShowSqlApproveModal] = useState(false);
  const [sqlApproveRationale, setSqlApproveRationale] = useState('');
  const [sqlApproving, setSqlApproving] = useState(false);
  const [showMqlRejectModal, setShowMqlRejectModal] = useState(false);
  const [mqlRejectReason, setMqlRejectReason] = useState('');
  const [mqlRejecting, setMqlRejecting] = useState(false);
  const [showSqlRejectModal, setShowSqlRejectModal] = useState(false);
  const [sqlRejectReason, setSqlRejectReason] = useState('');
  const [sqlRejecting, setSqlRejecting] = useState(false);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deletingLead, setDeletingLead] = useState(false);
  // Inline create-account modal launched from the New Lead modal's
  // AccountPicker, so reps can register a brand-new account without
  // leaving the create-lead flow.
  // Inline "+ New account" reuses the SHARED AccountQuickCreateModal
  // (CLAUDE.md rule 12 — no parallel create forms).
  const [showNewAccountModal, setShowNewAccountModal] = useState(false);
  const [accountPickerReloadKey, setAccountPickerReloadKey] = useState(0);
  // Inline create-contact modal — mirrors the account flow so a rep can add
  // a primary contact without leaving the create/edit lead form. Contacts
  // belong to an account, so the account must be picked first.
  const [showNewContactModal, setShowNewContactModal] = useState(false);
  const [contactDraftFirst, setContactDraftFirst] = useState('');
  const [contactDraftLast, setContactDraftLast] = useState('');
  const [contactDraftEmail, setContactDraftEmail] = useState('');
  const [contactDraftTitle, setContactDraftTitle] = useState('');
  const [savingContact, setSavingContact] = useState(false);
  const [contactPickerReloadKey, setContactPickerReloadKey] = useState(0);
  // Inline source-channel create — launched from the source dropdown's
  // "+ Add new source…" sentinel. Saves to lead_sources (settings) and
  // auto-selects the new code on the lead being created.
  const [showNewSourceModal, setShowNewSourceModal] = useState(false);
  const [sourceDraftCode, setSourceDraftCode] = useState('');
  const [sourceDraftLabel, setSourceDraftLabel] = useState('');
  const [savingSource, setSavingSource] = useState(false);
  // Snap-back value the dropdown reverts to when the user opens the
  // sentinel and then cancels — keeps the original selection intact.
  const [sourcePreSentinel, setSourcePreSentinel] = useState<string>('');

  // ─── Inline sub-channel create (from the Create + Edit lead modals) ─────
  // Mirrors the source-channel pattern. The Sub-Channel field's datalist
  // includes a "+ Add new sub-channel…" sentinel as its last option (admin
  // only); picking it opens this modal. Submit POSTs to /lead-sub-channels
  // with the current parent channel + auto-selects the new label on the
  // lead being created/edited.
  const SUBCHANNEL_ADD_SENTINEL = '+ Add new sub-channel…';
  const [showNewSubChannelModal, setShowNewSubChannelModal] = useState(false);
  /** Whether the modal has an open Create-Lead form to patch on save. */
  const [subChannelModalContext, setSubChannelModalContext] = useState<'new' | null>(null);
  /** Parent source channel the new sub-channel will live under. Captured
   *  when the modal opens so the user can't accidentally re-parent it by
   *  switching the source dropdown while the modal is open. */
  const [subChannelDraftParent, setSubChannelDraftParent] = useState<string>('');
  const [subChannelDraftLabel, setSubChannelDraftLabel] = useState<string>('');
  const [savingSubChannel, setSavingSubChannel] = useState(false);
  // Inline region create — opened from the RegionPicker's "+ Add new region"
  // footer. Renders the SHARED RegionQuickCreateModal (rule 12); this page
  // used to carry its own copy of that form with different validation.
  // Regions are per-org since Phase 11, so a new one is visible to THIS org.
  const [showNewRegionModal, setShowNewRegionModal] = useState(false);
  const [regionPickerReloadKey, setRegionPickerReloadKey] = useState(0);
  const [activityType, setActivityType] = useState<'call' | 'email' | 'meeting' | 'note' | 'task' | 'other'>('call');
  const [activitySubject, setActivitySubject] = useState('');
  const [activityBody, setActivityBody] = useState('');
  // When-preset: 'now' logs immediately; the others schedule a future
  // occurred_at and switch the submit button to "Schedule Activity".
  type WhenPreset = 'now' | '1h' | '4h' | 'tomorrow' | 'next_week' | 'custom';
  const [activityWhen, setActivityWhen] = useState<WhenPreset>('now');
  const [activityCustomAt, setActivityCustomAt] = useState<string>('');
  const [loggingActivity, setLoggingActivity] = useState(false);
  // Bumps on every successful Log Activity → triggers the inline timeline
  // re-fetch (the ActivityTimeline component is keyed by refreshKey).
  const [timelineRefreshKey, setTimelineRefreshKey] = useState(0);
  const [serviceOfferings, setServiceOfferings] = useState<ServiceOfferingRow[]>([]);
  const [serviceOfferingsLoaded, setServiceOfferingsLoaded] = useState(false);
  // Inline "+ Add service offering" from the Promote modal — the SHARED
  // quick-create (rule 12), the same one the Opportunity wizard and the deal
  // edit drawer open. A rep whose offering isn't in the catalogue could
  // otherwise only stop and go find an admin.
  const [showNewOfferingModal, setShowNewOfferingModal] = useState(false);
  const [offeringPickerReloadKey, setOfferingPickerReloadKey] = useState(0);

  // Phase 1 Slice A — region picker self-loads from /api/v1/regions. We
  // still keep the selected label here so the optimistic-create row shows
  // a sensible region name during the brief window before the server
  // response replaces the optimistic row.
  const [selectedRegionLabel, setSelectedRegionLabel] = useState<string>('—');

  // Phase 1 thin-slice — load lead status display config from the admin-
  // managed table (lead_statuses_display). Drives stat cards, status pills,
  // and pill colors. Fetched once on first paint; the page never edits it
  // — admins use System Settings → Lead Statuses.
  const [statusDisplay, setStatusDisplay] = useState<LeadStatusDisplayRow[]>([]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const rows = await LeadStatusesApi.list();
        if (!cancelled) setStatusDisplay(rows);
      } catch {
        // Non-fatal — the page falls back to FALLBACK_STATUS_LABEL + a muted
        // pill if the config can't be loaded.
      }
    })();
    return () => { cancelled = true; };
  }, []);

  // Derive a lookup by code so render paths stay O(1) per lead.
  const statusByCode = useMemo<Record<string, LeadStatusDisplayRow>>(() => {
    const out: Record<string, LeadStatusDisplayRow> = {};
    for (const row of statusDisplay) out[row.code] = row;
    return out;
  }, [statusDisplay]);

  const statusCfgFor = (status: LeadStatus): StatusCfg => {
    const cfg = statusByCode[status];
    return {
      label: cfg?.label ?? FALLBACK_STATUS_LABEL[status],
      pillClass: cfg ? pillClassFor(cfg.color) : pillClassFor('muted'),
    };
  };

  // Phase 1 slice 2 — load lead source display config (admin-managed via
  // System Settings → Lead Sources). Drives the Create Lead dropdown +
  // the source label/icon on every card. Inactive sources stay readable
  // (so existing leads still render) but drop out of the dropdown.
  const [leadSources, setLeadSources] = useState<LeadSourceRow[]>([]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const rows = await LeadSourcesApi.list();
        if (!cancelled) setLeadSources(rows);
      } catch {
        /* non-fatal: source config is optional; existing leads still render */
      }
    })();
    return () => { cancelled = true; };
  }, []);

  // FR-L-06 — sub-channel catalog (LinkedIn / Google Ads / Webinar / …)
  // grouped per parent source channel. Powers the datalist combobox on
  // both the Create-Lead and Edit-Lead forms. Free-text is still allowed;
  // the catalog only seeds autocomplete suggestions to reduce typo drift.
  const [leadSubChannels, setLeadSubChannels] = useState<LeadSubChannelRow[]>([]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const rows = await LeadSubChannelsApi.list();
        if (!cancelled) setLeadSubChannels(rows);
      } catch {
        /* non-fatal: sub-channel catalog only seeds autocomplete suggestions */
      }
    })();
    return () => { cancelled = true; };
  }, []);

  /** Suggestions for the sub-channel combobox under the given parent
   *  channel. Inactive rows are filtered out so they don't appear as
   *  suggestions, but the value typed before they were deactivated stays
   *  readable on existing leads (the catalog is purely cosmetic on the
   *  form). */
  const subChannelSuggestions = (channel: string): LeadSubChannelRow[] =>
    leadSubChannels
      .filter((s) => s.is_active && s.source_channel === channel)
      .sort(
        (a, b) => a.sort_order - b.sort_order || a.label.localeCompare(b.label),
      );

  const sourceByCode = useMemo<Record<string, LeadSourceRow>>(() => {
    const out: Record<string, LeadSourceRow> = {};
    for (const row of leadSources) out[row.code] = row;
    return out;
  }, [leadSources]);

  // Fallback lookup if the API hasn't resolved yet — keeps the first paint
  // from flashing blank source pills.
  const fallbackSourceByCode = useMemo<Record<string, { label: string; icon: string }>>(() => {
    const out: Record<string, { label: string; icon: string }> = {};
    for (const o of FALLBACK_SOURCE_OPTIONS) out[o.value] = { label: o.label, icon: o.icon };
    return out;
  }, []);

  const sourceCfgFor = (code: string): SourceCfg => {
    const live = sourceByCode[code];
    if (live) return { label: live.label, icon: live.icon ?? '' };
    const fb = fallbackSourceByCode[code];
    return { label: fb?.label ?? code, icon: fb?.icon ?? '' };
  };

  // Create-Lead dropdown: active rows, sorted by sort_order. Falls back to
  // the legacy 8-entry list if the API hasn't resolved on first paint.
  const sourceDropdownOptions = useMemo(() => {
    if (leadSources.length === 0) return FALLBACK_SOURCE_OPTIONS;
    return leadSources
      .filter((r) => r.is_active)
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((r) => ({ value: r.code, label: r.label, icon: r.icon ?? '' }));
  }, [leadSources]);

  // Stat cards driven by the admin config — every status with show_as_kpi_card
  // and is_active becomes a card, in sort_order. When zero rows are flagged
  // (the default in fresh installs), the block hides entirely and the upper
  // Lead Qualification Funnel strip carries the top-line view by itself.
  const statCards = useMemo(() => {
    return statusDisplay
      .filter((r) => r.show_as_kpi_card && r.is_active)
      .sort((a, b) => a.sort_order - b.sort_order)
      .map((r) => ({ code: r.code as LeadStatus, label: r.label }));
  }, [statusDisplay]);

  useEffect(() => {
    setAllLeads(remoteLeads);
  }, [remoteLeads]);

  // Search hits the SERVER, then merges what it finds into the loaded page.
  //
  // The list fetch asks for page_size: 200, which is the server's hard maximum
  // (leads.py `le=200`). Past 200 leads the rest of the org simply was not in
  // the browser, and because the box below filters `allLeads` in memory, those
  // leads could not be searched, selected or opened AT ALL — the record existed,
  // returned 200 from its own endpoint, and was unreachable. So the box now
  // queries the server (which matches subject / company / account / source) and
  // merges anything new into the page; the in-memory filter then narrows the
  // combined set exactly as before.
  //
  // This does NOT make the grid server-paginated (rule 10's full fix) — the
  // board, funnel and counts still render one page. It makes every lead
  // REACHABLE, which is the part that was broken.
  useEffect(() => {
    const term = searchTerm.trim();
    if (term.length < 2) return;   // 1 char matches half the org; not worth a round-trip
    let cancelled = false;
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const resp = await LeadsApi.list({
            q: term, page_size: 200, include_terminal: true,
          });
          if (cancelled) return;
          const found = unwrapList(resp, toLead);
          setAllLeads((prev) => {
            const known = new Set(prev.map((l) => l.id));
            const fresh = found.filter((l) => !known.has(l.id));
            return fresh.length ? [...prev, ...fresh] : prev;
          });
        } catch {
          // A failed search must not break typing or blank the board — the
          // in-memory filter still works over whatever is already loaded.
        }
      })();
    }, 300);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [searchTerm]);

  // Validates whatever `?lead_id=` is currently in the URL — covers both a
  // deep link arriving from /deals/:id's "From lead" back-link AND a normal
  // reload/back-navigation landing back on a previously-selected lead (the
  // param is no longer stripped after use — see `selectedLead` above). Once
  // the list has loaded: an id absent from the loaded page is NOT necessarily
  // deleted — beyond the 200-row page a perfectly live lead is simply absent
  // from `allLeads`, and asserting "deleted" there would be a false statement
  // about the user's data. So a miss asks the server directly (it answers for
  // the one record regardless of pagination) and merges it in on success;
  // only a real 404 (or a scope refusal, which is also a 404 by Iron Rule 4)
  // clears the param and shows the honest toast. When the URL also carries
  // the `#activity-history` hash (the /activities calendar appends one),
  // scrollIntoView the timeline section once the panel has had time to
  // render — the browser's built-in hash-scroll fires too early because the
  // section isn't in the DOM yet. `lastCheckedLeadIdRef` stops this from
  // re-fetching or re-scrolling on every background refetch of `allLeads` —
  // it only acts the first time a given id shows up in the URL.
  const lastCheckedLeadIdRef = useRef<string | null>(null);
  useEffect(() => {
    const requested = searchParams.get('lead_id');
    if (!requested) { lastCheckedLeadIdRef.current = null; return; }
    if (allLeads.length === 0) return;
    if (lastCheckedLeadIdRef.current === requested) return;
    const exists = allLeads.some((l) => l.id === requested);
    lastCheckedLeadIdRef.current = requested;
    if (!exists) {
      void (async () => {
        try {
          const fetched = toLead(await LeadsApi.get(requested) as Parameters<typeof toLead>[0]);
          setAllLeads((prev) =>
            prev.some((l) => l.id === fetched.id) ? prev : [...prev, fetched]);
        } catch {
          toast.error('That lead could not be found, or you do not have access to it.');
          const next = new URLSearchParams(searchParams);
          next.delete('lead_id');
          setSearchParams(next, { replace: true });
        }
      })();
      return;
    }
    if (window.location.hash === '#activity-history') {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const el = document.getElementById('activity-history');
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        if (window.location.hash) {
          history.replaceState(null, '', window.location.pathname + window.location.search);
        }
      }));
    }
  }, [allLeads, searchParams, setSearchParams]);

  // ONE loader for the promote modal's offering list. The picker reloads
  // itself from `offeringPickerReloadKey`, but the "Additional offerings"
  // multi-select reads THIS state — so without a shared refresh a newly-added
  // offering would appear as the primary and be missing from the additional
  // list, in the same dialog, at the same moment.
  const loadServiceOfferings = useCallback(async (selectId?: string) => {
    try {
      const rows = await ServiceOfferings.list();
      const list = (Array.isArray(rows) ? rows : []) as ServiceOfferingRow[];
      setServiceOfferings(list);
      // Functional update: keep whatever the user already chose, default to
      // the first offering only when nothing is selected yet.
      setConvertServiceOfferingId((cur) => selectId ?? (cur || list[0]?.id || ''));
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to load service offerings'));
    } finally {
      setServiceOfferingsLoaded(true);
    }
  }, []);

  // Lazy-load service offerings the first time the convert modal opens.
  useEffect(() => {
    if (!showConvertModal || serviceOfferingsLoaded) return;
    void loadServiceOfferings();
  }, [showConvertModal, serviceOfferingsLoaded, loadServiceOfferings]);

  // Clear the additional-offering selection whenever the promote modal closes.
  useEffect(() => { if (!showConvertModal) setConvertAdditionalIds([]); }, [showConvertModal]);
  useEffect(() => { if (!showConvertModal) setConvertExpectedClose(''); }, [showConvertModal]);

  // If the admin deactivates the currently-selected source from System
  // Settings, snap the create-modal selection to the first available
  // active source so the form can't submit an invalid code.
  useEffect(() => {
    if (sourceDropdownOptions.length === 0) return;
    const stillActive = sourceDropdownOptions.some((o) => o.value === newLead.sourceChannel);
    if (!stillActive) {
      setNewLead((p) => ({ ...p, sourceChannel: sourceDropdownOptions[0].value }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceDropdownOptions]);

  // Default the create-modal region to the user's own region from /auth/me.
  // The RegionPicker handles the actual region list fetch.
  useEffect(() => {
    if (user?.region_id) {
      setNewLead((p) => ({ ...p, regionId: p.regionId || user.region_id! }));
    }
  }, [user?.region_id]);

  // LeadCreate (src/schemas/lead.py) needs subject + source_channel + region_id.
  // Slice B — sub-channel field surfaces FR-L-06 (the 2-level taxonomy from
  // the V&R: e.g. inbound_marketing / LinkedIn).
  // Est. Value slice (migration 0013) — estimated_value + currency surface
  // here so the rep can capture a deal-size estimate at lead creation;
  // carries through to opp.tcv_amount on convert.
  const [newLead, setNewLead] = useState({
    subject: '',
    // Capture-audit 2026-07-10: seed the region from the signed-in user's
    // /auth/me region_id so the rep isn't re-picking their own region on
    // every create. The effect above covers the late-user-load case; the
    // picker stays fully editable.
    regionId: user?.region_id ?? '',
    sourceChannel: 'inbound_marketing',
    subChannel: '',
    accountId: '',
    primaryContactId: '',
    estimatedValue: '',
    currency: 'USD',
    // Qualification ticked on THIS form (2026-08-13 spec). Which of the two the
    // screen shows is decided by role; both default OFF so a lead is never
    // qualified by omission.
    mqlApproved: false,
    mqlScore: '',
    sqlApproved: false,
    // Company dimension — a lead is EITHER against a net-new company (typed
    // person + company, seeded on convert) OR an existing account already in
    // the StaffMind (account-farming / expansion). Both are first-class scenarios;
    // the modal makes it an explicit, mutually-exclusive choice rather than
    // showing a free-text company AND an account picker at once.
    //   'new'      → firstName..companyName below; account_id/primary left blank
    //   'existing' → accountId/primaryContactId below; person/company left blank
    mode: 'new' as 'new' | 'existing',
    // Inline capture (0043) — the person + company, before any Account/Contact.
    firstName: '',
    lastName: '',
    email: '',
    phone: '',
    jobTitle: '',
    companyName: '',
    company: EMPTY_LEAD_COMPANY,
    description: '',
  });

  // Duplicate defense at CREATE time (not just on the detail after the fact):
  // for a net-new-company lead, fuzzy-check the typed company against existing
  // accounts as the user types. Advisory — the user can still create.
  const newLeadDupes = useAccountDedup(
    newLead.companyName,
    showCreateModal && newLead.mode === 'new',
  );

  // `allLeads` includes terminal (converted / disqualified) rows so the
  // pipeline counts are accurate. The active card grid hides them by
  // default; clicking a terminal lifecycle box surfaces them.
  //
  // Filter semantics (LeadPipeline honest-two-dimension redesign):
  //   'all'           → every active lead (hides terminal statuses)
  //   <LeadStatus>    → strict lifecycle filter (e.g. status='engaged')
  //   'mql_approved'  → cross-cutting: ANY lead with mql_status='approved'
  //                     regardless of lifecycle state
  //   'sql_approved'  → cross-cutting: ANY lead with sql_status='approved'
  //                     regardless of lifecycle state (incl. converted)
  //
  // The lifecycle clicks are strict because each LeadStatus is a discrete
  // place a lead can be. The gate clicks are cumulative because gates
  // are checkpoints — once passed, they stay passed regardless of where
  // the lead moves next in the lifecycle.
  const filtered = useMemo(
    () => allLeads.filter((l) => {
      const term = searchTerm.toLowerCase();
      const matchesSearch =
        l.name.toLowerCase().includes(term) ||
        l.company.toLowerCase().includes(term) ||
        l.source.toLowerCase().includes(term);
      if (!matchesSearch) return false;
      if (statusFilter === 'all') {
        return !TERMINAL_STATUSES.includes(l.status);
      }
      if (statusFilter === 'mql_approved') return l.mqlStatus === 'approved';
      if (statusFilter === 'mql_rejected') return l.mqlStatus === 'rejected';
      if (statusFilter === 'sql_approved') return l.sqlStatus === 'approved';
      if (statusFilter === 'sql_rejected') return l.sqlStatus === 'rejected';
      return l.status === statusFilter;
    }),
    [allLeads, searchTerm, statusFilter],
  );

  const selected = allLeads.find((l) => l.id === selectedLead);
  // SQL approval, BANT, Close-lead, Edit, and the MQL-score quick-edit are
  // all OWNER-locked in the backend (LeadService.sql_approve / set_bant /
  // close_without_conversion / update / set_mql_score: the lead's own owner
  // may act; anyone else needs manager-plus). Correct check is
  // isManagerPlus(role) || isOwnLead — NOT "!isSalesRep": sales_ops and
  // restricted_partner are non-owner, non-manager-plus roles too, and were
  // incorrectly getting an unconditional pass here before this fix.
  const isOwnLead = !!selected && !!user && selected.ownerUserId === user.id;
  const isActorManagerPlus = isManagerPlus(user?.role);
  // MQL has no owner exception at all (backend role list is exactly
  // marketing_lead + manager-plus) — a Sales Rep never sees it, on any lead.
  const canSeeMql = isMarketingLead || isActorManagerPlus;
  // SQL approval / BANT are Marketing Lead's to never touch, full stop —
  // this was an explicit product decision (not a backend minimum): baked
  // into canActSql/canActBant below (not just a separate "section visible"
  // flag) so every call site — the Lifecycle stepper's Qualified step, Your
  // Next Action's CTA, and the What You Can Do rows — gets the exclusion
  // for free.
  const canSeeSqlSection = !isMarketingLead;
  const canSeeBant = !isMarketingLead;
  const canActSql = canSeeSqlSection && (isActorManagerPlus || isOwnLead);
  const canActBant = canSeeBant && (isActorManagerPlus || isOwnLead);
  const canCloseLead = isActorManagerPlus || isOwnLead;
  // Advancing the in-flight lifecycle (New→Contacted→Engaged — "Contact this
  // lead" / "Mark as contacted" / "Mark as engaged") calls
  // LeadService.change_status — amended 2026-08-06 to be the ONE lead
  // mutation that is NOT owner-locked: any lead-write role may move a lead
  // forward regardless of who owns it, so a lead created by someone else
  // isn't stuck until it's formally reassigned. `canCreate` already mirrors
  // the backend's LEAD_WRITE_ROLES check.
  const canAdvanceLifecycle = canCreate;
  // LeadService.update (the Edit modal + every inline "click a field to
  // edit" trigger in Lead Details) is owner-locked the same way — and so is
  // save_captured_contact ("Save to Contacts"), whose docstring literally
  // says "mirrors update".
  const canEditLead = isActorManagerPlus || isOwnLead;
  // The header's manual MQL-score quick-edit AND the "Score with AI"
  // Accept/manual-score actions all persist via LeadService.set_mql_score.
  // That backend method is NOT the SQL/BANT/Close/Edit owner-locked shape —
  // it explicitly carves out marketing_lead regardless of ownership ("the
  // MQL score is MARKETING's artifact, not the seller's"), same as
  // mql_approve/mql_reject. canSeeMql already IS that non-owner allow-list;
  // this just adds the owner exception on top. A prior version of this flag
  // wrongly assumed the SQL/BANT shape and silently blocked every
  // marketing_lead who wasn't also the lead's owner.
  const canEditMqlScore = canSeeMql || isOwnLead;
  // Count of leads waiting on a next step — drives the header trigger badge,
  // using the SAME predicate the panel lists by (one brain).
  const needsAttentionCount = allLeads.filter(isLeadWaiting).length;
  // Seed the BANT checklist from the lead's persisted state when the user
  // selects a different lead. BANT is advisory (the SQL approval is the
  // formal gate); ticks persist via PATCH /leads/{id}/bant.
  useEffect(() => {
    setQualChecks((selected?.bantState ?? {}) as Record<string, boolean>);
  }, [selectedLead, selected?.bantState]);
  const requiredBantMet = qualificationCriteria
    .filter((c) => c.required)
    .every((c) => qualChecks[c.id]);
  const bantTotal = qualificationCriteria.length;
  const bantTicked = qualificationCriteria.filter((c) => qualChecks[c.id]).length;
  const bantMissing = qualificationCriteria.filter((c) => c.required && !qualChecks[c.id]).map((c) => c.label);

  // Lead-subject duplicate detection on the New Lead form: as the user types a
  // subject, look up existing leads with a matching subject (server keyword
  // search) and warn before creating a near-duplicate. The ack resets on any
  // subject change; handleCreateLead gates on it. (Replaces the old detail-page
  // account dedup hint, which had a dead "Review & Merge" affordance.)
  const [subjectDupes, setSubjectDupes] = useState<Array<{ id: string; subject: string; status: string }>>([]);
  const [dupAck, setDupAck] = useState(false);
  // Field-anchored refusals for the create-lead dialog (shared mechanics).
  const createGuard = useFieldGuard<'subject' | 'dupAck' | 'region' | 'company' | 'account' | 'description'>();
  const activityGuard = useFieldGuard<'subject' | 'customAt'>();
  const mqlGuard = useFieldGuard<'score'>();
  const inlineGuard = useFieldGuard<'score'>();
  // The header-rail value editor: a blocked lifecycle advance opens it AND
  // marks it, so "add an estimated value first" points somewhere.
  const valueGuard = useFieldGuard<'value'>();
  const sourceGuard = useFieldGuard<'code' | 'label'>();
  const subGuard = useFieldGuard<'label'>();
  const contactGuard = useFieldGuard<'first' | 'last' | 'email'>();
  const closeGuard = useFieldGuard<'reason'>();
  //: The SQL override reason. This guard is NEW (2026-08-25): the button used
  //: to grey itself out instead, which on this dialog was the worst version of
  //: the pattern — the reason is only required when BANT items are unconfirmed,
  //: so the button silently changed its own rules and never said why.
  const sqlGuard = useFieldGuard<'rationale'>();
  const convertGuard = useFieldGuard<'offering' | 'account' | 'notes'>();
  // Expected close date, OPTIONAL at promotion (UAT 2026-08-26). At this moment
  // the rep may genuinely not know when the deal lands, and forcing a guess
  // would manufacture a date that sits in a real forecast period — worse than
  // a null. The date becomes mandatory at the first forward stage move, which
  // is enforced server-side in stage_transitions.validate_stage_transition, so
  // leaving it blank here defers the question rather than dodging it.
  const [convertExpectedClose, setConvertExpectedClose] = useState('');
  useEffect(() => {
    if (!showCreateModal) { setSubjectDupes([]); setDupAck(false); return; }
    const q = newLead.subject.trim();
    setDupAck(false);
    if (q.length < 3) { setSubjectDupes([]); return; }
    let cancelled = false;
    const t = setTimeout(async () => {
      try {
        const resp = (await LeadsApi.list({ q, page_size: 8, include_terminal: true })) as { items?: Array<{ id: string; subject?: string; status?: string }> };
        if (!cancelled) setSubjectDupes((resp.items ?? []).map((l) => ({ id: l.id, subject: l.subject ?? '—', status: l.status ?? '' })));
      } catch { if (!cancelled) setSubjectDupes([]); }
    }, 350);
    return () => { cancelled = true; clearTimeout(t); };
  }, [showCreateModal, newLead.subject]);

  // Helper to patch a single lead in local state from a fresh backend payload.
  const upsertLead = (raw: unknown) => {
    const real = toLead(raw as Record<string, unknown>);
    setAllLeads((prev) => prev.map((l) => (l.id === real.id ? real : l)));
    invalidateLeads();  // keep the server-driven List grid in sync too
  };

  // ─── Create ─────────────────────────────────────────────────────────────
  const handleCreateLead = async () => {
    if (!newLead.subject || newLead.subject.trim().length < 3) {
      createGuard.block('subject', 'Subject must be at least 3 characters.');
      return;
    }
    if (subjectDupes.length > 0 && !dupAck) {
      createGuard.block('dupAck', 'Possible duplicate leads found — tick "create anyway", or open the existing lead.');
      return;
    }
    // Mode-specific gate: a new-company lead must name its company; an
    // existing-account lead must pick the account. Neither path can be
    // half-filled — that was the "half-cooked" bug.
    if (newLead.mode === 'new' && !newLead.companyName.trim()) {
      createGuard.block('company', 'Company is required for a new-company lead.');
      return;
    }
    if (newLead.mode === 'existing' && !newLead.accountId) {
      createGuard.block('account', 'Pick the existing account for this lead.');
      return;
    }
    // Checked AFTER the account, because the account is what fills it.
    if (!newLead.regionId) {
      createGuard.block('region', 'Region is required.');
      return;
    }
    if (!newLead.description.trim()) {
      createGuard.block('description', 'Say what the ask is — a lead with no context gives whoever picks it up nothing to act on.');
      return;
    }
    createGuard.clear();
    const optimisticId = `LEAD-OPT-${Date.now()}`;
    const optimistic: Lead = {
      id: optimisticId,
      name: newLead.subject,
      company: '—',
      email: '',
      phone: '',
      source: newLead.sourceChannel,
      status: 'new',
      mqlStatus: 'pending',
      sqlStatus: 'pending',
      score: null,
      assignedTo: 'You',
      createdAt: 'Just now',
      lastActivity: 'Just now',
      value: 0,
      region: selectedRegionLabel || '—',
      regionId: newLead.regionId,
    };
    setAllLeads((prev) => [optimistic, ...prev]);
    setShowCreateModal(false);

    try {
      const body: Record<string, unknown> = {
        subject: newLead.subject.trim(),
        source_channel: newLead.sourceChannel,
        region_id: newLead.regionId,
      };
      if (newLead.subChannel.trim()) body.source_sub_channel = newLead.subChannel.trim();
      if (newLead.mode === 'existing') {
        // Existing account: link to the real records; do NOT also send typed
        // person/company (the account/contact ARE the company selection).
        if (newLead.accountId) body.account_id = newLead.accountId;
        if (newLead.primaryContactId) body.primary_contact_id = newLead.primaryContactId;
      } else {
        // New company: capture person + company inline (0043); seeded on
        // convert (Contact + find-or-create Account). No account_id.
        if (newLead.firstName.trim()) body.contact_first_name = newLead.firstName.trim();
        if (newLead.lastName.trim()) body.contact_last_name = newLead.lastName.trim();
        if (newLead.email.trim()) body.contact_email = newLead.email.trim();
        if (newLead.phone.trim()) body.contact_phone = newLead.phone.trim();
        if (newLead.jobTitle.trim()) body.contact_title = newLead.jobTitle.trim();
        if (newLead.companyName.trim()) body.company_name = newLead.companyName.trim();
        // Company details ride only on this branch (rule 11).
        const co = newLead.company;
        if (co.website.trim()) body.company_website = co.website.trim();
        if (co.industryTypeId) body.company_industry_type_id = co.industryTypeId;
        if (co.employeeCount.trim() && Number.isFinite(Number(co.employeeCount))) {
          body.company_employee_count = Math.max(0, Math.trunc(Number(co.employeeCount)));
        }
        if (co.city.trim()) body.company_city = co.city.trim();
        if (co.country) body.company_country = co.country;
      }
      if (newLead.description.trim()) body.description = newLead.description.trim();
      const ev = newLead.estimatedValue.trim();
      if (ev) {
        const n = Number(ev);
        if (Number.isFinite(n) && n >= 0) {
          body.estimated_value = n;
          body.currency = newLead.currency;
        }
      }
      // Qualification captured on this form (2026-08-13 spec). Sent only when
      // the ROLE may decide that gate — the server refuses otherwise, and a
      // hidden control must never post a value the user could not see.
      if (canApproveMqlAtCreate(user?.role) && newLead.mqlApproved) {
        body.mql_approved = true;
        const sc = newLead.mqlScore.trim();
        if (sc) body.mql_score = Number(sc);
      }
      if (canApproveSqlAtCreate(user?.role) && newLead.sqlApproved) {
        body.sql_approved = true;
      }
      const saved = await LeadsApi.create(body);
      const real = toLead(saved as Record<string, unknown>);
      setAllLeads((prev) => prev.map((l) => (l.id === optimisticId ? real : l)));
      invalidateLeads();  // reflect the new lead in the List grid immediately
      setNewLead({
        subject: '',
        regionId: newLead.regionId,  // keep last-used region for the next create
        sourceChannel: 'inbound_marketing',
        subChannel: '',
        accountId: '',
        primaryContactId: '',
        estimatedValue: '',
        currency: newLead.currency,  // keep last-used currency
        mode: newLead.mode,  // keep last-used capture mode
        firstName: '', lastName: '', email: '', phone: '', jobTitle: '',
        companyName: '', company: EMPTY_LEAD_COMPANY, description: '',
        // Deliberately NOT carried over like region/currency: approving the
        // next lead by accident because the box was still ticked is a
        // governance mistake, not a convenience.
        mqlApproved: false, mqlScore: '', sqlApproved: false,
      });
      toast.success('Lead created');
    } catch (err) {
      setAllLeads((prev) => prev.filter((l) => l.id !== optimisticId));
      // A refusal that names a field goes to THAT field — the duplicate-name
      // guard returns {field: "subject"}, and telling someone "already called
      // X" without putting the cursor in the box they must change is the
      // says-WHAT-never-WHERE defect useFieldGuard exists to prevent (rule 12).
      // Anything field-less (permission, network, workflow state) stays a toast.
      const field = apiErrorField(err);
      const message = formatApiError(err, 'Failed to create lead');
      if (field === 'subject') createGuard.block('subject', message);
      else toast.error(message);
    }
  };

  // ─── MQL / SQL workflow ─────────────────────────────────────────────────
  // Slice B.2 — open the manual-approval modal. Pre-fills with the lead's
  // current score (if any) so the marketing lead can adjust before
  // confirming. Rationale is captured into audit_logs.context.
  const handleMqlApprove = () => {
    if (!selected) return;
    setMqlScoreInput(selected.score !== null ? String(selected.score) : '');
    setMqlRationaleInput('');
    setShowMqlApproveModal(true);
  };

  const handleConfirmMqlApprove = async () => {
    if (!selected) return;
    const scoreStr = mqlScoreInput.trim();
    let score: number | null = null;
    if (scoreStr.length > 0) {
      const n = Number(scoreStr);
      if (!Number.isFinite(n) || n < 0 || n > 100) {
        mqlGuard.block('score', 'Score must be a number between 0 and 100.');
        return;
      }
      score = Math.round(n * 100) / 100;
    }
    setSavingMql(true);
    try {
      const body: Record<string, unknown> = {};
      if (score !== null) body.score = score;
      if (mqlRationaleInput.trim()) body.rationale = mqlRationaleInput.trim();
      const saved = await LeadsApi.mqlApprove(selected.id, body);
      upsertLead(saved);
      setShowMqlApproveModal(false);
      setAgentScore(null);
      toast.success(score !== null ? `MQL approved (${score}/100)` : 'MQL approved');
    } catch (err) {
      toast.error(formatApiError(err, 'MQL approve failed'));
    } finally {
      setSavingMql(false);
    }
  };

  // Slice B.2 — kick off AGT-03 on this lead. The agent reads
  // source/account/activity signals, calls the LLM, returns a 0..100
  // score + a recommended action + a rationale. The lead's mql_status
  // does NOT change here — it's HITL-gated (FR-Q-02). Clicking "Use this
  // score" below transfers the values into the Approve MQL modal.
  const handleScoreWithAi = async () => {
    if (!selected) return;
    setScoringWithAi(true);
    setAgentScore(null);
    setAgentScoreExpanded(false);
    try {
      const resp = await Agents.scoreMql({ lead_id: selected.id }) as {
        output?: {
          mql_score?: number;
          recommended_action?: string;
          rationale?: string;
        };
        hitl_required?: boolean;
      };
      const out = resp.output ?? {};
      setAgentScore({
        mqlScore: typeof out.mql_score === 'number' ? out.mql_score : null,
        recommendedAction: String(out.recommended_action ?? 'needs_more_signal'),
        rationale: String(out.rationale ?? '(no rationale returned)'),
        hitlRequired: !!resp.hitl_required,
      });
      setAiModalOpen(true);
      toast.success('Agent score ready');
    } catch (err) {
      toast.error(formatApiError(err, 'Agent scoring failed'));
    } finally {
      setScoringWithAi(false);
    }
  };

  // Accept the AGT-03 suggestion: PERSIST the score as an advisory
  // agent-recommendation (mql_status → agent_recommended). This does NOT
  // approve the MQL gate — the marketing lead still approves/rejects separately
  // via the gate controls; it just records the AI's recommendation so it stops
  // being a throwaway number and the agent-recommended surfaces light up.
  const handleUseAgentScore = () => {
    if (!agentScore || agentScore.mqlScore === null) return;
    void saveScore(agentScore.mqlScore, true);
    setAiModalOpen(false);
  };

  // The reviewer disagrees with the AI number — close the modal and drop
  // straight into the SAME header score editor a manual entry always
  // uses (canEditMqlScore), pre-filled with the AI's number as a
  // starting point rather than making them retype from a blank field.
  const handleAddManualScore = () => {
    setAiModalOpen(false);
    setScoreDraft(agentScore?.mqlScore != null ? String(agentScore.mqlScore) : '');
    setInlineEdit('score');
  };

  const handleMqlReject = () => {
    if (!selected) return;
    setMqlRejectReason('');
    setShowMqlRejectModal(true);
  };

  const submitMqlReject = async () => {
    if (!selected) return;
    setMqlRejecting(true);
    try {
      const saved = await LeadsApi.mqlReject(selected.id, {
        reason: mqlRejectReason.trim() || undefined,
      });
      upsertLead(saved);
      setShowMqlRejectModal(false);
      toast.success('MQL rejected');
    } catch (err) {
      toast.error(formatApiError(err, 'MQL reject failed'));
    } finally {
      setMqlRejecting(false);
    }
  };

  // Advisory BANT — toggle a single criterion. Optimistic + persisted to
  // the backend so the state survives a refresh / lead switch.
  const handleBantToggle = async (id: string, next: boolean) => {
    if (!selected) return;
    const prior = qualChecks;
    const optimistic = { ...prior, [id]: next };
    setQualChecks(optimistic);
    // Approve-SQL refuses at the override-reason box when a required item is
    // unconfirmed. Ticking the last one from inside that dialog satisfies the
    // refusal from a DIFFERENT field, which the guard's clear-on-edit cannot
    // see -- so a red ring would sit around a box that is now optional.
    if (requiredQualificationCriteria.every((c) => optimistic[c.id])) {
      sqlGuard.clear();
    }
    try {
      const saved = await LeadsApi.setBant(selected.id, {
        [id]: next,
      } as Partial<Record<'budget' | 'authority' | 'need' | 'timeline' | 'competitive', boolean>>);
      upsertLead(saved);
    } catch (err) {
      setQualChecks(prior);
      toast.error(formatApiError(err, 'Failed to save BANT'));
    }
  };

  // Open the in-app SQL-approve modal. Replaces the previous native
  // confirm()/prompt() pair so the "localhost:8701 says" browser chrome
  // is gone and the BANT advisory + rationale capture live in one flow.
  // ─── Re-open a disqualified lead ────────────────────────────────────────
  // The correction for a mistaken rejection. Manager+ only, mirroring the
  // backend gate; a reason is required, so this uses the shared PromptDialog
  // with `required` rather than a confirm-only dialog.
  const [showReopenModal, setShowReopenModal] = useState(false);
  const [reopening, setReopening] = useState(false);

  const submitReopen = async (reason: string) => {
    if (!selected) return;
    setReopening(true);
    try {
      upsertLead(await LeadsApi.reopen(selected.id, { reason }));
      setShowReopenModal(false);
      toast.success('Lead re-opened — it is back in the active pipeline.');
    } catch (e) {
      // Window expiry, an already-open lead and the recycle-bin boundary all
      // come back as reasoned refusals; show the server's sentence rather than
      // a generic failure, since each one tells the user a different next step.
      toast.error(formatApiError(e));
    } finally {
      setReopening(false);
    }
  };

  const handleSqlApprove = () => {
    if (!selected) return;
    setSqlApproveRationale('');
    setShowSqlApproveModal(true);
  };

  const submitSqlApprove = async () => {
    if (!selected) return;
    // Required ONLY when BANT items are unconfirmed -- this is a governed
    // qualification override, and an override with no stated reason is not
    // auditable. Refused at the field rather than by grabbing the button,
    // because a conditionally-required field needs to SAY it is the thing
    // standing in the way; the dialog's prose above explains why, and this
    // puts the cursor in the box it is talking about.
    if (bantMissing.length > 0 && !sqlApproveRationale.trim()) {
      sqlGuard.block('rationale', `Give the override reason — ${bantMissing.length} required qualification item${bantMissing.length === 1 ? ' is' : 's are'} unconfirmed, and the override is recorded on the lead.`);
      return;
    }
    sqlGuard.clear();
    setSqlApproving(true);
    try {
      const body: Record<string, unknown> = {};
      const rationale = sqlApproveRationale.trim();
      if (rationale) body.reason = rationale;
      // Governed override: the 3 required BANT items aren't confirmed. The
      // reason is required in this branch (refused above, at the field) and the
      // backend records it as a qualification override.
      if (bantMissing.length > 0) body.bant_override = true;
      const saved = await LeadsApi.sqlApprove(selected.id, body);
      upsertLead(saved);
      setShowSqlApproveModal(false);
      toast.success(bantMissing.length > 0
        ? 'SQL approved with override — recorded on the lead'
        : 'SQL approved — lead is ready to promote');
    } catch (err) {
      toast.error(formatApiError(err, 'SQL approve failed'));
    } finally {
      setSqlApproving(false);
    }
  };

  const handleSqlReject = () => {
    if (!selected) return;
    setSqlRejectReason('');
    setShowSqlRejectModal(true);
  };

  const submitSqlReject = async () => {
    if (!selected) return;
    setSqlRejecting(true);
    try {
      const saved = await LeadsApi.sqlReject(selected.id, {
        reason: sqlRejectReason.trim() || undefined,
      });
      upsertLead(saved);
      setShowSqlRejectModal(false);
      toast.success('SQL rejected');
    } catch (err) {
      toast.error(formatApiError(err, 'SQL reject failed'));
    } finally {
      setSqlRejecting(false);
    }
  };

  // ─── Log activity (Option C verification path) ────────────────────────
  // Posts to /api/v1/activities with lead_id=selected.id. The backend
  // ActivityService hook auto-bumps lead.status (new → attempting_contact
  // → engaged) based on activity count; we re-fetch the lead afterwards
  // so the side panel reflects the new status immediately.
  const openLogActivityModal = () => {
    if (!selected) return;
    setActivityType('call');
    setActivitySubject('');
    setActivityBody('');
    setActivityWhen('now');
    setActivityCustomAt('');
    setShowLogActivityModal(true);
  };

  // Resolve the When preset into a concrete ISO timestamp. Returns null for
  // 'custom' when the user hasn't filled it in (caller surfaces an error).
  const resolveOccurredAt = (when: WhenPreset, custom: string): string | null => {
    if (when === 'custom') {
      // Typed wall-clock is in the USER's zone → store UTC (input-in edge).
      return localInputToUtc(custom);
    }
    const d = new Date();
    if (when === '1h') d.setHours(d.getHours() + 1);
    else if (when === '4h') d.setHours(d.getHours() + 4);
    else if (when === 'tomorrow') { d.setDate(d.getDate() + 1); d.setHours(9, 0, 0, 0); }
    else if (when === 'next_week') d.setDate(d.getDate() + 7);
    return d.toISOString();
  };

  const handleLogActivity = async () => {
    if (!selected) return;
    if (!activitySubject.trim()) {
      activityGuard.block('subject', 'Subject is required.');
      return;
    }
    const occurredAt = resolveOccurredAt(activityWhen, activityCustomAt);
    if (!occurredAt) {
      activityGuard.block('customAt', 'Pick a date and time for the custom schedule.');
      return;
    }
    activityGuard.clear();
    setLoggingActivity(true);
    try {
      await ActivitiesApi.create({
        activity_type: activityType,
        occurred_at: occurredAt,
        subject: activitySubject.trim(),
        body: activityBody.trim() || undefined,
        lead_id: selected.id,
      });
      // Refetch the lead so the auto-bumped status / first_contact_at
      // surface immediately on the side panel + the pipeline deck.
      const fresh = await LeadsApi.get(selected.id);
      upsertLead(fresh);
      setTimelineRefreshKey((k) => k + 1);
      setShowLogActivityModal(false);
      const isFuture = new Date(occurredAt).getTime() > Date.now() + 60_000;
      toast.success(isFuture ? 'Activity scheduled' : 'Activity logged');
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to log activity'));
    } finally {
      setLoggingActivity(false);
    }
  };

  // ─── Manual status change (V&R Option C) ──────────────────────────────
  // Inline dropdown handler — owner can move forward within new /
  // attempting_contact / engaged; sales_manager+ can also rewind. Terminal
  // statuses (qualified / converted / disqualified) are protected and only
  // settable via their dedicated workflow endpoints.
  const handleManualStatusChange = async (next: LeadStatus) => {
    if (!selected) return;
    if (next === selected.status) return;
    await changeLeadStatus(selected.id, next);
  };

  const handleDeleteLead = () => {
    if (!selected || !isAdmin) return;
    setShowDeleteModal(true);
  };

  const submitDeleteLead = async () => {
    if (!selected || !isAdmin) return;
    const leadId = selected.id;
    const prevList = allLeads;
    setDeletingLead(true);
    setDeleting(true);
    // Optimistic — drop from local list + close the panel.
    setAllLeads((prev) => prev.filter((l) => l.id !== leadId));
    setSelectedLead(null);
    try {
      await LeadsApi.delete(leadId);
      invalidateLeads();  // drop it from the List grid too
      setShowDeleteModal(false);
      toast.success('Lead deleted');
    } catch (err) {
      setAllLeads(prevList);
      toast.error(formatApiError(err, 'Failed to delete lead'));
    } finally {
      setDeleting(false);
      setDeletingLead(false);
    }
  };

  /**
   * Used by both the side-panel status dropdown and the kanban
   * drag-and-drop path. Optimistic update with rollback on error.
   */
  const changeLeadStatus = async (leadId: string, next: LeadStatus) => {
    const target = allLeads.find((l) => l.id === leadId);
    if (!target || target.status === next) return;
    const prevList = allLeads;
    setAllLeads((curr) => curr.map((l) => l.id === leadId ? { ...l, status: next } : l));
    try {
      const saved = await LeadsApi.changeStatus(leadId, { new_status: next });
      upsertLead(saved);
      toast.success(`Status set to ${next.replace('_', ' ')}`);
    } catch (err) {
      setAllLeads(prevList);
      toast.error(formatApiError(err, 'Status change failed'));
    }
  };

  // Kanban drag handlers — same pattern as Pipeline.tsx.
  const handleLeadDragStart = (e: React.DragEvent<HTMLDivElement>, lead: Lead) => {
    e.dataTransfer.setData('text/plain', lead.id);
  };
  const handleLeadDrop = async (e: React.DragEvent, targetStatus: LeadStatus) => {
    e.preventDefault();
    setDragOverStatus(null);
    const leadId = e.dataTransfer.getData('text/plain');
    if (!leadId) return;
    if (targetStatus === 'converted') {
      toast.error('Drag-drop cannot promote a lead — use the Promote to Opportunity flow.');
      return;
    }
    if (targetStatus === 'disqualified') {
      toast.error('Drag-drop cannot disqualify — use Close without Conversion on the side panel.');
      return;
    }
    await changeLeadStatus(leadId, targetStatus);
  };

  // ─── Edit ───────────────────────────────────────────────────────────────
  // Inline field patch — PATCH one Lead Details field and refresh in place.
  /** Returns whether the patch actually landed. It swallows its own errors (it
   *  toasts them), so a caller that needs to say something MORE about the
   *  change — the account picker announcing a region move — would otherwise
   *  announce it after a failed save too. */
  const patchLeadField = async (body: Record<string, unknown>): Promise<boolean> => {
    if (!selected) return false;
    setInlineSaving(true);
    try {
      const saved = await LeadsApi.update(selected.id, body);
      upsertLead(saved);
      setInlineEdit(null);
      toast.success('Lead updated');
      return true;
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      return false;
    } finally {
      setInlineSaving(false);
    }
  };

  // Set/update the MQL score outside the approve moment (advisory — does not
  // approve the gate). `agentRecommended` records the AGT-03 suggestion.
  const saveScore = async (score: number, agentRecommended = false) => {
    if (!selected) return;
    if (!Number.isFinite(score) || score < 0 || score > 100) {
      inlineGuard.block('score', 'Score must be between 0 and 100.');
      return;
    }
    inlineGuard.clear();
    setInlineSaving(true);
    try {
      const saved = await LeadsApi.setScore(selected.id, { mql_score: score, agent_recommended: agentRecommended });
      upsertLead(saved);
      setInlineEdit(null);
      toast.success(agentRecommended ? 'AI score saved (agent recommended)' : 'Lead score updated');
    } catch (err) {
      toast.error(formatApiError(err, 'Could not save score'));
    } finally {
      setInlineSaving(false);
    }
  };

  // Materialize the captured (typed) person as a real Contact on the lead's
  // account + link it — the pre-convert path (a Contact needs an account, so
  // this is only offered once the lead is account-linked).
  const saveCapturedContact = async () => {
    if (!selected) return;
    setInlineSaving(true);
    try {
      const saved = await LeadsApi.saveContact(selected.id);
      upsertLead(saved);
      invalidateLeads();
      toast.success('Contact saved — it now appears on the Contacts page');
    } catch (err) {
      toast.error(formatApiError(err, 'Could not save contact'));
    } finally {
      setInlineSaving(false);
    }
  };

  // ─── Reassign ───────────────────────────────────────────────────────────
  const openReassignModal = () => {
    if (!selected) return;
    setShowReassignModal(true);
  };

  // `handleConfirmReassign` / `reassignTo` / `reassignGuard` were DELETED here
  // (2026-08-25): the shared ReassignOwnerModal owns the picker, the empty-field
  // refusal and the toast now. Leaving a second copy of that logic behind is how
  // the two surfaces drift.

  // ─── Inline source-channel create (from the New Lead modal) ─────────────
  const openNewSourceModal = (currentSelection: string) => {
    setSourcePreSentinel(currentSelection);
    setSourceDraftCode('');
    setSourceDraftLabel('');
    setShowNewSourceModal(true);
  };

  const cancelNewSourceModal = () => {
    // Restore the pre-sentinel selection so the dropdown doesn't get stuck
    // on the "__add_new_source__" sentinel value.
    setNewLead((p) => ({ ...p, sourceChannel: sourcePreSentinel }));
    setShowNewSourceModal(false);
  };

  const submitNewSource = async () => {
    const code = sourceDraftCode.trim().toLowerCase();
    const label = sourceDraftLabel.trim();
    if (code.length < 2 || !/^[a-z0-9][a-z0-9_]*$/.test(code)) {
      sourceGuard.block('code', 'Code must be lowercase letters / digits / underscore (e.g. "event_2026").');
      return;
    }
    if (label.length < 1) {
      sourceGuard.block('label', 'Label is required.');
      return;
    }
    sourceGuard.clear();
    setSavingSource(true);
    try {
      const saved = await LeadSourcesApi.create({
        code,
        label,
        is_active: true,
      });
      // Refresh local lead_sources state so the dropdown shows the new row
      // immediately, then auto-select it on the lead being created.
      setLeadSources((prev) => [...prev, saved].sort((a, b) => a.sort_order - b.sort_order));
      setNewLead((p) => ({ ...p, sourceChannel: saved.code }));
      setShowNewSourceModal(false);
      // Same reason as the dialog hint above: this toast now fires for reps,
      // managers, execs, ops and marketing, none of whom can open /settings.
      // Confirm what happened, not where an admin could go look at it.
      toast.success(`Source "${saved.label}" added and selected — now available org-wide.`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add source'));
    } finally {
      setSavingSource(false);
    }
  };

  // ─── Inline sub-channel create (Create + Edit forms) ────────────────────
  const openNewSubChannelModal = (parentChannel: string) => {
    setSubChannelModalContext('new');
    setSubChannelDraftParent(parentChannel);
    setSubChannelDraftLabel('');
    setShowNewSubChannelModal(true);
  };

  const cancelNewSubChannelModal = () => {
    // Restore the current sub-channel value on the relevant form so the
    // input doesn't get stuck displaying the sentinel string.
    if (subChannelModalContext === 'new') {
      setNewLead((p) => ({ ...p, subChannel: p.subChannel === SUBCHANNEL_ADD_SENTINEL ? '' : p.subChannel }));
    }
    setShowNewSubChannelModal(false);
    setSubChannelModalContext(null);
  };

  const submitNewSubChannel = async () => {
    const label = subChannelDraftLabel.trim();
    if (label.length < 1) {
      subGuard.block('label', 'Label is required.');
      return;
    }
    // No field here — the parent channel is chosen on the lead form that
    // opened this dialog, not inside it.
    if (!subChannelDraftParent) {
      toast.error('Pick a source channel first.');
      return;
    }
    subGuard.clear();
    setSavingSubChannel(true);
    try {
      const saved = await LeadSubChannelsApi.create({
        source_channel: subChannelDraftParent,
        label,
        is_active: true,
      });
      // Append to local catalog so the datalist refreshes immediately,
      // and auto-fill the relevant form's sub-channel field with the new
      // label. The catalog rules at the section level take care of
      // re-sorting on next render.
      setLeadSubChannels((prev) => [...prev, saved]);
      if (subChannelModalContext === 'new') {
        setNewLead((p) => ({ ...p, subChannel: saved.label }));
      }
      setShowNewSubChannelModal(false);
      setSubChannelModalContext(null);
      toast.success(`Sub-channel "${saved.label}" added — saved in Settings → Lead Sources too.`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add sub-channel'));
    } finally {
      setSavingSubChannel(false);
    }
  };



  // ─── Inline contact create (from the New Lead modal) ────────────────────
  const openNewContactModal = () => {
    if (!newLead.accountId) {
      toast.error('Pick an account first — a contact belongs to an account.');
      return;
    }
    setContactDraftFirst('');
    setContactDraftLast('');
    setContactDraftEmail('');
    setContactDraftTitle('');
    setShowNewContactModal(true);
  };

  const submitNewContact = async () => {
    const first = contactDraftFirst.trim();
    const last = contactDraftLast.trim();
    const email = contactDraftEmail.trim();
    // Backend ContactCreate requires first_name, last_name AND email.
    if (!first) return contactGuard.block('first', 'First name is required.');
    if (!last) return contactGuard.block('last', 'Last name is required.');
    if (!email) return contactGuard.block('email', 'Email is required.');
    contactGuard.clear();
    if (!newLead.accountId) {
      toast.error('Pick an account first.');
      return;
    }
    setSavingContact(true);
    try {
      const body: Record<string, unknown> = {
        first_name: first,
        last_name: last,
        email,
        account_id: newLead.accountId,
      };
      if (contactDraftTitle.trim()) body.title = contactDraftTitle.trim();
      const saved = await ContactsApi.create(body);
      const newId = String(saved.id ?? '');
      if (newId) {
        setNewLead((p) => ({ ...p, primaryContactId: newId }));
        setContactPickerReloadKey((k) => k + 1);
      }
      qc.invalidateQueries({ queryKey: ['contacts'] });
      setShowNewContactModal(false);
      const full = `${first} ${contactDraftLast.trim()}`.trim();
      toast.success(`Contact "${full}" created`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create contact'));
    } finally {
      setSavingContact(false);
    }
  };

  // ─── Close without conversion ──────────────────────────────────────────
  const openCloseModal = () => {
    if (!selected) return;
    setCloseReason('');
    setShowCloseModal(true);
  };

  const handleConfirmClose = async () => {
    if (!selected || closeReason.trim().length < 2) {
      closeGuard.block('reason', 'Closing reason is required (min 2 chars).');
      return;
    }
    closeGuard.clear();
    const leadId = selected.id;
    try {
      const saved = await LeadsApi.closeWithoutConversion(leadId, { reason: closeReason.trim() });
      // Backend flips status to 'disqualified' and soft-deletes. Upsert into
      // allLeads (don't remove) so the Disqualified deck count and the
      // "X leads dropped to Disqualified" callout update immediately — the
      // default active-board view already hides terminal-status leads.
      upsertLead(saved);
      setSelectedLead(null);
      setShowCloseModal(false);
      toast.success('Lead closed — moved to Disqualified');
    } catch (err) {
      toast.error(formatApiError(err, 'Close lead failed'));
    }
  };

  // ─── Convert ────────────────────────────────────────────────────────────
  const openConvertModal = () => {
    if (!selected) return;
    if (selected.sqlStatus !== 'approved') {
      toast.error('Lead must be SQL-approved before conversion. Click "Approve SQL" first.');
      return;
    }
    setConvertAccountId('');
    setConvertNotes('');
    setShowConvertModal(true);
  };

  // "Needs you now" governed-action bridge: once the panel-selected lead has
  // resolved into `selected`, fire the SAME opener the hero uses (convert or
  // log-activity), then clear the parked intent so it runs exactly once.
  useEffect(() => {
    if (!pendingAttnAction) return;
    if (selectedLead !== pendingAttnAction.id || !selected) return;
    if (pendingAttnAction.kind === 'promote') openConvertModal();
    else openLogActivityModal();
    setPendingAttnAction(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingAttnAction, selectedLead, selected]);

  const handleConvertLead = async () => {
    if (!selected) return;
    if (!convertServiceOfferingId) {
      convertGuard.block('offering', 'Pick a service offering to promote.');
      return;
    }
    // Defensive — block re-convert if the lead is already terminal.
    if (isTerminal(selected)) {
      toast.error(`Lead is already ${selected.status === 'converted' ? 'promoted' : selected.status}; nothing to promote.`);
      return;
    }
    // Domain gate: a $0 lead promotes to a $0 opportunity that adds nothing to
    // the pipeline. Every promote path (stepper + the promotion bar) enforces
    // this. Estimated value is trivially set inline in the header rail.
    if (!(selected.value > 0)) {
      toast.error('Add an estimated value first — a $0 lead promotes to a $0 opportunity that won\'t count in the pipeline.');
      return;
    }
    // Slice B.1 — when the lead has no account, the backend requires
    // auto_account_name. Surface a clean inline error before submitting
    // so the user doesn't have to decode a 422 envelope.
    if (!selected.accountId && !convertAccountId) {
      convertGuard.block('account', 'This lead has no account — pick an existing account or create a new one.');
      return;
    }
    // Notes are required to convert. Only ASKED for when the lead has none:
    // a lead captured through the form always does, so this never nags. The
    // server enforces the same rule (`convert_lead`), because Ask StaffMind and
    // the API convert too -- this is the surface that makes it fixable rather
    // than a 422.
    if (!(selected.description || '').trim() && !convertNotes.trim()) {
      convertGuard.block('notes', 'Add what the ask is — this lead arrived without notes, and the opportunity is worked by people who were not on the first call.');
      return;
    }
    convertGuard.clear();
    const leadId = selected.id;
    const prev = allLeads;
    setShowConvertModal(false);
    try {
      const body: Record<string, unknown> = {
        name: opportunityNameFromLead(selected.name),
        service_offering_id: convertServiceOfferingId,
        additional_service_offering_ids: convertAdditionalIds.filter((id) => id !== convertServiceOfferingId),
        // Currency: the LEAD's own currency wins (the server falls back to
        // it when the body omits tcv_currency) — the old hardcoded 'USD'
        // converted an EUR lead into a "USD" deal carrying the EUR number.
        ...(selected.currency ? { tcv_currency: selected.currency } : {}),
        tcv_amount: selected.value || 0,
        // Only when the lead has none of its own: `convert_lead` ignores these
        // otherwise, and what the rep wrote at capture must win.
        ...(convertNotes.trim() ? { lead_notes: convertNotes.trim() } : {}),
        // Omitted entirely when blank: `ConvertLeadRequest.expected_close_date`
        // is optional, so absent and null mean the same thing to the server and
        // sending the key adds nothing.
        ...(convertExpectedClose ? { expected_close_date: convertExpectedClose } : {}),
      };
      // Existing-account path: attach the picked account to the lead first
      // (the convert endpoint reads the lead's account_id). New accounts are
      // created up-front via the shared quick-create, so they arrive here as
      // an existing account_id too — no auto_account_name needed.
      if (!selected.accountId && convertAccountId) {
        await LeadsApi.update(leadId, { account_id: convertAccountId });
      }
      const opp = await LeadsApi.convert(leadId, body) as {
        id?: string;
        short_id?: string;
        name?: string;
      };
      // Keep the lead in local state with status='converted' so the
      // pipeline + funnel deck counts reflect the conversion immediately.
      // The card grid filter hides terminal leads from the default 'all'
      // view (only the explicit Converted-deck filter surfaces them) —
      // see `filtered` useMemo. Stale buttons on the side panel are
      // already gated via isTerminal() guards.
      // Also pin the opportunity id locally so the side panel's
      // "Open opportunity →" link works without a server round-trip
      // if the user reopens the converted lead from the deck filter.
      const newOppId = typeof opp?.id === 'string' ? opp.id : null;
      setAllLeads((curr) => curr.map((l) => (
        l.id === leadId
          ? { ...l, status: 'converted' as LeadStatus, convertedOpportunityId: newOppId }
          : l
      )));
      // Stay on the (now-converted) lead detail — its status is updated above,
      // so the page re-renders in the converted layout with the "Open
      // opportunity" CTA. The user navigates to the deal from here instead of
      // being bounced back to the list.
      setConvertAutoAccountName('');
      setConvertAccountId('');
      // Fix #4 — give the user a path to the new opportunity. Sonner
      // accepts a JSX action, so we render a Link directly inside the
      // toast.
      const oppLabel = opp?.short_id ? String(opp.short_id) : 'opportunity';
      toast.success('Lead promoted to opportunity', {
        description: newOppId ? `Created ${oppLabel}` : undefined,
        action: newOppId ? {
          label: 'View',
          onClick: () => { window.location.href = `/deals/${newOppId}`; },
        } : undefined,
      });
    } catch (err) {
      setAllLeads(prev);
      toast.error(formatApiError(err, 'Conversion failed'));
    }
  };

  // Lifecycle advance — the ONE place the "move to the next stage" logic lives
  // (gate + value checks). Used by BOTH the Lifecycle stepper and the Next Steps
  // card so they advance identically (CLAUDE.md rule 12).
  const advanceLifecycle = (target: LeadStatus) => {
    if (!selected || isTerminal(selected) || target === selected.status) return;
    const hasValue = selected.value > 0;
    const mqlReady = selected.mqlStatus === 'approved' || selected.mqlStatus === 'not_applicable';
    const openValueEdit = () => {
      setValueDraft(selected.value ? String(selected.value) : '');
      setValueCurrencyDraft(selected.currency ?? 'USD');
      setInlineEdit('value');
    };
    if (target === 'attempting_contact' || target === 'engaged') {
      handleManualStatusChange(target);
    } else if (target === 'qualified') {
      if (selected.sqlStatus === 'approved') return;
      if (!hasValue) {
        openValueEdit();
        valueGuard.block('value', "Add an estimated value first — a $0 lead can't be sized for the pipeline.");
        return;
      }
      if (!mqlReady) { toast.error('Approve MQL first — sales qualification needs marketing sign-off.'); return; }
      handleSqlApprove();
    } else if (target === 'converted') {
      if (!hasValue) { toast.error('Add an estimated value first — a $0 lead promotes to a $0 opportunity that won\'t count in the pipeline.'); openValueEdit(); return; }
      if (selected.sqlStatus !== 'approved') { toast.error('Approve SQL first to promote this lead.'); return; }
      openConvertModal();
    }
  };

  // Lifecycle-stage-based "next step" for the Next Steps card — guides the rep to
  // the next lifecycle stage in plain language (distinct from the gate-based
  // `nextStepFor` used by the grid/queue). Null on terminal leads.
  const lifecycleNext = (): { tag: string; title: string; desc: string; ctaLabel: string; ctaKind: 'contact' | 'promote'; target: LeadStatus } | null => {
    if (!selected || isTerminal(selected)) return null;
    switch (selected.status) {
      case 'new':
        return { tag: 'Needs contact', title: 'Contact this lead', desc: 'Reach out, then mark it contacted to advance the lifecycle.', ctaLabel: 'Mark as contacted', ctaKind: 'contact', target: 'attempting_contact' as LeadStatus };
      case 'attempting_contact':
        return { tag: 'Needs engagement', title: 'Engage this lead', desc: 'Once the prospect responds, mark the lead engaged.', ctaLabel: 'Mark as engaged', ctaKind: 'contact', target: 'engaged' as LeadStatus };
      case 'engaged':
        return { tag: 'Needs qualification', title: 'Qualify this lead', desc: 'Approve the MQL and SQL gates to qualify it for pipeline.', ctaLabel: 'Mark as qualified', ctaKind: 'contact', target: 'qualified' as LeadStatus };
      case 'qualified':
        return { tag: 'Ready to promote', title: 'Promote to opportunity', desc: 'Create the opportunity from this qualified lead.', ctaLabel: 'Promote to Opportunity', ctaKind: 'promote', target: 'converted' as LeadStatus };
      default:
        return null;
    }
  };

  // ─── Render ─────────────────────────────────────────────────────────────
  return (
    <div className={selected ? 'space-y-2' : 'space-y-4'}>
      {/* Shared ISO 4217 currency suggestions — referenced by the Create New Lead
          and Edit Lead modals. Defined once at page root so both inputs see it
          regardless of which modal is open. */}
      <datalist id="leads-currency-suggestions">
        {CURRENCY_OPTIONS.map((c) => (
          <option key={c.code} value={c.code}>{formatCurrencyOption(c)}</option>
        ))}
      </datalist>
      {/* Page header — hidden in the detail view (the breadcrumb + gradient
          header replace it there; showing both is redundant). */}
      {!selected && (
      <PageHeader
        title="Leads"
        icon={Zap}
        className="mb-0"
        description={
          <>
            {/* Population count, mirroring the Opportunities header. Served
                from `pipelineCounts` — the SAME server aggregate the KPI strip
                and the funnel chips read, so the three cannot disagree, and it
                counts the whole book rather than the fetched page (the defect
                that made Opportunities read "200 deals" for a 483-deal book).
                Falls back to the plain sentence until it resolves, so the
                header never flashes a wrong number. */}
            {pipelineCounts
              ? <>{pipelineCounts.all} lead{pipelineCounts.all === 1 ? '' : 's'} · manage, qualify, and promote</>
              : 'Manage, qualify, and promote incoming leads'}
          </>
        }
        actions={
          <>
            {/* Analytics + attention pair — ONE shared implementation with
                Opportunities (PageHeaderActions), tinted so they read as
                actions rather than page chrome. The drawer lives inside
                LeadsGrid (List view only) — it filters that grid via shared
                state, which the Board's card layout has no equivalent for.
                Clicking this from Board therefore also switches to List, so
                the button visibly does something from either view instead of
                silently setting state Board never renders. */}
            <AnalyticsAction
              label="Lead analytics"
              icon={BarChart3}
              onClick={() => { setView('list'); setShowLeadAnalytics(true); }}
            />
            <NeedsAttentionAction
              count={needsAttentionCount}
              open={showNeedsAttention}
              onClick={() => setShowNeedsAttention((v) => !v)}
            />
            {/* View toggle — Board first (default), List second.
                Matches the Pipeline page exactly. */}
            <div className="flex h-9 overflow-hidden rounded-lg border border-border bg-card">
              <button
                onClick={() => setView('board')}
                className={`px-3.5 text-sm font-semibold transition-colors ${view === 'board' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent hover:text-foreground'}`}
              >
                Board
              </button>
              <button
                onClick={() => setView('list')}
                className={`px-3.5 text-sm font-semibold transition-colors ${view === 'list' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent hover:text-foreground'}`}
              >
                List
              </button>
            </div>
            {canCreate && (
              <button
                onClick={() => setShowImport(true)}
                className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-card px-3.5 text-sm font-semibold hover:bg-accent"
                title="Import leads from a CSV or Excel file"
              >
                <Upload className="h-4 w-4" /> Import
              </button>
            )}
            {canCreate && (
              <button onClick={() => setShowCreateModal(true)} className="inline-flex h-9 items-center gap-2 rounded-lg gradient-primary px-4 text-sm font-semibold text-primary-foreground shadow-glow transition-all hover:brightness-105">
                <Plus className="h-4 w-4" /> New Lead
              </button>
            )}
          </>
        }
      />
      )}

      {/* Funnel — ALWAYS visible, never buried behind the view toggle. List
          shows the compact funnel (chips filter the grid below) + a slim rates
          row (new / conversion — what the funnel can't show); Board renders the
          full interactive pipeline further down. */}
      {!selected && view === 'list' && (
        <div className="space-y-4 rounded-xl border border-border/60 bg-card px-5 py-4 shadow-card">
          {/* Insights on top (timeline-driven). */}
          <EntityKpiStrip entity="leads" variant="rates" columns={2} dense />
          {/* Funnel filter at the BOTTOM — the clickable filter sits right above
              the grid it filters (current pipeline; period lives on the insights). */}
          <div className="border-t border-border/60 pt-4">
            <div className="mb-2.5 flex flex-wrap items-baseline gap-x-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Lead pipeline</h3>
              <span className="text-xs text-muted-foreground/70">click a stage to filter the list below</span>
            </div>
            <LeadPipeline leads={allLeads} counts={pipelineCounts} filter={statusFilter} onFilterChange={setStatusFilter} statusCfgFor={statusCfgFor} compact />
          </div>
        </div>
      )}

      {/* "Needs you now" — a glanceable action queue above the views. Additive
          + read-only: composes the shared nextStepFor brain and opens the lead
          detail (where the governed Promote / Log-activity CTA lives). Hidden
          when a lead detail is open. */}
      {!selected && showNeedsAttention && (
        <NeedsAttentionPanel
          leads={allLeads}
          onAct={(id, kind) => { setSelectedLead(id); setPendingAttnAction({ id, kind }); }}
          onOpen={(id) => setSelectedLead(id)}
          onClose={() => setShowNeedsAttention(false)}
        />
      )}

      {/* Unified Lead Pipeline — combines the former LEAD QUALIFICATION
          FUNNEL and LEAD STATUS PIPELINE strips into a single view.
          Top: gate funnel (Captured → MQL → SQL → Converted) with
          conversion-rate arrows + the disqualified side-drop.
          Bottom: in-flight chip row for the 4 non-terminal lifecycle
          states. See frontend/src/components/LeadPipeline.tsx. */}
      {!selected && (<>
      {/* BOARD-ONLY: the pipeline deck's chips set `statusFilter`, which drives
          the client-side board (`filtered`). The List view is the server-driven
          grid, which has its OWN Status/Owner/MQL/SQL facets + date range — it
          does not read `statusFilter`. Showing the deck in List left clickable
          chips that silently did nothing ("filters not working"). One view, one
          filter system; List leads with the grid workbench. */}
      {view === 'board' && (
        <LeadPipeline
          leads={allLeads}
          counts={pipelineCounts}
          filter={statusFilter}
          onFilterChange={setStatusFilter}
          statusCfgFor={statusCfgFor}
          compact={false}
        />
      )}

      {/* Per-status filter strip — opt-in. The block hides entirely when no
          status is flagged `show_as_kpi_card=true` (which is the default
          since the upper Lead Qualification Funnel already gives the
          top-line MQL → SQL → Converted view). Admins can re-enable any
          status from System Settings → Lead Statuses.
          Restyled to the unified Quick-Actions deck vocabulary — icon
          top-left, count pill top-right, bold tone label, muted subtitle,
          hairline share bar, and a faded corner glyph.
          BOARD-ONLY (same reason as the deck above): these cards set
          `statusFilter`, which only drives the client-side board. In List the
          grid ignores it, so they'd be dead chips. */}
      {view === 'board' && statCards.length > 0 && (
        <div
          className={`grid gap-3 ${
            statCards.length <= 3
              ? 'grid-cols-2 sm:grid-cols-3'
              : statCards.length === 4
              ? 'grid-cols-2 sm:grid-cols-4'
              : statCards.length === 5
              ? 'grid-cols-2 sm:grid-cols-5'
              : 'grid-cols-2 sm:grid-cols-3 lg:grid-cols-6'
          }`}
        >
          {statCards.map((card) => {
            const count = allLeads.filter((l) => l.status === card.code).length;
            const totalCount = allLeads.length;
            const pctShare = totalCount > 0 ? (count / totalCount) * 100 : 0;
            const isActive = statusFilter === card.code;
            const cfg = statusCfgFor(card.code);
            // Tone maps to the unified Quick-Actions vocab: same class
            // shape (gradient / value / countBg / bar / ring) used by
            // Pipeline decks, so light + dark stay consistent across pages.
            const tone =
              card.code === 'new'                ? { gradient: 'dark:from-primary/15 dark:to-primary/5',         value: 'text-primary',     countBg: 'bg-card dark:bg-black border border-primary/40 text-primary',         bar: 'bg-primary',     ring: 'ring-primary/40',     icon: <Sparkles className="h-5 w-5" /> }
            : card.code === 'attempting_contact' ? { gradient: 'dark:from-info/15 dark:to-info/5',               value: 'text-info',        countBg: 'bg-card dark:bg-black border border-info/40 text-info',               bar: 'bg-info',        ring: 'ring-info/40',        icon: <Phone className="h-5 w-5" /> }
            : card.code === 'engaged'            ? { gradient: 'dark:from-warning/15 dark:to-warning/5',         value: 'text-warning',     countBg: 'bg-card dark:bg-black border border-warning/40 text-warning',         bar: 'bg-warning',     ring: 'ring-warning/40',     icon: <MessageCircle className="h-5 w-5" /> }
            : card.code === 'qualified'          ? { gradient: 'dark:from-success/15 dark:to-success/5',         value: 'text-success',     countBg: 'bg-card dark:bg-black border border-success/40 text-success',         bar: 'bg-success',     ring: 'ring-success/40',     icon: <ShieldCheck className="h-5 w-5" /> }
            : card.code === 'converted'          ? { gradient: 'dark:from-chart-5/15 dark:to-chart-5/5',         value: 'text-chart-5',     countBg: 'bg-card dark:bg-black border border-chart-5/40 text-chart-5',         bar: 'bg-chart-5',     ring: 'ring-chart-5/40',     icon: <Rocket className="h-5 w-5" /> }
            : card.code === 'disqualified'       ? { gradient: 'dark:from-destructive/15 dark:to-destructive/5', value: 'text-destructive', countBg: 'bg-card dark:bg-black border border-destructive/40 text-destructive', bar: 'bg-destructive', ring: 'ring-destructive/40', icon: <XCircle className="h-5 w-5" /> }
            :                                       { gradient: 'dark:from-muted dark:to-muted/30',              value: 'text-foreground',  countBg: 'bg-card dark:bg-black border border-border text-foreground',          bar: 'bg-muted-foreground/40', ring: 'ring-primary/40', icon: <Package className="h-5 w-5" /> };
            return (
              <button
                key={card.code}
                onClick={() => setStatusFilter(isActive ? 'all' : card.code)}
                className={`group relative overflow-hidden rounded-xl border-2 bg-card dark:bg-gradient-to-br ${tone.gradient} p-3.5 text-left shadow-md transition-all duration-200 hover:-translate-y-0.5 hover:shadow-glow hover:border-primary/40 active:translate-y-0 ${
                  isActive
                    ? `border-primary ring-2 ${tone.ring} -translate-y-0.5 shadow-glow`
                    : 'border-foreground/15 dark:border-border'
                }`}
              >
                {/* Header row: icon on the left, count pill on the right. */}
                <div className="mb-2 flex items-center justify-between">
                  <span className={`${tone.value} transition-transform group-hover:scale-110`}>
                    {tone.icon}
                  </span>
                  <span className={`inline-flex min-w-[2.75rem] items-center justify-center rounded-full px-3 py-1 text-base font-bold tabular-nums leading-none ${tone.countBg}`}>
                    {count}
                  </span>
                </div>
                {/* Label + description — Quick-Actions style. */}
                <p className={`text-xs font-semibold leading-tight ${tone.value}`}>{cfg.label}</p>
                <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                  {totalCount > 0 ? `${Math.round(pctShare)}% of pipeline` : 'No leads yet'}
                </p>
                {/* Hairline share bar. */}
                <div className="mt-2 h-0.5 w-full overflow-hidden rounded-full bg-secondary/50">
                  <div
                    className={`h-full ${tone.bar} transition-[width] duration-500`}
                    style={{ width: `${Math.max(0, Math.min(100, pctShare))}%` }}
                  />
                </div>
                {/* Faded corner glyph. */}
                <span className="pointer-events-none absolute -right-2 -bottom-2 opacity-[0.06] transition-opacity group-hover:opacity-[0.12] select-none [&>svg]:h-16 [&>svg]:w-16">
                  {tone.icon}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {/* Search — drives the Board (client filter). The List view is the
          shared grid, which has its own server-side search, so hide this
          there to avoid two search boxes. */}
      {view === 'board' && (
        <div className="relative">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            placeholder="Search leads by name, company, or source..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="h-10 w-full rounded-lg border border-input bg-background pl-9 pr-4 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
        </div>
      )}
      </>)}

      <div className="flex gap-6 min-h-[calc(100vh-22rem)]">
        {/* Body — either the rich card grid (default) or a kanban
            board grouped by lifecycle status. Drag-drop dispatches
            changeLeadStatus; the converted + disqualified columns
            are not drop targets (use the explicit Promote / Close
            actions on the side panel for those terminal states). */}
        {!selected && (view === 'list' ? (
          // "List" = the shared enterprise grid (same engine as Opportunities/
          // Accounts/Contacts) — server-driven sort/keyword/date-range. One
          // listing pattern across every entity.
          <div className="w-full">
            <LeadsGrid
              onOpen={(id) => setSelectedLead(id)}
              // A funnel chip or a drill-through link promised a specific set of
              // rows; a saved DEFAULT view must not replace them.
              deepLinked={Boolean(
                statusFilter !== 'all' || Object.keys(drillFacets).length > 0,
              )}
              funnelFacets={{ ...leadFunnelFacets(statusFilter), ...drillFacets }}
              analyticsOpen={showLeadAnalytics}
              onCloseAnalytics={() => setShowLeadAnalytics(false)}
            />
          </div>
        ) : (() => {
          // Default board shows the four in-flight lifecycle columns. When
          // the user clicks a terminal deck (Converted / Disqualified), we
          // render that terminal stage as a single focus column — otherwise
          // the board would show 4 empty in-flight columns and look broken.
          const IN_FLIGHT_STAGES: LeadStatus[] = ['new', 'attempting_contact', 'engaged', 'qualified'];
          const TERMINAL_STAGES_FOCUSABLE: LeadStatus[] = ['converted', 'disqualified'];
          const ALL_FOCUSABLE = [...IN_FLIGHT_STAGES, ...TERMINAL_STAGES_FOCUSABLE];
          const focusLeadStage = ALL_FOCUSABLE.includes(statusFilter as LeadStatus) ? (statusFilter as LeadStatus) : null;
          const stagesToRender: LeadStatus[] = focusLeadStage ? [focusLeadStage] : IN_FLIGHT_STAGES;
          return (
          <div className={`flex-1 grid auto-rows-fr gap-3 pb-4 ${
            focusLeadStage ? 'grid-cols-1' : 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-4'
          }`}>
            {stagesToRender.map((status) => {
              const colLeads = filtered.filter((l) => l.status === status);
              const colCfg = statusCfgFor(status);
              const isTerminal = TERMINAL_STAGES_FOCUSABLE.includes(status);
              return (
                <div
                  key={status}
                  className={`flex flex-col rounded-xl border border-border bg-muted/20 p-3 transition-all ${dragOverStatus === status ? 'ring-2 ring-primary/40 bg-primary/5' : ''}`}
                  onDragOver={isTerminal ? undefined : (e) => { e.preventDefault(); setDragOverStatus(status); }}
                  onDragLeave={isTerminal ? undefined : () => setDragOverStatus(null)}
                  onDrop={isTerminal ? undefined : (e) => handleLeadDrop(e, status)}
                >
                  <div className="mb-3 flex items-center gap-2">
                    <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${colCfg.pillClass}`}>{colCfg.label}</span>
                    {isTerminal && <span className="text-xs text-muted-foreground">terminal</span>}
                    <span className="ml-auto rounded-full bg-secondary px-2 py-0.5 text-xs font-semibold tabular-nums text-muted-foreground">{colLeads.length}</span>
                  </div>
                  <div className="space-y-2.5 min-h-[120px] flex-1">
                    <AnimatePresence>
                      {colLeads.map((lead) => (
                        <LeadKanbanCard
                          key={lead.id}
                          lead={lead}
                          onSelect={(id) => setSelectedLead(selectedLead === id ? null : id)}
                          onDragStart={handleLeadDragStart}
                        />
                      ))}
                    </AnimatePresence>
                    {colLeads.length === 0 && (
                      <p className="rounded-lg border border-dashed border-border bg-muted/10 p-3 text-center text-xs text-muted-foreground">
                        {isTerminal ? 'No leads in this state.' : 'Drop leads here'}
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
          );
        })())}

        {/* Qualification Panel — Canvas Overlay.
            Previously a 380px sticky sidebar squeezed into the list
            column. That gave the lead detail roughly a third of a
            typical monitor and forced everything (BANT, activities,
            history, actions) to compete for narrow vertical space.
            Now it's a full-height overlay drawer that slides in from
            the right with a translucent backdrop over the list. Wide
            enough (up to ~1000px) to breathe on a laptop, capped at
            95vw on smaller screens. Click the backdrop or the X
            button to dismiss. */}
        {selected && (
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="w-full min-w-0"
            role="region"
            aria-label="Lead details"
          >
            <div className="w-full space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-sm">
                  <button onClick={() => setSelectedLead(null)} className="shrink-0 font-medium text-muted-foreground transition-colors hover:text-foreground">Leads</button>
                  <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground/50" />
                  <span className="truncate font-semibold text-foreground">{selected.name}</span>
                </nav>
                <button
                  onClick={() => setSelectedLead(null)}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium transition-colors hover:bg-accent"
                >
                  <ArrowLeft className="h-4 w-4" /> Back to Leads
                </button>
              </div>
              {/* Record header — avatar + name + account + lifecycle-status
                  pill on the left; a visible action row (Edit · Reassign · Log ·
                  Close · Delete) plus Lead-score / Est.-value tiles on the right.
                  Gates + owner/source moved into the columns below. */}
              {/* Two-line gradient record header — uses the app's gradient-primary +
                  shadow-glow + primary-foreground (same pattern as the Promote CTA).
                  L1: name · company · region + actions. L2: owner/status chips +
                  inline Lead Score / Est. Value. One band, minimal height. */}
              {(() => {
                const terminal = isTerminal(selected);
                const ls = lifecycleNext();
                const stale = computeStale(selected);
                const mqlEditable = !terminal && selected.mqlStatus !== 'approved' && selected.mqlStatus !== 'rejected';
                const mqlReady = selected.mqlStatus === 'approved' || selected.mqlStatus === 'not_applicable';
                const sqlPending = !terminal && selected.sqlStatus === 'pending';
                // "Your Next Action" for the 'qualified' target is gated by
                // TWO different gates owned by TWO different roles (MQL →
                // Marketing/manager, then SQL → owner/manager) — the generic
                // ls.title/ls.desc ("Qualify this lead") is only honest when
                // THIS viewer can actually clear whichever gate is currently
                // blocking. Compute once here so the card, its CTA button,
                // and What You Can Do all tell the same story:
                //   • blocking gate is MQL, viewer CAN approve MQL   → their
                //     own actionable task, with a CTA that opens Approve MQL.
                //   • blocking gate is MQL, viewer CANNOT           → honest
                //     "Awaiting MQL Approval", no CTA.
                //   • blocking gate is SQL (MQL already clear), viewer CAN
                //     approve SQL → their own actionable task, with a CTA
                //     that opens Approve SQL (the generic advance-lifecycle
                //     path below calls change_status, which rejects
                //     'qualified' outright — sql_approve owns that transition).
                //   • blocking gate is SQL, viewer CANNOT            → honest
                //     "Awaiting SQL Approval", no CTA.
                let qualifyAction: {
                  task: string; desc: string;
                  cta: { label: string; icon: LucideIcon; onClick: () => void } | null;
                  secondaryCta?: { label: string; icon: LucideIcon; onClick: () => void; loading?: boolean };
                  // The decision is a FORK, not a single button: whoever can
                  // approve a gate can decline it, and making them hunt for the
                  // other half in What You Can Do implies approval is the
                  // expected answer. Destructive styling, never the default.
                  rejectCta?: { label: string; icon: LucideIcon; onClick: () => void };
                  // Was a hardcoded line in the render that read "Clears the
                  // marketing gate — SQL approval is the step after that" under
                  // EVERY branch, including Approve SQL, where it described the
                  // wrong gate entirely. Each branch now carries its own.
                  note?: string;
                } | null = null;
                if (ls?.target === 'qualified') {
                  // Qualifying requires MQL genuinely APPROVED. `mqlReady` also
                  // counts NOT_APPLICABLE, which is right for the SQL ORDERING
                  // guard (sql_approve accepts a waiver) but wrong here: since
                  // 2026-08-13 a waived MQL does not qualify a lead, so keying
                  // this branch off mqlReady offered "Approve SQL" on a lead
                  // whose SQL was already approved and whose real outstanding
                  // gate was the MQL one.
                  const mqlApprovedForQualify = selected.mqlStatus === 'approved';
                  const sqlAlreadyApproved = selected.sqlStatus === 'approved';
                  if (!mqlApprovedForQualify) {
                    qualifyAction = canSeeMql && mqlEditable
                      ? {
                          task: 'Approve MQL',
                          desc: sqlAlreadyApproved
                            ? 'Sales has already signed off — marketing approval is the only gate left before this lead is qualified.'
                            : 'Marketing sign-off is needed before this lead can move to SQL qualification.',
                          cta: { label: 'Approve MQL', icon: ShieldCheck, onClick: handleMqlApprove },
                          // Surfaced right beside the decision itself — the same
                          // gate as the "Score with AI" row in What You Can Do,
                          // just where a reviewer actually needs it: BEFORE they
                          // decide, not in a list they have to already know to check.
                          secondaryCta: {
                            label: scoringWithAi ? 'Scoring…' : 'Score with AI',
                            icon: Sparkles,
                            onClick: handleScoreWithAi,
                            loading: scoringWithAi,
                          },
                          rejectCta: { label: 'Reject MQL', icon: ShieldX, onClick: handleMqlReject },
                          note: sqlAlreadyApproved
                            ? 'Approving qualifies this lead. Rejecting closes it as Disqualified.'
                            : 'Approving clears the marketing gate — SQL approval is the step after that. Rejecting closes the lead as Disqualified.',
                        }
                      : {
                          task: 'Awaiting MQL Approval',
                          desc: 'Marketing needs to approve MQL before this lead can be sales-qualified.',
                          cta: null,
                        };
                  } else if (sqlAlreadyApproved) {
                    // Both gates decided and the stage still says otherwise —
                    // only reachable on data that predates the rule. Say so
                    // rather than offering a button that changes nothing.
                    qualifyAction = {
                      task: 'Qualification complete',
                      desc: 'Both gates are approved. Re-approve either gate to move the stage to Qualified.',
                      cta: null,
                    };
                  } else if (!canActSql) {
                    qualifyAction = {
                      task: 'Awaiting SQL Approval',
                      desc: `${selected.ownerName ?? selected.assignedTo ?? 'The lead owner'} or a sales manager needs to approve SQL to qualify this lead.`,
                      cta: null,
                    };
                  } else {
                    // MQL is clear and THIS viewer can act on SQL — the case
                    // the old comment above assumed "falls through fine" to
                    // the generic advance-lifecycle button below. It doesn't:
                    // that button calls change_status('qualified'), and the
                    // backend flatly rejects 'qualified' as a change_status
                    // target (it's sql_approve's job) — so a sales manager
                    // clicking "Mark as qualified" here always 400'd. This is
                    // their actual actionable task; give it the real CTA.
                    qualifyAction = {
                      task: 'Approve SQL',
                      desc: 'Sales qualification sign-off is needed to move this lead into the pipeline.',
                      cta: { label: 'Approve SQL', icon: ShieldCheck, onClick: handleSqlApprove },
                      // Same fork as MQL — one design for both gates, so the
                      // panel does not read as approve-only for one of them.
                      rejectCta: { label: 'Reject SQL', icon: ShieldX, onClick: handleSqlReject },
                      note: 'Approving qualifies this lead for the pipeline. Rejecting closes it as Disqualified.',
                    };
                  }
                }

                // Lead Process & Ownership — badge (status text/tone) per gate,
                // computed straight from the same fields the old Gates/BANT
                // cards read (no new state, no fabricated status).
                const mqlBadge = selected.mqlStatus === 'approved' ? { label: 'Approved', tone: 'success' as const }
                  : selected.mqlStatus === 'rejected' ? { label: 'Rejected', tone: 'destructive' as const }
                  : selected.mqlStatus === 'not_applicable' ? { label: 'Not applicable', tone: 'muted' as const }
                  : selected.mqlStatus === 'agent_recommended' ? { label: 'In Progress', tone: 'info' as const }
                  : { label: 'Pending', tone: 'warning' as const };
                const sqlBadge = selected.sqlStatus === 'approved' ? { label: 'Approved', tone: 'success' as const }
                  : selected.sqlStatus === 'rejected' ? { label: 'Rejected', tone: 'destructive' as const }
                  : { label: 'Pending', tone: 'warning' as const };
                const bantBadge = requiredBantMet ? { label: 'Approved', tone: 'success' as const }
                  : bantTicked > 0 ? { label: 'In Progress', tone: 'info' as const }
                  : { label: 'Pending', tone: 'warning' as const };
                const BADGE_TONE: Record<string, string> = {
                  success: 'bg-success/10 text-success', destructive: 'bg-destructive/10 text-destructive',
                  info: 'bg-info/10 text-info', warning: 'bg-warning/10 text-warning', muted: 'bg-muted text-muted-foreground',
                };
                // Sequence dot: the first gate that hasn't been decided is the
                // CURRENT step; ones after it are queued; ones before are done.
                // Computed, not hand-set — this card is a read-out, not a control.
                //
                // "Not applicable" is DECIDED but NOT approved, and it used to
                // render the same green tick as an approval — a waived gate
                // reading as marketing sign-off. It now has its own neutral dot:
                // it never claims completion, and it never claims to be the step
                // anyone is waiting on either, so the next undecided gate becomes
                // current. Only an Approved gate shows the tick (org rule
                // 2026-08-13: the panel's completed status applies only where the
                // approval was actually given).
                const DECIDED = new Set(['Approved', 'Rejected', 'Not applicable']);
                let currentAssigned = false;
                // Who decided each gate and when (migration 0059), shown on the
                // row it belongs to — this panel is the only place the page
                // states it now. Empty parts are dropped rather than rendered as
                // "—": for leads approved before 0059 these columns are NULL,
                // and a governance field must admit the gap, not invent a name.
                // Date only (no time) to keep the row on one line; audit_logs
                // holds the exact timestamp.
                const decidedBy = (by?: string | null, at?: string | null, score?: number | null) =>
                  [score != null ? `Score ${score}` : null, by || null, at ? formatDate(at) : null]
                    .filter(Boolean).join(' · ');
                const ownershipRows = [
                  { key: 'mql', owner: 'Marketing', task: 'MQL Approval', badge: mqlBadge,
                    detail: decidedBy(selected.mqlApprovedBy, selected.mqlApprovedAt, selected.score) },
                  { key: 'sql', owner: 'Sales Manager', task: 'SQL Approval', badge: sqlBadge,
                    // SQL carries no score — it is a yes/no decision by design.
                    detail: decidedBy(selected.sqlApprovedBy, selected.sqlApprovedAt) },
                  { key: 'bant', owner: 'Sales Manager', task: 'Qualification Checklist (BANT)', badge: bantBadge,
                    detail: bantTicked > 0 ? `${bantTicked} of ${bantTotal} ticked` : '' },
                ].map((row) => {
                  const decided = DECIDED.has(row.badge.label);
                  const dot: 'done' | 'current' | 'future' | 'na' =
                    row.badge.label === 'Not applicable' ? 'na'
                      : decided ? 'done'
                      : currentAssigned ? 'future' : 'current';
                  if (!decided) currentAssigned = true;
                  return { ...row, dot };
                });

                // What You Can Do — the ONE action list for every role. Each
                // row is its own permission check (the same flags the old
                // Gates/BANT/header actions used) — a row simply doesn't
                // exist for an action this viewer can't take on this lead.
                // Every onClick reuses an EXISTING handler/modal — no new
                // mutation logic, only where the trigger lives moved.
                type ActionRow = { key: string; icon: LucideIcon; title: string; desc: string; onClick: () => void; tone?: 'destructive' };
                const actionRows: ActionRow[] = [];
                // ctaKind 'contact' covers TWO different targets that route
                // through two different backend methods with two different
                // gates: attempting_contact/engaged → change_status (open to
                // any lead-write role, canAdvanceLifecycle); qualified →
                // handleSqlApprove under a "Qualify this lead" label (owner-
                // or-manager-plus AND MQL-ready, same as the SQL action row
                // and the stepper's Qualified step). Must match both other
                // call sites or this row shows an action that can only 409.
                const contactRowAllowed = ls?.ctaKind === 'contact'
                  && (ls.target === 'qualified' ? (canActSql && mqlReady) : canAdvanceLifecycle);
                if (contactRowAllowed && ls) {
                  actionRows.push({ key: 'contact', icon: Phone, title: ls.title, desc: ls.desc, onClick: () => advanceLifecycle(ls.target) });
                }
                // Log Activity + Upload Documents are NOT owner-locked in the
                // backend (ActivityService.create has no role/ownership gate
                // at all beyond lead visibility; DocumentService checks only
                // LEAD_WRITE_ROLES) — unconditional is correct here.
                actionRows.push({ key: 'log', icon: MessageSquarePlus, title: 'Log Activity', desc: 'Record calls, emails, meetings, or notes.', onClick: () => openLogActivityModal() });
                actionRows.push({
                  key: 'docs', icon: Upload, title: 'Upload Documents', desc: 'Share relevant documents with your team.',
                  onClick: () => {
                    // Scroll the Documents card into view AND open its file
                    // picker directly — the picker flows straight into the
                    // existing category+tags UploadDialog on selection, so
                    // this is a shortcut into that flow, not a second one.
                    document.getElementById('lead-documents-card')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    attachmentPanelRef.current?.openUploadPicker();
                  },
                });
                // LeadService.update is owner-locked too (owner or
                // sales_manager+) — canEditLead.
                if (!terminal && canEditLead) {
                  actionRows.push({ key: 'edit', icon: Pencil, title: 'Update Lead Information', desc: 'Edit lead details and keep information up to date.', onClick: () => setShowEditModal(true) });
                }
                // Re-open: the one action a CLOSED lead still offers. Shown only
                // for disqualified leads and only to manager+, so it never
                // appears as a row that is guaranteed to 403 or 409.
                if (selected.status === 'disqualified' && isManagerPlus(user?.role)) {
                  actionRows.push({
                    key: 'reopen',
                    icon: ArrowUpRight,
                    title: 'Re-open Lead',
                    desc: 'Undo the closure — returns the lead to its previous stage and back into the active pipeline.',
                    onClick: () => setShowReopenModal(true),
                  });
                }
                if (canSeeMql && mqlEditable) {
                  actionRows.push({ key: 'mql-approve', icon: ShieldCheck, title: 'Approve MQL', desc: 'Marketing sign-off — clears the lead for sales qualification.', onClick: handleMqlApprove });
                  actionRows.push({ key: 'mql-reject', icon: ShieldX, title: 'Reject MQL', desc: 'Marketing declines the lead — this closes it as Disqualified.', onClick: handleMqlReject, tone: 'destructive' });
                  actionRows.push({ key: 'mql-ai', icon: Sparkles, title: 'Score with AI', desc: 'Ask the MQL agent for an advisory score + recommendation.', onClick: handleScoreWithAi });
                }
                if (canActSql && sqlPending) {
                  // Approve SQL is backend-blocked until MQL clears (V&R
                  // §7.2/§8.4 ordering) — a Sales Rep has no MQL access, so
                  // showing this row before then is an action that can only
                  // fail. Hide it rather than show a row that 409s. Reject
                  // SQL has no such prerequisite, so it stays available.
                  if (mqlReady) {
                    actionRows.push({ key: 'sql-approve', icon: ShieldCheck, title: 'Approve SQL', desc: 'Sales qualification sign-off.', onClick: handleSqlApprove });
                  }
                  actionRows.push({ key: 'sql-reject', icon: ShieldX, title: 'Reject SQL', desc: 'Sales declines the lead — this closes it as Disqualified.', onClick: handleSqlReject, tone: 'destructive' });
                }
                if (ls?.ctaKind === 'promote') {
                  actionRows.push({ key: 'promote', icon: CheckCircle2, title: ls.ctaLabel, desc: ls.desc, onClick: () => advanceLifecycle(ls.target) });
                }
                // Reassign is deliberately NOT listed here (2026-08-25). This
                // panel is the lead's NEXT STEPS — contact it, approve MQL,
                // qualify it — and reassignment is an administrative correction,
                // not a step toward qualifying, so it was competing with real
                // next actions for the reader's attention.
                // It now lives in the two places it belongs: the Owner field
                // itself (where someone looks to change it) and the ⋯ overflow
                // menu next to Close lead (where record admin actions live).
                if (canCloseLead && !terminal) {
                  actionRows.push({ key: 'close', icon: ArchiveX, title: 'Close Lead', desc: 'Close without conversion — disqualifies the lead.', onClick: () => openCloseModal(), tone: 'destructive' });
                }

                return (
                <>
                {/* 1. Compact Lead Header */}
                <div className="rounded-xl border border-border bg-card p-4 shadow-card">
                  {/* items-START — same reasoning as the Deal header: the
                      identity block runs four lines (name · account/region ·
                      pills · Account/Contact/Created), so centring parked the
                      action row halfway down the card instead of on the name's
                      line. */}
                  <div className="flex flex-wrap items-start justify-between gap-4 sm:flex-nowrap">
                    <div className="flex min-w-0 items-center gap-3.5">
                      <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-primary text-base font-bold text-primary-foreground">
                        {selected.name.trim().charAt(0).toUpperCase() || '?'}
                      </div>
                      <div className="min-w-0">
                        <h2 title={selected.name} className="min-w-0 break-words text-lg font-bold leading-tight tracking-tight text-foreground">{selected.name}</h2>
                        <p className="mt-0.5 truncate text-sm text-muted-foreground">
                          {selected.accountId ? (
                            <Link to={`/accounts?account_id=${selected.accountId}`} className="text-foreground hover:underline" title={`Open ${selected.company}`}>
                              {selected.company}
                            </Link>
                          ) : selected.company}
                          {(selected.regionName ?? selected.region) && (<> · {selected.regionName ?? selected.region}</>)}
                        </p>
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                          <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-bold ${statusCfgFor(selected.status).pillClass}`} title="Current lifecycle status">
                            {statusCfgFor(selected.status).label}
                          </span>
                          <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-muted/50 px-2.5 py-0.5 text-xs font-semibold text-foreground">
                            <span className="max-w-[150px] truncate">{selected.ownerName ?? selected.assignedTo}</span>
                          </span>
                          {stale && (
                            <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-semibold ${stale.level === 'escalate' ? 'border-destructive/40 bg-destructive/10 text-destructive' : 'border-warning/40 bg-warning/10 text-warning'}`}>
                              <Clock className="h-3 w-3" /> {stale.level === 'escalate' ? `Stale ${stale.days}d — escalate` : `Stale ${stale.days}d`}
                            </span>
                          )}
                        </div>
                        {/* Account + Primary contact at a glance — the same
                            fields Lead Details shows, surfaced here too so
                            they're visible without opening that card. Read-
                            only here; editing stays in Lead Details (rule 12
                            — one canonical place to edit each field). */}
                        <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-0.5 text-xs">
                          <span className="inline-flex items-center gap-1.5">
                            <span className="font-semibold uppercase tracking-wide text-muted-foreground/70">Account</span>
                            {selected.accountId ? (
                              <Link to={`/accounts?account_id=${selected.accountId}`} className="truncate text-foreground hover:underline" title={`Open ${selected.accountName ?? selected.company}`}>
                                {selected.accountName ?? selected.company}
                              </Link>
                            ) : (
                              <span className="truncate text-foreground">{selected.company && selected.company !== '—' ? selected.company : '—'}</span>
                            )}
                          </span>
                          <span className="inline-flex items-center gap-1.5">
                            <span className="font-semibold uppercase tracking-wide text-muted-foreground/70">Primary contact</span>
                            <span className="truncate text-foreground">{selected.primaryContactName ?? '—'}</span>
                          </span>
                          {/* When the lead arrived — a third fact in the row
                              that already carries Account and Primary contact,
                              rather than wedged among the action buttons where
                              it crowded them and matched nothing. Same label
                              treatment as its neighbours; the row already wraps,
                              so a narrow viewport drops it to the next line
                              instead of pushing a control off-screen. Full
                              timestamp on hover. */}
                          {selected.createdAt && (
                            <span
                              className="inline-flex items-center gap-1.5"
                              title={`Created ${formatDateTime(selected.createdAt)}`}
                            >
                              <span className="font-semibold uppercase tracking-wide text-muted-foreground/70">Created</span>
                              <span className="whitespace-nowrap text-foreground">{formatDate(selected.createdAt)}</span>
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-2.5">
                      <div className="flex items-center gap-2">
                        <BriefButton kind="leads" id={selected.id} />
                        <BookmarkToggle entityType="lead" entityId={selected.id} label={selected.name} className="rounded-lg border-border bg-card text-warning hover:bg-accent" />
                        {!terminal && (
                          <>
                            {canEditLead && (
                              <button onClick={() => setShowEditModal(true)}
                                className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent">
                                <Pencil className="h-3.5 w-3.5" /> Edit
                              </button>
                            )}
                            <button onClick={() => openLogActivityModal()}
                              className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent">
                              <MessageSquarePlus className="h-3.5 w-3.5" /> Log Activity
                            </button>
                            {(canSeeReassign || canCloseLead || isAdmin) && (
                              <DropdownMenu>
                                <DropdownMenuTrigger asChild>
                                  <button aria-label="More actions" title="More actions"
                                    className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-card text-muted-foreground transition-colors hover:bg-accent hover:text-foreground">
                                    <MoreHorizontal className="h-4 w-4" />
                                  </button>
                                </DropdownMenuTrigger>
                                <DropdownMenuContent align="end">
                                  {canSeeReassign && (
                                    <DropdownMenuItem onClick={() => openReassignModal()}>
                                      <UserPlus2 className="mr-2 h-3.5 w-3.5" /> Reassign
                                    </DropdownMenuItem>
                                  )}
                                  {canCloseLead && (
                                    <DropdownMenuItem onClick={() => openCloseModal()}>
                                      <ArchiveX className="mr-2 h-3.5 w-3.5" /> Close lead
                                    </DropdownMenuItem>
                                  )}
                                  {isAdmin && (
                                    <DropdownMenuItem onClick={() => handleDeleteLead()} className="text-destructive focus:text-destructive">
                                      <Trash2 className="mr-2 h-3.5 w-3.5" /> Delete
                                    </DropdownMenuItem>
                                  )}
                                </DropdownMenuContent>
                              </DropdownMenu>
                            )}
                          </>
                        )}
                      </div>
                      <div className="flex items-stretch gap-2">
                        {/* Lead score — tinted stat chip so the two numbers that
                            matter most on this lead (score, value) read at a
                            glance instead of blending into small header text. */}
                        <div className="flex flex-col items-center justify-center rounded-lg bg-primary/10 px-3 py-1.5">
                          <span className="text-[10px] font-bold uppercase tracking-wide text-primary/70">Score</span>
                          {inlineEdit === 'score' ? (
                            <span className="mt-0.5 flex items-center gap-1">
                              <input type="number" min={0} max={100} autoFocus value={scoreDraft} disabled={inlineSaving}
                                onChange={(e) => setScoreDraft(e.target.value)}
                                onKeyDown={(e) => { if (e.key === 'Enter') saveScore(Number(scoreDraft)); if (e.key === 'Escape') setInlineEdit(null); }}
                                {...inlineGuard.mark('score')}
                                className={cn('w-14 rounded-md border border-input bg-background px-1.5 py-0.5 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring',
                                              inlineGuard.bad('score'))} />
                              <button onClick={() => saveScore(Number(scoreDraft))} disabled={inlineSaving} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Save"><CheckCircle2 className="h-4 w-4" /></button>
                              <button onClick={() => setInlineEdit(null)} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Cancel"><X className="h-4 w-4" /></button>
                            </span>
                          ) : !terminal && canEditMqlScore ? (
                            <button type="button" title="Click to set the MQL score"
                              onClick={() => { setScoreDraft(selected.score !== null ? String(selected.score) : ''); setInlineEdit('score'); }}
                              className="text-base font-bold leading-tight tabular-nums text-primary hover:underline">
                              {selected.score !== null ? <>{selected.score}<span className="text-xs font-medium text-primary/70">/100</span></> : '+ Set'}
                            </button>
                          ) : (
                            <span className="text-base font-bold leading-tight tabular-nums text-primary">{selected.score !== null ? `${selected.score}/100` : 'Not scored'}</span>
                          )}
                        </div>
                        {/* Est. value */}
                        <div className="flex flex-col items-center justify-center rounded-lg bg-success/10 px-3 py-1.5">
                          <span className="text-[10px] font-bold uppercase tracking-wide text-success/80">Value</span>
                          {inlineEdit === 'value' ? (
                            <span className="mt-0.5 flex items-center gap-1">
                              <input type="number" min={0} autoFocus value={valueDraft} disabled={inlineSaving}
                                aria-label="Estimated value"
                                onChange={(e) => setValueDraft(e.target.value)}
                                onKeyDown={(e) => { if (e.key === 'Enter') patchLeadField({ estimated_value: valueDraft.trim() ? Number(valueDraft) : 0, currency: valueCurrencyDraft }); if (e.key === 'Escape') setInlineEdit(null); }}
                                {...valueGuard.mark('value')}
                                className={cn('w-24 rounded-md border border-input bg-background px-1.5 py-0.5 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring',
                                              valueGuard.bad('value'))} />
                              <input value={valueCurrencyDraft} maxLength={3} disabled={inlineSaving}
                                list="leads-currency-suggestions"
                                onChange={(e) => setValueCurrencyDraft(e.target.value.toUpperCase())}
                                className="w-16 rounded-md border border-input bg-background px-1.5 py-0.5 text-sm font-mono uppercase text-foreground outline-none focus:ring-2 focus:ring-ring" />
                              <button onClick={() => patchLeadField({ estimated_value: valueDraft.trim() ? Number(valueDraft) : 0, currency: valueCurrencyDraft })} disabled={inlineSaving} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Save"><CheckCircle2 className="h-4 w-4" /></button>
                              <button onClick={() => setInlineEdit(null)} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Cancel"><X className="h-4 w-4" /></button>
                            </span>
                          ) : !terminal ? (
                            <button type="button" title="Click to edit"
                              onClick={() => { setValueDraft(selected.value ? String(selected.value) : ''); setValueCurrencyDraft(selected.currency ?? 'USD'); setInlineEdit('value'); }}
                              className="text-base font-bold leading-tight tabular-nums text-success hover:underline">
                              {selected.value > 0 ? formatCurrency(selected.value, (selected.currency ?? 'USD') as Currency) : '+ Add'}
                            </button>
                          ) : (
                            <span className="text-base font-bold leading-tight tabular-nums text-success">{formatCurrency(selected.value, (selected.currency ?? 'USD') as Currency)}</span>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Row: 2. Lead Lifecycle | 3. Your Next Action — one equal-height grid row */}
                <div className="grid gap-2.5 lg:grid-cols-2 lg:items-stretch">

                {/* Lifecycle stepper — the SINGLE progress control: click a stage
                    to advance. Early stages move directly; Qualified routes through
                    the SQL gate; Converted through Promote. Replaces the separate
                    status dropdown (one obvious way to move a lead). */}
                {(() => {
                  const steps = [
                    { key: 'new', label: 'New' },
                    { key: 'attempting_contact', label: 'Contacted' },
                    { key: 'engaged', label: 'Engaged' },
                    { key: 'qualified', label: 'Qualified' },
                    { key: 'converted', label: 'Converted' },
                  ] as const;
                  const isDisq = selected.status === 'disqualified';
                  const curIdx = isDisq ? -1 : steps.findIndex((s) => s.key === selected.status);
                  // Stepper and Your Next Action share ONE advance path (rule 12).
                  const onStep = (key: typeof steps[number]['key']) => advanceLifecycle(key as LeadStatus);
                  return (
                    <div className="flex h-full flex-col rounded-xl border border-border bg-card px-4 py-3 shadow-card">
                      <div className="mb-2 flex items-center justify-between">
                        <p className="text-xs font-semibold uppercase tracking-wider text-primary">Lead Lifecycle</p>
                        {!terminal && <span className="text-xs italic text-muted-foreground">click a stage to advance</span>}
                      </div>
                      {/* flex-1 + justify-center: the card stretches to match
                          Your Next Action's height (equal-height row), and the
                          step row centers in whatever space is left over
                          instead of sitting pinned under the header. */}
                      <div className="flex flex-1 items-center">
                        <div className="flex w-full items-start">
                        {steps.map((s, i) => {
                          const done = curIdx > i;
                          const active = curIdx === i;
                          // Forward, one stage at a time — advanceLifecycle has
                          // no logic for skipping ahead (New straight to
                          // Qualified would try to SQL-approve a lead that was
                          // never even contacted), so only the very next stage
                          // is ever clickable. The "Qualified" step IS the
                          // SQL-approve action under a different label
                          // (advanceLifecycle routes it through
                          // handleSqlApprove) — same ownership gate as the SQL
                          // action row, PLUS the same MQL-first ordering (a
                          // click that can only 409 shouldn't be clickable).
                          // "Contacted"/"Engaged" route through change_status,
                          // which is open to any lead-write role regardless of
                          // ownership (canAdvanceLifecycle).
                          const usesChangeStatus = s.key === 'attempting_contact' || s.key === 'engaged';
                          const clickable = !terminal && i === curIdx + 1
                            && (s.key !== 'qualified' || (canActSql && mqlReady))
                            && (!usesChangeStatus || canAdvanceLifecycle);
                          return (
                            <div key={s.key} className={`flex items-center ${i < steps.length - 1 ? 'flex-1' : ''}`}>
                              <button
                                type="button"
                                disabled={!clickable}
                                onClick={() => onStep(s.key)}
                                title={clickable ? `Move to ${s.label}` : undefined}
                                className={`group flex flex-col items-center gap-1 ${clickable ? 'cursor-pointer' : 'cursor-default'}`}
                              >
                                <div className={`flex h-8 w-8 items-center justify-center rounded-full text-xs font-bold transition ${
                                  active ? 'bg-primary text-primary-foreground ring-2 ring-primary/25 ring-offset-1 ring-offset-card'
                                  : done ? 'bg-primary text-primary-foreground'
                                  : `border border-border bg-muted text-muted-foreground ${clickable ? 'group-hover:bg-primary/20 group-hover:text-primary' : ''}`
                                }`}>
                                  {done ? <Check className="h-4 w-4" /> : i + 1}
                                </div>
                                <span className={`text-xs ${active ? 'font-semibold text-foreground' : `text-muted-foreground ${clickable ? 'group-hover:text-foreground' : ''}`}`}>{s.label}</span>
                              </button>
                              {i < steps.length - 1 && (
                                <div className={`mx-1 mt-4 h-0.5 flex-1 self-start rounded ${curIdx > i ? 'bg-primary' : 'bg-border'}`} />
                              )}
                            </div>
                          );
                        })}
                        </div>
                      </div>
                      {isDisq && (
                        <p className="mt-2 text-center text-xs font-medium text-destructive">Disqualified — off the active pipeline</p>
                      )}
                    </div>
                  );
                })()}

                {/* Your Next Action — shares the top row with Lead Lifecycle
                    (equal height). Terminal leads render a status card here;
                    converted carries the "Open opportunity" CTA. */}
                {(() => {
                  if (selected.status === 'converted') {
                    return (
                      <div className="flex h-full items-center gap-3.5 rounded-xl border border-border bg-card p-3.5 shadow-card">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                          <CheckCircle2 className="h-5 w-5" />
                        </div>
                        <div className="min-w-0 flex-1">
                          <p className="text-xs font-semibold uppercase tracking-wider text-primary">Your Next Action</p>
                          <p className="mt-1 text-base font-bold tracking-tight text-foreground">Opportunity created</p>
                          <p className="text-sm text-muted-foreground">This lead was promoted and is no longer active.</p>
                        </div>
                        {selected.convertedOpportunityId && (
                          <Link to={`/deals/${selected.convertedOpportunityId}`}
                            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90"
                            title="Open the opportunity this lead became">
                            <ArrowUpRight className="h-4 w-4" /> Open opportunity
                          </Link>
                        )}
                      </div>
                    );
                  }
                  if (selected.status === 'disqualified') {
                    // WHY it closed, read off the gate fields rather than
                    // asserted. This line used to say "Rejected at SQL or closed
                    // without conversion" on every disqualified lead, which was
                    // simply wrong for an MQL rejection — and MQL rejections have
                    // closed leads since 2026-08-13, so the inaccuracy became
                    // common rather than theoretical.
                    const mqlRejected = selected.mqlStatus === 'rejected';
                    const sqlRejected = selected.sqlStatus === 'rejected';
                    const cause = mqlRejected && sqlRejected
                      ? 'Rejected at both the MQL and SQL gates.'
                      : mqlRejected ? 'Rejected at the MQL gate by Marketing.'
                      : sqlRejected ? 'Rejected at the SQL gate by Sales.'
                      : 'Closed without conversion.';
                    const canReopen = isManagerPlus(user?.role);
                    return (
                      <div className="flex h-full items-center gap-3.5 rounded-xl border border-border bg-card p-3.5 shadow-card">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-destructive/10 text-destructive">
                          <XCircle className="h-5 w-5" />
                        </div>
                        <div className="min-w-0 flex-1">
                          <p className="text-xs font-semibold uppercase tracking-wider text-primary">Your Next Action</p>
                          <p className="mt-1 text-base font-bold tracking-tight text-foreground">Lead disqualified</p>
                          <p className="text-sm text-muted-foreground">
                            {cause} Retained for analytics.
                            {/* Say who CAN undo it rather than leaving a closed
                                lead looking like a dead end to a rep. */}
                            {!canReopen && ' A sales manager can re-open it.'}
                          </p>
                        </div>
                        {canReopen && (
                          <button
                            onClick={() => setShowReopenModal(true)}
                            className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90"
                            title="Undo the closure — returns the lead to its previous stage and puts it back in the active pipeline. You will be asked for a reason."
                          >
                            <ArrowUpRight className="h-4 w-4" /> Re-open lead
                          </button>
                        )}
                      </div>
                    );
                  }
                  if (!ls) return null;
                  return (
                    <div className="flex h-full flex-col rounded-xl border border-border bg-card p-3.5 shadow-card">
                      <div className="flex items-start gap-3.5">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                          <Users2 className="h-5 w-5" />
                        </div>
                        <div className="grid min-w-0 flex-1 gap-3 sm:grid-cols-3">
                          <div className="min-w-0">
                            <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Current Stage</p>
                            <p className="mt-0.5 truncate text-sm font-bold text-primary">{statusCfgFor(selected.status).label}</p>
                          </div>
                          <div className="min-w-0">
                            <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Your Task</p>
                            <p className="mt-0.5 text-sm font-bold text-foreground">{qualifyAction?.task ?? ls.title}</p>
                          </div>
                          <div className="min-w-0">
                            <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Recommended Action</p>
                            <p className="mt-0.5 text-sm text-muted-foreground">{qualifyAction?.desc ?? ls.desc}</p>
                          </div>
                        </div>
                      </div>
                      {qualifyAction ? (
                        qualifyAction.cta && (
                          <div className="mt-3 border-t border-border/60 pt-3">
                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                onClick={qualifyAction.cta.onClick}
                                className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3.5 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90"
                                title={qualifyAction.cta.label}
                              >
                                <qualifyAction.cta.icon className="h-4 w-4" />
                                {qualifyAction.cta.label}
                              </button>
                              {qualifyAction.rejectCta && (
                                <button
                                  onClick={qualifyAction.rejectCta.onClick}
                                  className="inline-flex items-center gap-1.5 rounded-md border border-destructive/40 bg-card px-3.5 py-2 text-sm font-semibold text-destructive hover:bg-destructive/10"
                                  title={`${qualifyAction.rejectCta.label} — closes the lead as Disqualified. You will be asked for a reason.`}
                                >
                                  <qualifyAction.rejectCta.icon className="h-4 w-4" />
                                  {qualifyAction.rejectCta.label}
                                </button>
                              )}
                              {qualifyAction.secondaryCta && (
                                <button
                                  onClick={qualifyAction.secondaryCta.onClick}
                                  disabled={qualifyAction.secondaryCta.loading}
                                  className="inline-flex items-center gap-1.5 rounded-md border border-border bg-card px-3.5 py-2 text-sm font-semibold text-foreground hover:bg-accent disabled:cursor-not-allowed disabled:opacity-60"
                                  title="Ask the MQL agent for an advisory score + recommendation before you decide."
                                >
                                  {qualifyAction.secondaryCta.loading
                                    ? <Loader2 className="h-4 w-4 animate-spin" />
                                    : <qualifyAction.secondaryCta.icon className="h-4 w-4" />}
                                  {qualifyAction.secondaryCta.label}
                                </button>
                              )}
                            </div>
                            {qualifyAction.note && (
                              <p className="mt-1.5 text-xs text-muted-foreground">{qualifyAction.note}</p>
                            )}
                          </div>
                        )
                      ) : (
                        /* Normal path: 'contact' targets (attempting_contact/
                           engaged) route through change_status, open to any
                           lead-write role; 'qualified' only reaches here when
                           qualifyAction is null, which means canActSql &&
                           mqlReady already held. */
                        (ls.ctaKind !== 'contact' || canAdvanceLifecycle) && (
                          <div className="mt-3 border-t border-border/60 pt-3">
                            <button
                              onClick={() => advanceLifecycle(ls.target)}
                              className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3.5 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90"
                              title={ls.title}
                            >
                              {ls.ctaKind === 'promote' ? <CheckCircle2 className="h-4 w-4" /> : <MessageSquarePlus className="h-4 w-4" />}
                              {ls.ctaLabel}
                            </button>
                            <p className="mt-1.5 text-xs text-muted-foreground">This will move the lead to the next stage.</p>
                            {ls.ctaKind === 'promote' && bantMissing.length > 0 && (
                              <p className="mt-1 text-xs text-muted-foreground italic">
                                BANT advisory — {bantMissing.length} required item{bantMissing.length === 1 ? '' : 's'} not ticked. Promotion is allowed; consider documenting why.
                              </p>
                            )}
                          </div>
                        )
                      )}
                    </div>
                  );
                })()}
                </div>{/* end row: Lead Lifecycle | Your Next Action */}

                {/* Row: 4. What You Can Do | 5. Lead Details | 6. Lead Process & Ownership */}
                <div className="grid gap-2.5 lg:grid-cols-3 lg:items-stretch">

                {/* What You Can Do — the one role-and-state-filtered action
                    launcher. Every row triggers an EXISTING handler/modal;
                    this only changes where the trigger lives. */}
                <div className="flex h-full flex-col rounded-xl border border-border bg-card p-3.5 shadow-card">
                  <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-primary">What You Can Do</p>
                  <div className="space-y-0.5">
                    {actionRows.length === 0 ? (
                      <p className="rounded-lg border border-dashed border-border p-3 text-center text-xs text-muted-foreground">
                        No actions available on this lead right now.
                      </p>
                    ) : actionRows.map((row) => {
                      const Icon = row.icon;
                      const busy = row.key === 'mql-ai' && scoringWithAi;
                      return (
                        <button
                          key={row.key}
                          type="button"
                          onClick={row.onClick}
                          disabled={busy}
                          className="group flex w-full items-center gap-3 rounded-lg p-2 text-left transition-colors hover:bg-accent disabled:cursor-wait disabled:opacity-60"
                        >
                          <span className={cn('flex h-8 w-8 shrink-0 items-center justify-center rounded-lg',
                            row.tone === 'destructive' ? 'bg-destructive/10 text-destructive' : 'bg-primary/10 text-primary')}>
                            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Icon className="h-4 w-4" />}
                          </span>
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-sm font-semibold text-foreground">{row.title}</span>
                            <span className="block truncate text-xs text-muted-foreground">{row.desc}</span>
                          </span>
                          <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground/50 transition-transform group-hover:translate-x-0.5" />
                        </button>
                      );
                    })}
                  </div>
                </div>

              {/* Lead details — resolved names from the denormalized backend
                  response (Slice B.1). Falls back to the dash when the
                  related row was never set (e.g. lead captured without an
                  account). The inline Edit pencil opens the same dialog
                  as the header's Edit button; Owner has its own Reassign
                  action (separate handoff endpoint) so it's not exposed
                  from the dialog. */}
              <div className="flex h-full flex-col rounded-xl border border-border bg-card p-3.5 shadow-card">
                <div className="mb-2 flex items-center justify-between border-b border-border/60 pb-2">
                  <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-primary">
                    <Building className="h-3 w-3 text-primary" />
                    Lead Details
                  </p>
                  {!terminal && canEditLead && (
                    <button type="button" onClick={() => setShowEditModal(true)}
                      className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground">
                      <Pencil className="h-3 w-3" /> Edit
                    </button>
                  )}
                </div>
                {(() => {
                  // LeadService.update is owner-locked (owner or
                  // sales_manager+) — every field trigger below routes
                  // through it via patchLeadField.
                  const editable = !terminal && canEditLead;
                  // A read-only value row + an inline "click to edit" row that
                  // swaps in the right control. Empty values show "+ Add X".
                  const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
                    <div className="flex items-center justify-between gap-2 min-h-[26px]">
                      <span className="shrink-0 text-muted-foreground">{label}</span>
                      {children}
                    </div>
                  );
                  const editTrigger = (field: 'account' | 'contact' | 'source' | 'region', display: React.ReactNode, empty: boolean, addLabel: string) => (
                    <button
                      type="button"
                      disabled={!editable}
                      onClick={() => editable && setInlineEdit(field)}
                      className={`truncate text-right ${editable ? 'rounded px-1 -mr-1 hover:bg-accent' : ''} ${empty ? 'text-primary font-medium' : ''}`}
                      title={editable ? 'Click to edit' : undefined}
                    >
                      {empty ? (editable ? `+ ${addLabel}` : '—') : display}
                    </button>
                  );
                  return (
                <div className="space-y-1.5 text-xs">
                  {/* Account */}
                  <Row label="Account">
                    {inlineEdit === 'account' ? (
                      <div className="flex-1 pl-2">
                        <AccountPicker value={selected.accountId ?? ''}
                          reloadKey={accountPickerReloadKey}
                          onChange={(id, opt) => {
                            // REGION FOLLOWS THE ACCOUNT here too (org,
                            // 2026-08-25), matching lead CREATE and Opportunity
                            // Quick Create. A lead in a different region from
                            // its own account is an Iron Rule 4 mismatch: the
                            // two become visible to different people.
                            //
                            // This panel PATCHES on select — there is no Save
                            // to review first — so the region rides in the SAME
                            // request rather than a second one. A follow-up
                            // patch would leave a window where the lead sits in
                            // the old region under the new account, and would
                            // write two audit rows for one user action.
                            //
                            // And because it is immediate, it SAYS SO: moving a
                            // live lead between regions changes who can see it,
                            // which is too consequential to do quietly. Only
                            // announced when the region actually changes.
                            const moved = !!opt?.regionId
                              && opt.regionId !== (selected.regionId ?? '');
                            void patchLeadField({
                              account_id: id || null,
                              primary_contact_id: null,
                              // Only ever SET, never clear — same rule as
                              // create. Omitted entirely when there is nothing
                              // to move to, so the PATCH does not touch region.
                              ...(opt?.regionId ? { region_id: opt.regionId } : {}),
                            }).then((ok) => {
                              if (ok && moved) {
                                toast.info(
                                  `Region moved to ${opt?.hint ?? 'the account’s region'} to match the account.`,
                                  { description: 'This changes who can see this lead. Edit Region to override.' },
                                );
                              }
                            });
                          }}
                          onAddNew={() => { setAccountCreateFor('inline-edit'); setShowNewAccountModal(true); }} />
                        <button onClick={() => setInlineEdit(null)} className="mt-1 text-xs text-muted-foreground hover:underline">Cancel</button>
                      </div>
                    ) : editTrigger('account', selected.accountName ?? selected.company, !selected.accountName, 'Add account')}
                  </Row>
                  {/* Primary contact */}
                  <Row label="Primary contact">
                    {inlineEdit === 'contact' ? (
                      <div className="flex-1 pl-2">
                        <ContactPicker accountId={selected.accountId ?? null} value={selected.primaryContactId ?? ''}
                          reloadKey={inlineContactReloadKey}
                          onChange={(id) => patchLeadField({ primary_contact_id: id || null })}
                          onAddNew={selected.accountId ? () => setInlineNewContact(true) : undefined} />
                        <button onClick={() => setInlineEdit(null)} className="mt-1 text-xs text-muted-foreground hover:underline">Cancel</button>
                      </div>
                    ) : editTrigger('contact', selected.primaryContactName, !selected.primaryContactName, 'Add contact')}
                  </Row>
                  {/* Owner is reassignable FROM THE FIELD ITSELF (UAT
                      2026-08-25). The Reassign action already existed, but only
                      in the ⋯ dropdown and the action list — so someone looking
                      at the Owner row saw read-only text and concluded it could
                      not be changed. Those entry points stay; this adds the one
                      people actually look for.
                      Not an `editTrigger` like Account/Contact/Region: those
                      PATCH the lead, while reassignment is a separate governed
                      endpoint (manager+, its own audit row) — hence the shared
                      modal rather than the inline editor. */}
                  <Row label="Owner">
                    {canSeeReassign && !terminal ? (
                      <button
                        type="button"
                        onClick={() => openReassignModal()}
                        data-testid="lead-reassign-owner"
                        title="Click to reassign"
                        className="flex min-w-0 items-center gap-1 rounded px-1 -mr-1 text-right hover:bg-accent"
                      >
                        <span className="truncate">{selected.ownerName ?? selected.assignedTo}</span>
                        <UserPlus2 className="h-3 w-3 shrink-0 text-muted-foreground" />
                      </button>
                    ) : (
                      <span
                        className="truncate"
                        // A converted/disqualified lead keeps its owner — say so
                        // on hover rather than leaving a silently inert field.
                        title={canSeeReassign && terminal
                          ? 'A closed lead keeps its owner — it is closed history.'
                          : undefined}
                      >
                        {selected.ownerName ?? selected.assignedTo}
                      </span>
                    )}
                  </Row>
                  <Row label="Region">
                    {inlineEdit === 'region' ? (
                      <div className="flex-1 pl-2">
                        <RegionPicker
                          value={selected.regionId ?? ''}
                          onChange={(id) => { if (id) patchLeadField({ region_id: id }); }}
                          reloadKey={regionPickerReloadKey}
                          onAddNew={canAddRegion(user?.role) ? () => setShowNewRegionModal(true) : undefined}
                        />
                        <button onClick={() => setInlineEdit(null)} className="mt-1 text-xs text-muted-foreground hover:underline">Cancel</button>
                      </div>
                    ) : editTrigger('region', selected.regionName ?? selected.region, false, 'Set region')}
                  </Row>
                  {/* Source */}
                  <Row label="Source">
                    {inlineEdit === 'source' ? (
                      <div className="flex-1 pl-2">
                        <select autoFocus disabled={inlineSaving} defaultValue={selected.source}
                          onChange={(e) => patchLeadField({ source_channel: e.target.value })}
                          className="w-full rounded-md border border-input bg-background px-2 py-1.5 text-sm outline-none focus:ring-2 focus:ring-ring">
                          {sourceDropdownOptions.map((o) => (
                            <option key={o.value} value={o.value}>{o.label}</option>
                          ))}
                        </select>
                        <button onClick={() => setInlineEdit(null)} className="mt-1 text-xs text-muted-foreground hover:underline">Cancel</button>
                      </div>
                    ) : editTrigger('source', (
                      <>
                        {sourceCfgFor(selected.source).label}
                        {selected.subChannel && (
                          <span className="ml-1 rounded bg-secondary px-1.5 py-0.5 text-xs text-muted-foreground">{selected.subChannel}</span>
                        )}
                      </>
                    ), !selected.source, 'Add source')}
                  </Row>
                  {/* When the lead entered the system. Sits next to "First
                      contact" because the two are read together — the gap
                      between them IS the response time, and reading one
                      without the other says nothing. The row is only rendered
                      when the value is real: an empty date rendered as "—"
                      here would be indistinguishable from a lead nobody has
                      dated, and every lead has a created_at. */}
                  {selected.createdAt && (
                    <Row label="Created">
                      <span title={formatDateTime(selected.createdAt)}>
                        {formatDate(selected.createdAt)}
                      </span>
                    </Row>
                  )}
                  {selected.firstContactAt && (
                    <Row label="First contact">
                      <span>{formatDateTime(selected.firstContactAt)}</span>
                    </Row>
                  )}
                  {/* Captured contact (migration 0043) — the person + company
                      as typed at capture, before any Contact/Account row
                      exists. Folded into Lead Details (rather than its own
                      card) so it stays visible without a dedicated section;
                      shown only when the rep actually captured something.
                      On convert this seeds the real Contact + find-or-creates
                      the Account. */}
                  {(() => {
                    const person = [selected.contactFirstName, selected.contactLastName].filter(Boolean).join(' ').trim();
                    const hasCapture = person || selected.email || selected.phone || selected.contactTitle || selected.description;
                    if (!hasCapture) return null;
                    const capturedComplete = !!(selected.contactFirstName && selected.contactLastName && selected.email);
                    return (
                      <>
                        <div className="mt-1 border-t border-border/60 pt-1.5">
                          <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground/70">Captured at intake</p>
                        </div>
                        {person && (
                          <Row label="Name">
                            <span className="truncate">{person}{selected.contactTitle ? <span className="text-muted-foreground"> · {selected.contactTitle}</span> : null}</span>
                          </Row>
                        )}
                        {selected.email && (
                          <Row label="Email">
                            <a href={`mailto:${selected.email}`} className="truncate text-primary hover:underline">{selected.email}</a>
                          </Row>
                        )}
                        {selected.phone && (
                          <Row label="Phone">
                            <span>{selected.phone}</span>
                          </Row>
                        )}
                        {!selected.accountName && selected.company && selected.company !== '—' && (
                          <Row label="Company (typed)">
                            <span className="truncate">{selected.company}</span>
                          </Row>
                        )}
                        {selected.description && (
                          <p className="mt-1 rounded-md bg-muted/40 p-2 text-xs leading-relaxed text-foreground">{selected.description}</p>
                        )}
                        {/* Save to Contacts — materialize the captured person as
                            a REAL Contact on the lead's account + link it. Only
                            when the person is complete, the lead has an
                            account, and it isn't already linked; a net-new
                            lead materializes on convert instead (a Contact
                            needs an account). save_captured_contact is
                            owner-locked ("mirrors update") — the ACTIONABLE
                            button needs canEditLead; the two purely
                            informational branches (already saved / needs an
                            account first) are just facts, not actions, so
                            they stay visible to everyone. */}
                        {!terminal && capturedComplete && (
                          selected.primaryContactId ? (
                            <p className="mt-1 text-xs font-medium text-success">✓ Saved to Contacts</p>
                          ) : !selected.accountId ? (
                            <p className="mt-1 text-xs text-muted-foreground">Becomes a contact when you convert this lead — a contact needs an account.</p>
                          ) : canEditLead ? (
                            <div className="mt-1.5">
                              <button type="button" disabled={inlineSaving} onClick={saveCapturedContact}
                                className="inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary/10 px-2.5 py-1.5 text-xs font-medium text-primary hover:bg-primary/20 disabled:opacity-50">
                                <UserPlus2 className="h-3.5 w-3.5" /> Save to Contacts
                              </button>
                              <p className="mt-1 text-xs text-muted-foreground">
                                Creates {`${selected.contactFirstName} ${selected.contactLastName}`.trim()} as a contact on {selected.accountName ?? 'the account'} and links it here.
                              </p>
                            </div>
                          ) : null
                        )}
                      </>
                    );
                  })()}
                </div>
                  );
                })()}
              </div>

                {/* Lead Process & Ownership — the single source of truth for
                    workflow progress. ALWAYS visible to every role (read-only
                    status, no actions here — those live in What You Can Do
                    above); every badge and dot is computed from the same
                    mqlStatus/sqlStatus/BANT fields the rest of the page reads,
                    never hand-set. */}
                <div className="flex h-full flex-col rounded-xl border border-border bg-card p-3.5 shadow-card">
                  <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-primary">Lead Process &amp; Ownership</p>
                  <div>
                    {ownershipRows.map((row, i) => (
                      <div key={row.key} className="flex gap-3">
                        <div className="flex flex-col items-center">
                          <span className={cn('flex h-6 w-6 shrink-0 items-center justify-center rounded-full',
                            row.dot === 'done' ? (row.badge.tone === 'destructive' ? 'bg-destructive text-white' : 'bg-success text-white')
                            : row.dot === 'current' ? 'border-2 border-primary bg-card'
                            : row.dot === 'na' ? 'border-2 border-dashed border-border bg-card'
                            : 'border-2 border-border bg-card')}>
                            {row.dot === 'done' && (row.badge.tone === 'destructive' ? <X className="h-3.5 w-3.5" /> : <Check className="h-3.5 w-3.5" />)}
                          </span>
                          {i < ownershipRows.length - 1 && (
                            <span className={cn('mt-0.5 w-[3px] flex-1 rounded-full',
                              row.dot === 'done' && row.badge.tone !== 'destructive' ? 'bg-success' : 'bg-border')}
                              style={{ minHeight: '1.75rem' }} />
                          )}
                        </div>
                        <div className="min-w-0 flex-1 pb-4">
                          <p className="text-xs font-semibold text-muted-foreground">Handled by {row.owner}</p>
                          <p className="text-sm font-bold text-foreground">{row.task}</p>
                          {row.detail && (
                            <p className="text-xs text-muted-foreground">{row.detail}</p>
                          )}
                        </div>
                        <span className={cn('h-fit shrink-0 rounded-full px-2 py-0.5 text-xs font-bold uppercase tracking-wide', BADGE_TONE[row.badge.tone])}>
                          {row.badge.label}
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-3 border-t border-border/60 pt-2 text-xs text-muted-foreground">
                    <span className="inline-flex items-center gap-1.5"><span className="flex h-4 w-4 items-center justify-center rounded-full bg-success text-white"><Check className="h-2.5 w-2.5" /></span> Completed</span>
                    <span className="inline-flex items-center gap-1.5"><span className="h-3 w-3 rounded-full border-2 border-primary" /> Current Stage</span>
                    <span className="inline-flex items-center gap-1.5"><span className="h-3 w-3 rounded-full border-2 border-border" /> Pending</span>
                    <span className="inline-flex items-center gap-1.5"><span className="h-3 w-3 rounded-full border-2 border-dashed border-border" /> Not applicable</span>
                  </div>
                </div>
                </div>{/* end row: What You Can Do | Lead Details | Lead Process & Ownership */}

                {/* Qualification Checklist (BANT) — shown as its own card,
                    not tucked behind a modal: important enough to stay
                    visible at all times rather than requiring a click to
                    even see it. Same checkboxes/handleBantToggle as before;
                    only the container changed. Hidden entirely for
                    Marketing Lead (canSeeBant) and for anyone who isn't the
                    owner or a manager (canActBant) — same gate as every
                    other BANT/SQL action on this page. */}
                {canSeeBant && canActBant && (
                  <div className="rounded-xl border border-border bg-card p-3.5 shadow-card">
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-2">
                      <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-primary">
                        <ListChecks className="h-3 w-3 text-primary" /> Qualification Checklist (BANT)
                        <span className="text-xs font-normal normal-case text-muted-foreground/70">advisory</span>
                      </p>
                      <span className={cn('rounded px-1.5 py-0.5 text-xs uppercase tracking-wide',
                        requiredBantMet ? 'bg-success/10 text-success' : bantTicked > 0 ? 'bg-info/10 text-info' : 'bg-muted text-muted-foreground')}>
                        {requiredBantMet ? 'Complete' : `${bantTicked} / ${bantTotal}`}
                      </span>
                    </div>
                    <p className="mb-2 text-xs text-muted-foreground">
                      Ticking these does not itself approve SQL — SQL approval is a separate decision by the lead owner or a sales manager.
                    </p>
                    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
                      {qualificationCriteria.map((criterion) => (
                        <BantCriterionCheck
                          key={criterion.id}
                          criterion={criterion}
                          checked={qualChecks[criterion.id] || false}
                          disabled={terminal}
                          onToggle={handleBantToggle}
                        />
                      ))}
                    </div>
                  </div>
                )}

                {/* AI assist modal — pops up the moment a fresh score lands,
                    since a new AI result is a decision point (accept it, or
                    override with your own), not something to notice by
                    scrolling. Closing it either way leaves `agentScore` set,
                    so the identical read-out stays as the inline card below —
                    nothing disappears, it just stops demanding attention. */}
                {canSeeMql && !terminal && (
                  <Dialog open={aiModalOpen} onOpenChange={(o) => { if (!o) setAiModalOpen(false); }}>
                    <DialogContent className="sm:max-w-md">
                      <DialogHeader>
                        <DialogTitle className="text-lg font-bold flex items-center gap-2">
                          <Sparkles className="h-4 w-4 text-primary" /> AI assist — MQL assessment
                        </DialogTitle>
                      </DialogHeader>
                      {agentScore && (
                        <div className="space-y-3">
                          <div className="grid grid-cols-2 gap-2">
                            <div className="rounded-lg bg-muted/50 p-2">
                              <p className="text-xs uppercase tracking-wide text-muted-foreground">Suggested score</p>
                              <p className="text-base font-bold">{agentScore.mqlScore !== null ? `${agentScore.mqlScore}/100` : '—'}</p>
                            </div>
                            <div className="rounded-lg bg-muted/50 p-2">
                              <p className="text-xs uppercase tracking-wide text-muted-foreground">Recommends</p>
                              <p className="text-xs font-semibold capitalize">{agentScore.recommendedAction.replace(/_/g, ' ')}</p>
                            </div>
                          </div>
                          <p className="text-sm italic text-muted-foreground">"{agentScore.rationale}"</p>
                          <p className="text-xs text-muted-foreground">
                            Advisory — not calibrated to your conversion history. Use the reasoning to inform the MQL decision.
                          </p>
                        </div>
                      )}
                      <div className="mt-4 flex justify-end gap-3">
                        {canEditMqlScore ? (
                          <>
                            <button onClick={handleAddManualScore} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">
                              Add manual score
                            </button>
                            <button onClick={handleUseAgentScore}
                              className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow">
                              Accept score
                            </button>
                          </>
                        ) : (
                          <span className="self-center text-xs text-muted-foreground" title="Only the lead owner or a sales manager can save this score">
                            {selected.ownerName ?? selected.assignedTo ?? 'The lead owner'} or a sales manager can save this
                          </span>
                        )}
                      </div>
                    </DialogContent>
                  </Dialog>
                )}

                {/* AI assist result (AGT-03) — the persistent read-out. Same
                    content as the modal above, kept visible after it closes
                    so the assessment doesn't vanish the moment you act on it
                    or dismiss the popup. */}
                {canSeeMql && !terminal && agentScore && (
                  <div className="rounded-xl border border-primary/30 bg-card dark:bg-primary/5 p-3.5 shadow-card space-y-2">
                    <div className="flex items-center justify-between">
                      <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-primary">
                        <Sparkles className="h-3 w-3" /> AI assist — MQL assessment
                      </p>
                      <button onClick={() => setAgentScore(null)} className="rounded p-0.5 text-muted-foreground hover:bg-accent">
                        <X className="h-3 w-3" />
                      </button>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div className="rounded bg-background/60 p-1.5">
                        <p className="text-xs uppercase tracking-wide text-muted-foreground">Suggested score</p>
                        <p className="text-base font-bold">{agentScore.mqlScore !== null ? `${agentScore.mqlScore}/100` : '—'}</p>
                      </div>
                      <div className="rounded bg-background/60 p-1.5">
                        <p className="text-xs uppercase tracking-wide text-muted-foreground">Recommends</p>
                        <p className="text-xs font-semibold capitalize">{agentScore.recommendedAction.replace(/_/g, ' ')}</p>
                      </div>
                    </div>
                    <div className="relative">
                      <p className={`text-xs italic text-muted-foreground transition-[max-height] duration-200 ${agentScoreExpanded ? 'max-h-none' : 'max-h-[3.6rem] overflow-hidden'}`}>
                        "{agentScore.rationale}"
                      </p>
                      {!agentScoreExpanded && (
                        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-6 bg-gradient-to-t from-primary/5 to-transparent" />
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      <button type="button" onClick={() => setAgentScoreExpanded((e) => !e)} className="text-xs font-medium text-primary hover:underline">
                        {agentScoreExpanded ? 'Show less' : 'Show more'}
                      </button>
                      {/* "Use this score" persists via LeadService.set_mql_score
                          (owner-or-manager-plus, same as the header's inline
                          score editor — canEditMqlScore) — the AI SUGGESTION
                          itself has no such lock, so the card renders fine for
                          anyone with MQL access; only saving it is gated. Was
                          previously ungated here, so clicking on a lead the
                          viewer doesn't own just 403'd quietly. */}
                      {canEditMqlScore ? (
                        <button onClick={handleUseAgentScore} className="ml-auto rounded bg-primary px-2 py-1 text-xs font-medium text-primary-foreground hover:bg-primary/90">
                          Accept score
                        </button>
                      ) : (
                        <span className="ml-auto text-xs text-muted-foreground" title="Only the lead owner or a sales manager can save this score">
                          {selected.ownerName ?? selected.assignedTo ?? 'The lead owner'} or a sales manager can save this
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-muted-foreground">
                      Advisory — not calibrated to your conversion history. Use the reasoning to inform the MQL decision above.
                    </p>
                  </div>
                )}

                {/* Row: 7. Activity Timeline | 8. Documents */}
                <div className="grid gap-2.5 lg:grid-cols-2 lg:items-stretch">
                  {/* Slice C — Activity timeline. Inline list of every activity
                      logged against this lead, newest first. Bumps when a new
                      entry is added via the Log Activity action so the user
                      sees the full chronological history without leaving the
                      panel. The `id` anchor lets calendar deep-links (URL hash
                      `#activity-history`) scroll directly to this block. Same
                      card treatment (+ h-full) as Documents so the two match
                      height in this row instead of the timeline floating
                      border-less on the page background. */}
                  {/* The SHARED RecordHistoryCard — it supplies the card chrome,
                      the #activity-history anchor and a Changes segment (audit
                      history) alongside the activity list. `fill` keeps the
                      h-full height-match with Documents above intact when the
                      two segments have different content lengths. */}
                  <RecordHistoryCard
                    entityType="leads"
                    entityId={selected.id}
                    fill
                    className="p-5"
                    changesRefreshKey={timelineRefreshKey}
                    activity={(
                      <ActivityTimeline
                        leadId={selected.id}
                        refreshKey={timelineRefreshKey}
                        showHeader={false}
                        fill
                      />
                    )}
                  />
                  {/* Same card treatment as every other record section — a bare
                      top-border made this read as loose content floating under
                      the timeline. */}
                  <div id="lead-documents-card" className="scroll-mt-4 flex h-full flex-col rounded-xl border border-border bg-card p-5 shadow-card">
                    <AttachmentPanel ref={attachmentPanelRef} entityType="lead" entityId={selected.id} />
                  </div>
                </div>

                {/* News on the lead's company, under its history; renders only while research is on. */}
                <NewsCard compact kind="leads" recordId={selected.id} />
                </>
                );
              })()}
            </div>
          </motion.div>
        )}
      </div>

      {/* Re-open reason — the shared PromptDialog (rule 12), with `required`:
          the server refuses a blank reason, and a disabled button says so better
          than a round-trip error does. Rendered unguarded because PromptDialog
          keys off its own `open` prop. */}
      <PromptDialog
        open={showReopenModal}
        title="Re-open this lead"
        message="Returns the lead to the stage it held before it was closed and puts it back in the active pipeline. Any rejected gate resets to pending so it can be decided again. Recorded against your name in the audit trail."
        label="Why is this lead being re-opened?"
        placeholder="e.g. rejected in error — the budget was confirmed the next day"
        required
        busy={reopening}
        confirmLabel="Re-open lead"
        onConfirm={(reason) => void submitReopen(reason)}
        onClose={() => setShowReopenModal(false)}
      />

      {/* Import — the shared flow (file -> source -> mapping -> preview ->
          confirm). Same governed backend as Settings -> Bulk Import; this is a
          second entry point where the work actually happens, not a second
          implementation. */}
      <ImportDataModal
        open={showImport}
        onClose={() => setShowImport(false)}
        entityType="lead"
        entityLabel="leads"
        onImported={() => invalidateLeads()}
      />

      {/* MQL Approve Modal — Slice B.2.
          Captures an optional 0..100 score and free-text rationale, both
          flow into the audit log via the existing /mql/approve endpoint. */}
      {showMqlApproveModal && selected && (
      <Dialog open={showMqlApproveModal} onOpenChange={(o) => { if (!o) setShowMqlApproveModal(false); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold flex items-center gap-2">
                  <ShieldCheck className="h-4 w-4 text-success" /> Approve MQL
                </DialogTitle>
              </DialogHeader>
              <div className="space-y-4">
                <p className="text-xs text-muted-foreground">
                  Marks MQL status as <span className="font-medium text-foreground">Approved</span> on
                  <span className="font-medium text-foreground"> {selected.name}</span>. Score is optional but recommended.
                </p>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">
                    MQL Score (0–100)
                  </label>
                  <div className="flex items-center gap-3">
                    <input
                      type="range"
                      min={0} max={100} step={1}
                      value={mqlScoreInput ? Number(mqlScoreInput) : 50}
                      onChange={(e) => setMqlScoreInput(e.target.value)}
                      className="flex-1 accent-primary"
                    />
                    <input
                      type="number" min={0} max={100}
                      value={mqlScoreInput}
                      onChange={(e) => setMqlScoreInput(e.target.value)}
                      placeholder="—"
                      {...mqlGuard.mark('score')}
                      className={cn('h-9 w-20 rounded-md border border-input bg-background px-2 text-right text-sm outline-none focus:ring-2 focus:ring-ring',
                                    mqlGuard.bad('score'))}
                    />
                  </div>
                  <FieldError guard={mqlGuard} field="score" />
                  <p className="mt-1 text-xs text-muted-foreground">
                    Leave blank to approve without a score. AI scoring policy:
                    ≥65 = approve, ≤30 = reject, in-between = needs more signal.
                  </p>
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">
                    Rationale (optional — added to the lead's Activity Timeline)
                  </label>
                  <textarea
                    rows={4}
                    value={mqlRationaleInput}
                    onChange={(e) => setMqlRationaleInput(e.target.value)}
                    placeholder="Strong inbound, decision-maker engaged, fits Pinacca's $250M+ ICP …"
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowMqlApproveModal(false)} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">Cancel</button>
                <button onClick={handleConfirmMqlApprove} disabled={savingMql}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 disabled:cursor-not-allowed">
                  {savingMql ? 'Saving…' : 'Approve MQL'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Edit Lead drawer — the ONE canonical edit implementation
          (LeadsGrid's row-action "Edit details" uses the same component). */}
      <LeadEditDrawer
        open={showEditModal}
        leadId={showEditModal && selected ? selected.id : null}
        onClose={() => setShowEditModal(false)}
        onSaved={(updated) => { upsertLead(updated); setShowEditModal(false); }}
      />

      {/* Reassign Lead — the SHARED modal (CLAUDE.md rule 12). This dialog used
          to be written out here; the Deal Workspace needed the same capability
          (UAT 2026-08-25) and a second copy would have drifted on the refusal
          wording, the role filter and the guard. Extracted to
          components/shared/ReassignOwnerModal and consumed by both.
          The picker also stopped filtering to `role="sales_rep"`: the server
          only requires an owner who can WORK the lead, so that filter made a
          sales manager — who owns leads routinely — unpickable. */}
      {showReassignModal && selected && (
        <ReassignOwnerModal
          open={showReassignModal}
          onClose={() => setShowReassignModal(false)}
          entityLabel="Lead"
          recordName={selected.name || selected.company || null}
          currentOwnerName={selected.ownerName ?? selected.assignedTo ?? null}
          ownerRoles={LEAD_OWNER_ROLES}
          submit={async (newOwnerUserId) => {
            // Same refresh the old inline handler used: fold the server's fresh
            // record back into the list so the panel and grid both update.
            const saved = await LeadsApi.reassign(selected.id, { new_owner_user_id: newOwnerUserId });
            upsertLead(saved);
          }}
          onReassigned={() => { /* upsertLead above already refreshed */ }}
        />
      )}

      {/* Log Activity Modal — Option C companion. Triggers auto-status
          bump via the same /activities path used by Teams ingestion. */}
      {showLogActivityModal && selected && (
        <Dialog open={showLogActivityModal} onOpenChange={(o) => { if (!o) setShowLogActivityModal(false); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold flex items-center gap-2">
                  <MessageSquarePlus className="h-4 w-4 text-primary" /> Log Activity
                </DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Logs an activity against <span className="font-medium text-foreground">{selected.name}</span>.
                  First activity moves the lead to <span className="font-medium text-foreground">{statusCfgFor('attempting_contact').label}</span>;
                  the third moves it to <span className="font-medium text-foreground">{statusCfgFor('engaged').label}</span>.
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Type *</label>
                    <select value={activityType} onChange={(e) => setActivityType(e.target.value as typeof activityType)}
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
                      <option value="call">Call</option>
                      <option value="email">Email</option>
                      <option value="meeting">Meeting</option>
                      <option value="note">Note</option>
                      <option value="task">Task</option>
                      <option value="other">Other</option>
                    </select>
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">When</label>
                    <select value={activityWhen} onChange={(e) => setActivityWhen(e.target.value as WhenPreset)}
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary">
                      <option value="now">Now</option>
                      <option value="1h">In 1 hour</option>
                      <option value="4h">In 4 hours</option>
                      <option value="tomorrow">Tomorrow 9:00 AM</option>
                      <option value="next_week">Next week</option>
                      <option value="custom">Custom date / time…</option>
                    </select>
                  </div>
                </div>
                {activityWhen === 'custom' && (
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Pick date &amp; time *</label>
                    <input
                      type="datetime-local"
                      value={activityCustomAt}
                      onChange={(e) => setActivityCustomAt(e.target.value)}
                      {...activityGuard.mark('customAt')}
                      className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                    activityGuard.bad('customAt'))}
                    />
                    <FieldError guard={activityGuard} field="customAt" />
                  </div>
                )}
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Subject *</label>
                  <input value={activitySubject} onChange={(e) => setActivitySubject(e.target.value)}
                    placeholder="e.g. Discovery call with VP of Eng"
                    {...activityGuard.mark('subject')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                  activityGuard.bad('subject'))} />
                  <FieldError guard={activityGuard} field="subject" />
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Notes (optional)</label>
                  <textarea value={activityBody} onChange={(e) => setActivityBody(e.target.value)}
                    rows={3}
                    placeholder="Key outcomes, next steps, customer concerns…"
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none" />
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowLogActivityModal(false)} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">Cancel</button>
                {/* `loggingActivity` STAYS — that one is in-flight double-submit
                    protection, not a required-field gate. Subject and the
                    custom date refuse through `activityGuard` instead. */}
                <button onClick={handleLogActivity} disabled={loggingActivity}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 disabled:cursor-not-allowed">
                  {loggingActivity
                    ? (activityWhen === 'now' ? 'Logging…' : 'Scheduling…')
                    : (activityWhen === 'now' ? 'Log Activity' : 'Schedule Activity')}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* SQL Approve Modal — replaces the native confirm()/prompt() pair so
          the BANT advisory and rationale capture live in one in-app flow. */}
      {showSqlApproveModal && selected && (
        <Dialog open={showSqlApproveModal} onOpenChange={(o) => { if (!o && !sqlApproving) setShowSqlApproveModal(false); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold flex items-center gap-2">
                  <ShieldCheck className="h-5 w-5 text-success" />
                  Approve SQL
                </DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Marks <span className="font-medium text-foreground">{selected.name}</span> as
                  sales-qualified. Promotion to opportunity becomes available after this.
                </p>
                {/* The three required items are TICKABLE here (org, 2026-08-25).
                    They used to be flat text, which made this box a dead end:
                    an approver who had in fact confirmed budget on the call had
                    to cancel out, find the Qualification Checklist card, tick
                    it, and reopen -- or shrug and take the override. The dialog
                    was already naming exactly what was missing; it just would
                    not let them say so.

                    A tick writes through the SAME `handleBantToggle` as the
                    panel card, so it lands on the lead immediately and every
                    reader recomputes for free: this heading, the BANT badge,
                    the checklist card, the stepper's advisory, the "override
                    reason (required)" label, and the button, which returns to
                    plain "Approve SQL" once nothing is missing. No second write
                    path, no local copy of the state.

                    ALWAYS rendered, not only while something is missing -- a
                    list that erases the row you just ticked cannot be undone
                    from where you ticked it, so a mis-click would have meant
                    approving an override nobody needed. All three stay put;
                    only the tone and the heading move.

                    Gated on `canActBant`, which is the SAME predicate as
                    `canActSql` (both are !marketing_lead && (manager+ ||
                    owner)) -- so in practice everyone who can open this dialog
                    can tick these. Written out rather than assumed, because if
                    those two ever diverge this must show read-only, not a
                    control that 403s. */}
                {canActBant && (
                  <div className={cn('rounded-lg border p-3',
                    bantMissing.length > 0
                      ? 'border-warning/40 bg-card dark:bg-warning/5'
                      : 'border-success/40 bg-card dark:bg-success/5')}>
                    {bantMissing.length > 0 ? (
                      <p className="text-xs font-semibold text-warning flex items-center gap-1.5">
                        <AlertCircle className="h-3.5 w-3.5" />
                        Not fully qualified — {bantMissing.length} required item{bantMissing.length === 1 ? '' : 's'} unconfirmed
                      </p>
                    ) : (
                      <p className="text-xs font-semibold text-success flex items-center gap-1.5">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Required qualification confirmed
                      </p>
                    )}
                    <p className="mt-1 text-xs text-muted-foreground">
                      Tick what you have confirmed — this saves straight to the lead's
                      Qualification Checklist (BANT).
                    </p>
                    <div className="mt-2 grid gap-1.5">
                      {requiredQualificationCriteria.map((criterion) => (
                        <BantCriterionCheck
                          key={criterion.id}
                          criterion={criterion}
                          checked={qualChecks[criterion.id] || false}
                          disabled={sqlApproving}
                          onToggle={handleBantToggle}
                          className="bg-background"
                        />
                      ))}
                    </div>
                    {bantMissing.length > 0 && (
                      <p className="mt-2 text-xs text-muted-foreground italic">
                        You can still approve without ticking them — but then a reason is
                        required, and it is recorded as a qualification override.
                      </p>
                    )}
                  </div>
                )}
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">
                    {bantMissing.length > 0
                      ? <>Override reason <span className="font-normal text-warning">(required)</span></>
                      : <>Rationale <span className="font-normal text-muted-foreground/70">(optional — added to the lead's Activity Timeline)</span></>}
                  </label>
                  <textarea
                    value={sqlApproveRationale}
                    onChange={(e) => setSqlApproveRationale(e.target.value)}
                    rows={4}
                    autoFocus
                    placeholder="What convinced you this is sales-qualified?"
                    {...sqlGuard.mark('rationale')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none', sqlGuard.bad('rationale'))}
                  />
                  <FieldError guard={sqlGuard} field="rationale" />
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowSqlApproveModal(false)} disabled={sqlApproving}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
                  Cancel
                </button>
                <button onClick={submitSqlApprove}
                  disabled={sqlApproving}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 inline-flex items-center gap-1.5">
                  <ShieldCheck className="h-4 w-4" />
                  {sqlApproving ? 'Approving…' : (bantMissing.length > 0 ? 'Approve with override' : 'Approve SQL')}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Inline create-source modal — opened from the Source Channel
          dropdown's "+ Add new source…" sentinel. POSTs to /lead-sources
          (auto-saved in Settings → Lead Sources) and auto-selects the new
          code on the lead being created. Admin-only on the backend. */}
      {showNewSourceModal && (
        <Dialog open={showNewSourceModal} onOpenChange={(o) => { if (!o && !savingSource) cancelNewSourceModal(); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold">Add Source Channel</DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                {/* Deliberately does NOT name "Settings → Lead Sources": /settings
                    is org_admin/super_admin only, and since 2026-08-12 reps,
                    managers, execs, ops and marketing can add a source from here.
                    Pointing the majority of the people who see this dialog at a
                    page they cannot open is a dead reference. What they need to
                    know is the EFFECT — it is shared org-wide, not just this
                    lead — which the sentence below still says. */}
                <p className="text-xs text-muted-foreground">
                  Selects the new source on this lead and makes it available on
                  every Create Lead form across the org.
                </p>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Label *</label>
                  <input value={sourceDraftLabel} onChange={(e) => setSourceDraftLabel(e.target.value)} autoFocus
                    placeholder="e.g. Industry Event 2026"
                    {...sourceGuard.mark('label')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                  sourceGuard.bad('label'))} />
                  <FieldError guard={sourceGuard} field="label" />
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Code *</label>
                  <input value={sourceDraftCode} onChange={(e) => setSourceDraftCode(e.target.value)}
                    placeholder="e.g. event_2026"
                    {...sourceGuard.mark('code')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                  sourceGuard.bad('code'))} />
                  <FieldError guard={sourceGuard} field="code" />
                  <p className="mt-1 text-xs text-muted-foreground">
                    Lowercase letters, digits, underscores. Becomes the stable code stored on every lead using this source.
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={cancelNewSourceModal} disabled={savingSource}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={submitNewSource} disabled={savingSource || !sourceDraftCode.trim() || !sourceDraftLabel.trim()}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
                  {savingSource ? 'Adding…' : 'Add source'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Inline create-sub-channel modal — opened from the Sub-Channel
          datalist's "+ Add new sub-channel…" sentinel option. POSTs to
          /lead-sub-channels (auto-saved in Settings → Lead Sources →
          Sub-Channels) under the current parent channel + auto-fills the
          sub-channel field on the lead being created/edited.
          Admin-only on the backend; the sentinel is only rendered for
          isAdmin so non-admins never see this modal. */}
      {showNewSubChannelModal && (
        <Dialog open={showNewSubChannelModal} onOpenChange={(o) => { if (!o && !savingSubChannel) cancelNewSubChannelModal(); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold">Add Sub-Channel</DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Adds a new sub-channel under{' '}
                  <span className="font-medium text-foreground">
                    {sourceCfgFor(subChannelDraftParent).label}
                  </span>
                  {' '}to <span className="font-medium text-foreground">Settings → Lead Sources → Sub-Channels</span>{' '}
                  and selects it on this lead. Available to every Create Lead form across the org after save.
                </p>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Label *</label>
                  <input value={subChannelDraftLabel} onChange={(e) => setSubChannelDraftLabel(e.target.value)} autoFocus
                    placeholder="e.g. LinkedIn, Google Ads, Webinar"
                    {...subGuard.mark('label')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                  subGuard.bad('label'))} />
                  <FieldError guard={subGuard} field="label" />
                  <p className="mt-1 text-xs text-muted-foreground">
                    This exact string lands on every lead using the sub-channel — pick a clean, consistent label.
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={cancelNewSubChannelModal} disabled={savingSubChannel}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={submitNewSubChannel} disabled={savingSubChannel || !subChannelDraftLabel.trim() || !subChannelDraftParent}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
                  {savingSubChannel ? 'Adding…' : 'Add sub-channel'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Inline create-region modal — the SHARED component (rule 12).
          This page previously hand-rolled the same form with its own, looser
          currency rule (/^[A-Z]{3}$/ against the server's allow-list) and a
          submit button that disabled itself on empty required fields, which
          the rule-12 amendment forbids: a grey button refuses silently and
          never says which field is wrong. */}
      <RegionQuickCreateModal
        open={showNewRegionModal}
        onClose={() => setShowNewRegionModal(false)}
        onCreated={(r) => {
          setNewLead((p) => ({ ...p, regionId: r.id }));
          setSelectedRegionLabel(`${r.name} — ${r.code}`);
          setRegionPickerReloadKey((k) => k + 1);
        }}
      />

      {/* Inline "+ New account" — the SHARED quick-create (CLAUDE.md rule 12).
          Defaults to the lead's region; selects the new account onto the lead. */}
      <AccountQuickCreateModal
        open={showNewAccountModal}
        defaultRegionId={newLead.regionId}
        onClose={() => setShowNewAccountModal(false)}
        onCreated={(acct) => {
          if (accountCreateFor === 'convert') {
            setConvertAccountId(acct.id);
          } else if (accountCreateFor === 'inline-edit') {
            void patchLeadField({ account_id: acct.id, primary_contact_id: null });
          } else {
            setNewLead((p) => ({ ...p, accountId: acct.id, primaryContactId: '' }));
          }
          setAccountPickerReloadKey((k) => k + 1);
          setAccountCreateFor('lead');
        }}
      />

      {/* Promote modal's "+ New offering" — SHARED quick-create (rule 12),
          the same component the Opportunity wizard and deal edit drawer use.
          On success the new offering becomes the primary selection, the
          picker re-fetches, and the page's own list refreshes so the
          "Additional offerings" multi-select sees it too. */}
      <OfferingQuickCreateModal
        open={showNewOfferingModal}
        onClose={() => setShowNewOfferingModal(false)}
        onCreated={(off) => {
          setOfferingPickerReloadKey((k) => k + 1);
          void loadServiceOfferings(off.id);
        }}
      />

      {/* Inline-edit panel's "+ New contact" — SHARED quick-create (rule 12). */}
      <ContactQuickCreateModal
        open={inlineNewContact}
        accountId={selected?.accountId ?? ''}
        onClose={() => setInlineNewContact(false)}
        onCreated={(c) => {
          setInlineContactReloadKey((k) => k + 1);
          void patchLeadField({ primary_contact_id: c.id });
        }}
      />

      {/* Inline create-contact modal — mirrors the account flow so a rep
          can add a primary contact without leaving the lead form. */}
      {showNewContactModal && (
        <Dialog open={showNewContactModal} onOpenChange={(o) => { if (!o && !savingContact) setShowNewContactModal(false); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold">New contact</DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Creates a contact on the selected account and sets it as this
                  lead's primary contact.
                </p>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">First name *</label>
                    <input value={contactDraftFirst} onChange={(e) => setContactDraftFirst(e.target.value)} autoFocus
                      placeholder="e.g. Priya"
                      {...contactGuard.mark('first')}
                      className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                    contactGuard.bad('first'))} />
                    <FieldError guard={contactGuard} field="first" />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Last name *</label>
                    <input value={contactDraftLast} onChange={(e) => setContactDraftLast(e.target.value)}
                      placeholder="e.g. Nair"
                      {...contactGuard.mark('last')}
                      className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                    contactGuard.bad('last'))} />
                    <FieldError guard={contactGuard} field="last" />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Email *</label>
                    <input type="email" value={contactDraftEmail} onChange={(e) => setContactDraftEmail(e.target.value)}
                      placeholder="priya@acme.com"
                      {...contactGuard.mark('email')}
                      className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                    contactGuard.bad('email'))} />
                    <FieldError guard={contactGuard} field="email" />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Title</label>
                    <input value={contactDraftTitle} onChange={(e) => setContactDraftTitle(e.target.value)}
                      placeholder="e.g. VP Engineering"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                  </div>
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowNewContactModal(false)} disabled={savingContact}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={submitNewContact}
                  disabled={savingContact || !contactDraftFirst.trim() || !contactDraftLast.trim() || !contactDraftEmail.trim()}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
                  {savingContact ? 'Creating…' : 'Create contact'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* MQL Reject Modal — replaces window.prompt for reason capture. */}
      {showMqlRejectModal && selected && (
        <Dialog open={showMqlRejectModal} onOpenChange={(o) => { if (!o && !mqlRejecting) setShowMqlRejectModal(false); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold flex items-center gap-2">
                  <ShieldX className="h-5 w-5 text-destructive" />
                  Reject MQL
                </DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Marks <span className="font-medium text-foreground">{selected.name}</span> as not marketing-qualified
                  and <span className="font-medium text-foreground">closes the lead</span> —
                  its stage becomes Disqualified.
                  The reason is shown on the lead's Activity Timeline and recorded in the audit trail.
                </p>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">
                    Reason <span className="font-normal text-muted-foreground/70">(optional)</span>
                  </label>
                  <textarea
                    value={mqlRejectReason}
                    onChange={(e) => setMqlRejectReason(e.target.value)}
                    rows={4}
                    autoFocus
                    placeholder="e.g. wrong segment, no budget signal, duplicate of an existing account…"
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowMqlRejectModal(false)} disabled={mqlRejecting}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
                  Cancel
                </button>
                <button onClick={submitMqlReject} disabled={mqlRejecting}
                  className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-2 text-sm font-medium text-destructive hover:bg-destructive/20 disabled:opacity-50 inline-flex items-center gap-1.5">
                  <ShieldX className="h-4 w-4" />
                  {mqlRejecting ? 'Rejecting…' : 'Reject MQL'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* SQL Reject Modal — replaces window.prompt for reason capture. */}
      {showSqlRejectModal && selected && (
        <Dialog open={showSqlRejectModal} onOpenChange={(o) => { if (!o && !sqlRejecting) setShowSqlRejectModal(false); }}>
          <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold flex items-center gap-2">
                  <ShieldX className="h-5 w-5 text-destructive" />
                  Reject SQL
                </DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Marks <span className="font-medium text-foreground">{selected.name}</span> as not sales-qualified
                  and <span className="font-medium text-foreground">closes the lead</span> —
                  its stage becomes Disqualified.
                  The reason is shown on the lead's Activity Timeline and recorded in the audit trail.
                </p>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">
                    Reason <span className="font-normal text-muted-foreground/70">(optional)</span>
                  </label>
                  <textarea
                    value={sqlRejectReason}
                    onChange={(e) => setSqlRejectReason(e.target.value)}
                    rows={4}
                    autoFocus
                    placeholder="e.g. no real authority engaged, timeline collapsed, budget pulled…"
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none"
                  />
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowSqlRejectModal(false)} disabled={sqlRejecting}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
                  Cancel
                </button>
                <button onClick={submitSqlReject} disabled={sqlRejecting}
                  className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-2 text-sm font-medium text-destructive hover:bg-destructive/20 disabled:opacity-50 inline-flex items-center gap-1.5">
                  <ShieldX className="h-4 w-4" />
                  {sqlRejecting ? 'Rejecting…' : 'Reject SQL'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Delete Lead Modal — destructive confirm; admin-only. */}
      {showDeleteModal && selected && (
        <Dialog open={showDeleteModal} onOpenChange={(o) => { if (!o && !deletingLead) setShowDeleteModal(false); }}>
          <DialogContent className="sm:max-w-md border-destructive/30">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold flex items-center gap-2">
                  <Trash2 className="h-5 w-5 text-destructive" />
                  Delete lead
                </DialogTitle>
              </DialogHeader>
              <div className="space-y-3">
                <p className="text-sm">
                  Delete <span className="font-semibold">{selected.name}</span>?
                </p>
                <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 p-3 text-xs text-muted-foreground">
                  This removes the lead from all lists and boards. It cannot be undone from the UI.
                  The record is soft-deleted in the database for audit purposes.
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowDeleteModal(false)} disabled={deletingLead}
                  className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
                  Cancel
                </button>
                <button onClick={submitDeleteLead} disabled={deletingLead}
                  className="rounded-lg bg-destructive px-4 py-2 text-sm font-medium text-destructive-foreground hover:bg-destructive/90 disabled:opacity-50 inline-flex items-center gap-1.5">
                  <Trash2 className="h-4 w-4" />
                  {deletingLead ? 'Deleting…' : 'Delete lead'}
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Close-without-conversion Modal — Slice B (FR-L-11) */}
      {showCloseModal && selected && (
        <Dialog open={showCloseModal} onOpenChange={(o) => { if (!o) setShowCloseModal(false); }}>
          <DialogContent className="sm:max-w-2xl max-h-[85vh] overflow-y-auto">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold">Close Lead (without conversion)</DialogTitle>
              </DialogHeader>
              {/* min-w-0: DialogContent is a CSS grid, whose items refuse to
                  shrink below their content unless told to. */}
              <div className="min-w-0 space-y-3">
                <p className="text-xs text-muted-foreground">
                  Soft-deletes the lead and removes it from active lists. Retained for win-rate analytics.
                </p>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Reason *</label>
                  <textarea value={closeReason} onChange={(e) => setCloseReason(e.target.value)}
                    placeholder="No budget this quarter / out of region / no decision-maker engaged …"
                    rows={3}
                    {...closeGuard.mark('reason')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none',
                                  closeGuard.bad('reason'))} />
                  <FieldError guard={closeGuard} field="reason" />
                </div>
                {/* Optional proof of the disqualification — the email that
                    killed it, a competitor's award notice. Never gates Close. */}
                <SupportingDocuments
                  entityType="lead"
                  entityId={selected.id}
                  label="Attach disqualification proof"
                  hint="Saved to this lead's Documents. The lead is retained for analytics, so the evidence stays with it."
                />
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowCloseModal(false)} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">Cancel</button>
                {/* Refuses through `closeGuard` on the reason field. */}
                <button onClick={handleConfirmClose}
                  className="rounded-lg bg-destructive px-4 py-2 text-sm font-medium text-destructive-foreground hover:bg-destructive/90">
                  Close Lead
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Convert Lead Modal */}
      {showConvertModal && selected && (
        <Dialog open={showConvertModal} onOpenChange={(o) => { if (!o) setShowConvertModal(false); }}>
          {/* Wider + scrollable: the optional documents section expands to a
              dropzone, a filter + Upload header and file rows with four action
              buttons — none of which fit the default max-w-lg. */}
          <DialogContent className="sm:max-w-2xl max-h-[85vh] overflow-y-auto">
              <DialogHeader>
                <DialogTitle className="text-lg font-bold">Promote to Opportunity</DialogTitle>
              </DialogHeader>
              {/* min-w-0 is load-bearing: DialogContent is a CSS grid, and a
                  grid item defaults to min-width:auto, so it refuses to shrink
                  below its content. Without this the document rows push past
                  the dialog edge instead of truncating. */}
              <div className="min-w-0 space-y-4">
                <p className="text-xs text-muted-foreground">
                  Pick the Pinacca service offering that best fits this opportunity.
                </p>
                {/* FR-OQ-01 — if the lead has no account, the backend
                    auto-creates a stub. Surface an input so the user names
                    the new account up front instead of decoding a 422. */}
                {!selected.accountId && (
                  <div className="rounded-lg border border-warning/30 bg-card dark:bg-warning/5 p-3 space-y-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-warning">
                      <AlertTriangle className="h-3.5 w-3.5" /> No account attached
                    </div>
                    <div className="flex items-center justify-between">
                      <label className="text-xs font-medium text-muted-foreground">Account *</label>
                      <button type="button" onClick={() => { setAccountCreateFor('convert'); setShowNewAccountModal(true); }} className="text-xs font-medium text-primary hover:underline">+ New account</button>
                    </div>
                    <div {...convertGuard.markGroup('account')} className={cn(convertGuard.badGroup('account'))}>
                      <AccountPicker
                        value={convertAccountId}
                        onChange={(id) => setConvertAccountId(id)}
                        reloadKey={accountPickerReloadKey}
                        onAddNew={() => { setAccountCreateFor('convert'); setShowNewAccountModal(true); }}
                      />
                    </div>
                    <FieldError guard={convertGuard} field="account" />
                    <p className="text-xs text-muted-foreground">
                      Choose an existing account or create a new one — it's attached to the lead when you promote.
                    </p>
                  </div>
                )}
                <div>
                  <div className="mb-1 flex items-center justify-between">
                    <label className="text-xs font-medium text-muted-foreground">Service Offering *</label>
                    {canAddCatalogEntry(user?.role) && (
                      <button type="button" onClick={() => setShowNewOfferingModal(true)}
                        className="text-xs font-medium text-primary hover:underline">
                        + New offering
                      </button>
                    )}
                  </div>
                  {/* The SHARED ServiceOfferingPicker (rule 12) — the same
                      control the Opportunity wizard, the quick create and the
                      deal edit drawer use, so it carries the same "+ Add
                      service offering" footer inside the popover. The bare
                      <select> it replaces had no way to add one, which
                      dead-ended a rep whose offering wasn't in the catalogue. */}
                  <div {...convertGuard.markGroup('offering')} className={cn(convertGuard.badGroup('offering'))}>
                    <ServiceOfferingPicker
                      value={convertServiceOfferingId}
                      onChange={(id) => setConvertServiceOfferingId(id)}
                      reloadKey={offeringPickerReloadKey}
                      onAddNew={canAddCatalogEntry(user?.role) ? () => setShowNewOfferingModal(true) : undefined}
                    />
                  </div>
                  <FieldError guard={convertGuard} field="offering" />
                  {/* Honest dead-end, but only for someone who genuinely can't
                      resolve it themselves — anyone who can add one is shown
                      the button instead of being told to go find an admin. */}
                  {serviceOfferingsLoaded && serviceOfferings.length === 0 && !canAddCatalogEntry(user?.role) && (
                    <p className="mt-1 text-xs text-warning">
                      No service offerings configured. Ask your admin to add one before promoting.
                    </p>
                  )}
                </div>
                {/* Notes — shown ONLY when the lead arrived without any.
                    A lead captured through the New-lead form always has them,
                    so this field never appears for one; it exists for leads
                    from import, webhook and email capture, where there was
                    nobody to prompt. `convert_lead` refuses without them and
                    WRITES what is typed here onto the lead, so the context
                    lands on the record instead of satisfying a check. */}
                {!(selected.description || '').trim() && (
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">
                      Notes / the ask *
                    </label>
                    <p className="mb-1 text-xs text-muted-foreground">
                      This lead has no notes — it came in from an import or an inbound channel.
                    </p>
                    <textarea value={convertNotes}
                      onChange={(e) => setConvertNotes(e.target.value)}
                      placeholder="What's the ask? What did they come to us for?" rows={3}
                      {...convertGuard.mark('notes')}
                      className={cn('w-full resize-none rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary', convertGuard.bad('notes'))} />
                    <FieldError guard={convertGuard} field="notes" />
                  </div>
                )}
                {serviceOfferingsLoaded && serviceOfferings.length > 1 && (
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Additional offerings (optional)</label>
                    {/* The primary offering is excluded from the list rather
                        than merely ignored on submit — an option that would be
                        stripped the moment you pick it is not a real choice. */}
                    <MultiSelectField
                      value={convertAdditionalIds}
                      onChange={setConvertAdditionalIds}
                      options={serviceOfferings
                        .filter((so) => so.id !== convertServiceOfferingId)
                        .map((so) => ({ id: so.id, label: `${so.code} — ${so.name}` }))}
                      placeholder="Select additional offerings…"
                      emptyMessage="No other offerings configured."
                      testid="promote-additional-offerings"
                    />
                    <p className="mt-1 text-xs text-muted-foreground">The primary offering above owns the revenue; these are captured as additional services on the deal.</p>
                  </div>
                )}
                {/* Optional promotion proof (signed RFI, budget approval, …).
                    Never gates Promote below. */}
                <SupportingDocuments
                  entityType="lead"
                  entityId={selected.id}
                  hint={"Files are saved to this lead's Documents as soon as they upload, "
                        + 'and move with it onto the new opportunity when you promote.'}
                />
                {/* Optional HERE, mandatory LATER — and it says so, because a
                    field marked "(optional)" with no further explanation reads
                    as "never needed". */}
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">
                    Expected close date <span className="font-normal">(optional now)</span>
                  </label>
                  <DateField
                    value={convertExpectedClose}
                    onChange={setConvertExpectedClose}
                    disablePast
                    placeholder="Pick a date — or leave blank"
                    data-testid="convert-expected-close"
                  />
                  {/* Name WHERE they will be asked. The rep reads this on the
                      Leads page, but "Qualifying" is an OPPORTUNITY stage on a
                      different page — without saying so, the sentence describes
                      a consequence the reader cannot locate. */}
                  <p className="mt-1 text-xs text-muted-foreground">
                    An expected close date is <span className="font-medium text-foreground">mandatory</span> for
                    this deal. Skip it now and you will be asked for it on
                    the <span className="font-medium text-foreground">Opportunities</span> page:
                    the new deal starts at the Qualifying stage and cannot be moved forward from
                    there until it has a close date, because that date is what places it in a
                    forecast period.
                  </p>
                </div>
                <div className="text-xs text-muted-foreground">
                  Opportunity name: <span className="font-medium text-foreground">{opportunityNameFromLead(selected.name)}</span><br/>
                  Currency: <span className="font-medium text-foreground">USD</span><br/>
                  Total Contract Value starter: <span className="font-medium text-foreground">{formatCurrency(selected.value || 0, (selected.currency ?? 'USD') as Currency)}</span>
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowConvertModal(false)} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">Cancel</button>
                {/* Not gated on the offering or the account either (org,
                    2026-08-25) — `handleConvertLead` refuses through
                    `convertGuard`, which names and scrolls to the field.
                    History worth keeping: this condition once also included
                    `serviceOfferings.length === 0`, which went from redundant
                    to actively WRONG when an offering became addable from
                    inside this dialog — the picker's own list held the new
                    offering while the page-level copy still read zero, so
                    Promote sat greyed out with nothing on screen explaining
                    why. That is the failure mode of a self-disabling button in
                    one sentence, and the reason none of them on this page do
                    it any more. */}
                <button onClick={handleConvertLead}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow">
                  Promote
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Create Lead Modal */}
      {showCreateModal && (
        <Dialog open={showCreateModal} onOpenChange={(o) => { if (!o) setShowCreateModal(false); }}>
          <DialogContent className="sm:max-w-lg max-h-[85vh] overflow-y-auto">
              <DialogHeader>
                <DialogTitle className="text-xl font-bold">New lead</DialogTitle>
              </DialogHeader>
              <div className="space-y-4">
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Subject *</label>
                  <input value={newLead.subject} onChange={(e) => setNewLead((p) => ({ ...p, subject: e.target.value }))}
                    placeholder="e.g. Acme — Cloud migration RFI"
                    {...createGuard.mark('subject')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                  createGuard.bad('subject'))} />
                  <FieldError guard={createGuard} field="subject" />
                </div>

                {/* Live lead-subject duplicate check — warns on matching leads
                    before creating a near-duplicate. Creation is gated until the
                    user acknowledges (or the subject changes). */}
                {subjectDupes.length > 0 && (
                  <div className="rounded-lg border border-warning/30 bg-warning/5 p-3">
                    <div className="mb-1.5 flex items-center gap-1.5">
                      <AlertTriangle className="h-3.5 w-3.5 text-warning" />
                      <span className="text-xs font-semibold text-warning">Possible duplicates found:</span>
                    </div>
                    <ul className="space-y-0.5">
                      {subjectDupes.map((d) => (
                        <li key={d.id} className="truncate text-xs text-muted-foreground">
                          • {d.subject}{d.status ? <span className="text-muted-foreground/70"> ({d.status.replace(/_/g, ' ')})</span> : null}
                        </li>
                      ))}
                    </ul>
                    <label className={cn('mt-2 flex cursor-pointer items-center gap-2 rounded-md text-xs font-medium text-foreground',
                                         createGuard.badGroup('dupAck') && 'p-1 ' + createGuard.badGroup('dupAck'))}>
                      <input type="checkbox" checked={dupAck} onChange={(e) => setDupAck(e.target.checked)}
                        {...createGuard.mark('dupAck')}
                        className="h-3.5 w-3.5 rounded border-border text-primary focus:ring-primary" />
                      This is not a duplicate — create anyway
                    </label>
                    <FieldError guard={createGuard} field="dupAck" />
                  </div>
                )}

                {/* Company dimension — an explicit, mutually-exclusive choice.
                    A lead is either against a NET-NEW company (typed person +
                    company, seeded on convert) OR an EXISTING account already
                    in the StaffMind (farming / expansion). Both are first-class. */}
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1.5 block">Who is this lead for? *</label>
                  <div className="grid grid-cols-2 gap-2">
                    {([
                      { key: 'new' as const, title: 'New company', sub: 'Not in the StaffMind yet' },
                      { key: 'existing' as const, title: 'Existing account', sub: 'Already a customer / prospect' },
                    ]).map((m) => {
                      const active = newLead.mode === m.key;
                      return (
                        <button key={m.key} type="button"
                          onClick={() => setNewLead((p) => ({ ...p, mode: m.key }))}
                          className={`rounded-lg border p-2.5 text-left transition ${active ? 'border-primary bg-primary/5 ring-1 ring-primary' : 'border-border bg-background hover:bg-accent'}`}>
                          <span className={`block text-sm font-semibold ${active ? 'text-primary' : 'text-foreground'}`}>{m.title}</span>
                          <span className="block text-xs text-muted-foreground">{m.sub}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* NEW COMPANY — typed person + company. On convert these seed
                    the Contact + find-or-create the Account (nothing re-keyed).
                    Inline capture (0043). Company is required in this mode: a
                    lead must name the company it belongs to (D365/SFDC parity). */}
                {newLead.mode === 'new' && (
                  <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
                    <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Person &amp; company</p>
                    <div className="grid grid-cols-2 gap-3">
                      <input value={newLead.firstName} onChange={(e) => setNewLead((p) => ({ ...p, firstName: e.target.value }))} placeholder="First name"
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                      <input value={newLead.lastName} onChange={(e) => setNewLead((p) => ({ ...p, lastName: e.target.value }))} placeholder="Last name"
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      <input value={newLead.email} onChange={(e) => setNewLead((p) => ({ ...p, email: e.target.value }))} placeholder="Email" type="email"
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                      <input value={newLead.phone} onChange={(e) => setNewLead((p) => ({ ...p, phone: e.target.value }))} placeholder="Phone"
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      <input value={newLead.jobTitle} onChange={(e) => setNewLead((p) => ({ ...p, jobTitle: e.target.value }))} placeholder="Job title"
                        className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary" />
                      <div>
                        <input value={newLead.companyName} onChange={(e) => setNewLead((p) => ({ ...p, companyName: e.target.value }))} placeholder="Company *"
                          {...createGuard.mark('company')}
                          className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                        createGuard.bad('company'))} />
                        <FieldError guard={createGuard} field="company" />
                      </div>
                    </div>
                    <LeadCompanyFields
                      values={newLead.company}
                      onChange={(patch) => setNewLead((p) => ({ ...p, company: { ...p.company, ...patch } }))}
                    />
                    {/* Advisory duplicate check on the typed company — the user
                        can still create (some are genuinely distinct). */}
                    <AccountDedupWarning candidates={newLeadDupes} />
                  </div>
                )}

                {/* EXISTING ACCOUNT — pick the account + (optionally) its primary
                    contact. Farming / expansion motion. The account IS the
                    company selection here; no free-text company is shown. */}
                {newLead.mode === 'existing' && (
                  <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
                    <div>
                      <div className="mb-1 flex items-center justify-between">
                        <label className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Account *</label>
                        <button type="button" onClick={() => { setAccountCreateFor('lead'); setShowNewAccountModal(true); }} className="text-xs font-medium text-primary hover:underline">+ New account</button>
                      </div>
                      <div {...createGuard.markGroup('account')} className={cn(createGuard.badGroup('account'))}>
                        <AccountPicker
                          value={newLead.accountId}
                          onChange={(id, opt) => {
                            // REGION FOLLOWS THE ACCOUNT (org, 2026-08-24).
                            // The account already knows its region, so asking
                            // the user to re-state it invites a mismatch — and
                            // a lead sitting in a different region from its own
                            // account is an Iron Rule 4 problem, not a cosmetic
                            // one: the two become visible to different people,
                            // which reads as data going missing. The importer
                            // has always taken the same care in the other
                            // direction (`_ensure_account` gives a new account
                            // the LEAD's region).
                            //
                            // Only ever SETS, never clears: an account with no
                            // region would otherwise blank a valid required
                            // field and read as a bug. Region stays editable
                            // afterwards — this is a default, not a lock.
                            setNewLead((p) => ({
                              ...p,
                              accountId: id,
                              primaryContactId: '',
                              regionId: opt?.regionId || p.regionId,
                            }));
                            // The option's hint IS the region name, so the
                            // picker's own label stays truthful without a
                            // second fetch.
                            if (opt?.regionId && opt.hint) setSelectedRegionLabel(opt.hint);
                          }}
                          reloadKey={accountPickerReloadKey}
                        />
                      </div>
                      <FieldError guard={createGuard} field="account" />
                    </div>
                    <div>
                      <div className="mb-1 flex items-center justify-between">
                        <label className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Primary contact (optional)</label>
                        {newLead.accountId && (
                          <button type="button" onClick={() => openNewContactModal()} className="text-xs font-medium text-primary hover:underline">+ New contact</button>
                        )}
                      </div>
                      <ContactPicker
                        accountId={newLead.accountId || null}
                        value={newLead.primaryContactId}
                        onChange={(id) => setNewLead((p) => ({ ...p, primaryContactId: id }))}
                        reloadKey={contactPickerReloadKey}
                        onAddNew={newLead.accountId ? () => openNewContactModal() : undefined}
                      />
                    </div>
                  </div>
                )}

                {/* Region sits DIRECTLY under the account (org, 2026-08-25).
                    It is now largely auto-filled from the selected account, so
                    it belongs next to the thing that fills it -- three fields
                    further down, a value that had changed itself was easy to
                    miss. Currency still defaults from it and still sits below.
                */}
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Region *</label>
                  <div {...createGuard.markGroup('region')} className={cn(createGuard.badGroup('region'))}>
                  <RegionPicker
                    value={newLead.regionId}
                    onChange={(id, opt) => {
                      // Default the currency to the region's default (editable
                      // after — the user can still override it below).
                      setNewLead((p) => ({ ...p, regionId: id, currency: opt?.currency || p.currency }));
                      setSelectedRegionLabel(opt?.label ?? '—');
                    }}
                    reloadKey={regionPickerReloadKey}
                    onAddNew={canAddRegion(user?.role) ? () => setShowNewRegionModal(true) : undefined}
                  />
                  </div>
                  <FieldError guard={createGuard} field="region" />
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Source Channel *</label>
                    {/* Themed dropdown (shadcn Select) — matches the custom
                        entity pickers instead of the browser's native select,
                        whose option list rendered loud in light mode. */}
                    <Select
                      value={newLead.sourceChannel}
                      onValueChange={(v) => {
                        if (v === '__add_new_source__') {
                          openNewSourceModal(newLead.sourceChannel);
                        } else {
                          setNewLead((p) => ({ ...p, sourceChannel: v }));
                        }
                      }}
                    >
                      <SelectTrigger className="w-full">
                        <SelectValue placeholder="Select source" />
                      </SelectTrigger>
                      <SelectContent>
                        {sourceDropdownOptions.map((o) => (
                          <SelectItem key={o.value} value={o.value}>
                            {o.label}
                          </SelectItem>
                        ))}
                        {/* ADD is open to whoever captures the lead (2026-08-12):
                            a rep whose channel was missing previously had no way
                            forward and no explanation. Renaming or removing a
                            source still changes how every historical lead reports
                            its origin, so those stay admin-only in Settings. */}
                        {canAddCatalogEntry(user?.role) && (
                          <SelectItem value="__add_new_source__">+ Add new source…</SelectItem>
                        )}
                      </SelectContent>
                    </Select>
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Sub-Channel</label>
                    {/* Combobox: free-text input + datalist of admin-seeded
                        suggestions under the current source channel, plus
                        a "+ Add new sub-channel…" sentinel option at the
                        end (admin only — backend writes are gated to
                        org_admin / super_admin). Picking the sentinel
                        opens an inline create modal. */}
                    <input
                      value={newLead.subChannel}
                      onChange={(e) => {
                        const v = e.target.value;
                        if (v === SUBCHANNEL_ADD_SENTINEL) {
                          openNewSubChannelModal(newLead.sourceChannel);
                        } else {
                          setNewLead((p) => ({ ...p, subChannel: v }));
                        }
                      }}
                      list={`subchannel-options-new-${newLead.sourceChannel}`}
                      placeholder="e.g. LinkedIn, Google, Webinar"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                    />
                    <datalist id={`subchannel-options-new-${newLead.sourceChannel}`}>
                      {subChannelSuggestions(newLead.sourceChannel).map((s) => (
                        <option key={s.id} value={s.label}>{s.label}</option>
                      ))}
                      {isAdmin && (
                        <option value={SUBCHANNEL_ADD_SENTINEL}>{SUBCHANNEL_ADD_SENTINEL}</option>
                      )}
                    </datalist>
                  </div>
                </div>
                {/* Est. Value slice — captures the rep's early deal-size
                    estimate. Carries through to opp.tcv_amount on convert. */}
                <div className="grid grid-cols-3 gap-4">
                  <div className="col-span-2">
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Est. Value (optional)</label>
                    <input
                      type="number" min={0} step="any"
                      value={newLead.estimatedValue}
                      onChange={(e) => setNewLead((p) => ({ ...p, estimatedValue: e.target.value }))}
                      placeholder="e.g. 250000"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                    />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Currency</label>
                    <input
                      list="leads-currency-suggestions"
                      value={newLead.currency}
                      onChange={(e) => setNewLead((p) => ({ ...p, currency: e.target.value.toUpperCase() }))}
                      maxLength={3}
                      placeholder="e.g. USD"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm font-mono uppercase outline-none focus:border-primary"
                    />
                  </div>
                </div>

                {/* ── Qualification (2026-08-13 spec) ─────────────────────────
                    ROLE decides which gate is offered: Marketing sees MQL (+a
                    score), Sales sees SQL (no score — it is a yes/no decision).
                    A role with neither sees nothing at all rather than a
                    disabled control it can never use.

                    The STAGE moves only when BOTH gates read Approved. One gate
                    alone — either one — leaves the lead at New, and a Sales
                    creator ticking SQL gets MQL recorded not-applicable, which is
                    a waiver rather than an approval and so does not qualify the
                    lead. The note below says which case the signed-in role is
                    actually in, because "ticking this qualifies the lead" and
                    "ticking this changes nothing yet" are both wrong for someone. */}
                {(canApproveMqlAtCreate(user?.role) || canApproveSqlAtCreate(user?.role)) && (
                  <div className="rounded-lg border border-border bg-muted/30 p-3">
                    <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                      Qualification (optional)
                    </p>

                    {canApproveMqlAtCreate(user?.role) && (
                      <div className="space-y-2">
                        <label className="flex items-center gap-2 text-sm">
                          <input
                            type="checkbox"
                            checked={newLead.mqlApproved}
                            onChange={(e) => setNewLead((p) => ({
                              ...p,
                              mqlApproved: e.target.checked,
                              // Clearing the tick clears the score: a score
                              // left behind would be sent as an advisory value
                              // the user never intended to record.
                              mqlScore: e.target.checked ? p.mqlScore : '',
                            }))}
                            className="h-4 w-4 rounded border-input"
                          />
                          <span className="font-medium">MQL Approval</span>
                          <span className="text-xs text-muted-foreground">
                            marks this lead marketing-qualified
                          </span>
                        </label>
                        {/* Score only once approval is ticked — the spec makes it
                            "available when MQL Approval is selected". */}
                        {newLead.mqlApproved && (
                          <div className="pl-6">
                            <label className="mb-1 block text-xs font-medium text-muted-foreground">
                              MQL Score (0–100, optional)
                            </label>
                            <input
                              type="number" min={0} max={100} step="1"
                              value={newLead.mqlScore}
                              onChange={(e) => setNewLead((p) => ({ ...p, mqlScore: e.target.value }))}
                              placeholder="e.g. 72"
                              className="w-32 rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                            />
                          </div>
                        )}
                      </div>
                    )}

                    {canApproveSqlAtCreate(user?.role) && (
                      <label className="mt-2 flex items-center gap-2 text-sm">
                        <input
                          type="checkbox"
                          checked={newLead.sqlApproved}
                          onChange={(e) => setNewLead((p) => ({ ...p, sqlApproved: e.target.checked }))}
                          className="h-4 w-4 rounded border-input"
                        />
                        <span className="font-medium">SQL Approval</span>
                        <span className="text-xs text-muted-foreground">
                          marks this lead sales-qualified
                        </span>
                      </label>
                    )}

                    <p className="mt-2 text-xs text-muted-foreground">
                      {canApproveMqlAtCreate(user?.role) && canApproveSqlAtCreate(user?.role)
                        ? 'The lead reaches the Qualified stage only when BOTH gates are approved. Ticking one of them leaves it at New.'
                        : canApproveSqlAtCreate(user?.role)
                          ? 'The lead is created at the New stage: it reaches Qualified once Marketing also approves the MQL gate.'
                          : 'The lead is created at the New stage: it reaches Qualified once Sales also approves the SQL gate.'}
                    </p>
                  </div>
                )}
              </div>
                {/* Context / ask — LAST and REQUIRED (org, 2026-08-25).
                    Last because it is the only free-text box on the form:
                    sitting between the account and Source Channel it pushed
                    every short structured field below the fold. Required
                    because a lead with no stated ask gives whoever picks it up
                    nothing to act on -- and it is what the Deal Coach and the
                    follow-up draft read first.

                    FORM-LEVEL ONLY: `description` stays nullable server-side.
                    Leads also arrive by import, webhook and email capture,
                    where there is no one to prompt, and refusing those would
                    drop real inbound demand. */}
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Notes / the ask *</label>
                  <textarea value={newLead.description}
                    onChange={(e) => setNewLead((p) => ({ ...p, description: e.target.value }))}
                    placeholder="What's the ask? Context from the first touch…" rows={3}
                    {...createGuard.mark('description')}
                    className={cn('w-full resize-none rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary', createGuard.bad('description'))} />
                  <FieldError guard={createGuard} field="description" />
                </div>
              <div className="flex justify-end gap-3 mt-6">
                <button onClick={() => setShowCreateModal(false)} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">Cancel</button>
                {/* NOT disabled on empty required fields (org, 2026-08-25).
                    A greyed-out button is a dead end: it says "no" without
                    saying which of six fields is the problem, and on a form
                    this tall the offender is usually scrolled off screen. The
                    click is the moment the user asks "what's missing?" — so let
                    it land and answer it. `handleCreateLead` blocks through
                    `createGuard`, which marks the field, prints the sentence
                    under it and SCROLLS TO IT (rule 12), in visible field
                    order. Enabling the button is what makes that reachable —
                    every one of those branches was dead code while the same
                    conditions also greyed the button out. */}
                <button onClick={handleCreateLead}
                  className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow">
                  Create lead
                </button>
              </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
};

export default Leads;
