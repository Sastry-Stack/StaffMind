import { useEffect, useMemo, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { PageHeader } from '@/components/enterprise';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { returnToState } from '@/lib/navigation/returnTo';
import { toast } from 'sonner';
import { formatCurrency, formatCurrencyShort, formatDate, formatDateTime } from '@/lib/format';
import type { Opportunity } from '../lib/types';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { OPPORTUNITY_DRILL_PARAMS } from '@/lib/opportunityDrill';

// The drill params the CHIP owns. `account_id`, `filter` and `heat` are
// excluded because each already has its own clearer on this page.
const DRILL_CHIP_PARAMS = OPPORTUNITY_DRILL_PARAMS.filter(
  (k) => k !== 'account_id' && k !== 'filter' && k !== 'heat',
);
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { canViewLeaderReports } from '@/lib/api/reportPermissions';
import { canImport, canWritePipeline } from '@/lib/roles';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { PromptDialog } from '@/components/ui/PromptDialog';
import { Opportunities as OpportunitiesApi, Reports as ReportsApi } from '@/lib/api/endpoints';
import { isStageRegression, toOpportunity, unwrapList } from '@/lib/api/adapters';
import {
  Search, Plus, Calendar,
  User, Users, X,
  Swords, Trophy, XCircle,
  Pencil, Check, Loader2, AlertCircle, Flame, ExternalLink, GripVertical, Sparkles, Trash2,
  MessageSquarePlus, TrendingUp, FileText, StickyNote, Activity, Building,
  BarChart3, Filter, Upload,
} from 'lucide-react';
import { ActivityTimeline } from '@/components/ActivityTimeline';
import { LogActivityModal } from '@/components/LogActivityModal';
import { OpportunityCreateWizard } from '@/components/opportunities/OpportunityCreateWizard';
import { OpportunityQuickCreate } from '@/components/opportunities/OpportunityQuickCreate';
import { ImportDataModal } from '@/components/shared/ImportDataModal';
import { OpportunitiesGrid } from '@/components/opportunities/OpportunitiesGrid';
import { EntityKpiStrip } from '@/components/kpi/EntityKpiStrip';
import { EntityKpis, kpiRangeKey } from '@/lib/api/endpoints';
import { OppNeedsAttentionPanel, isOppWaiting } from '@/components/opportunities/OppNeedsAttentionPanel';
import { AnalyticsAction, NeedsAttentionAction } from '@/components/shared/PageHeaderActions';
import { OpportunityPipeline, type OpportunityFilter } from '@/components/OpportunityPipeline';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet';
// C-7 — Mark Won / Mark Lost and Edit Details are the SHARED components also
// used by the canonical Deal Workspace (DealDetail.tsx). The panel keeps its
// buttons but there is exactly one close flow and one edit flow.
import { CloseDealDialog, CLOSED_LOST_REASONS, type CloseOutcome } from '@/components/deal/CloseDealDialog';
import { EditDealDrawer } from '@/components/deal/EditDealDrawer';
import { useAuth } from '@/contexts/AuthContext';
import { STAGE_LABEL, STAGE_PILL } from '@/lib/opportunityStages';

// Pass-2 FIX A2: 4-stage backend taxonomy. Labels + hues come from the ONE
// stage vocabulary (lib/opportunityStages) so the board, the list grid and the
// attention panel can never drift apart again.
const stageColors = STAGE_PILL;
const stageLabels = STAGE_LABEL;

const stageOrder = ['qualifying', 'developing', 'proposing', 'closing'];

// Map a pipeline-funnel chip to the server facets the List grid understands, so
// clicking a stage/Hot chip filters the grid. `stale` and `at_risk` still have
// no server filter (stale needs a stage-entry timestamp; at-risk comes from the
// Coach's per-deal assessments) and stay board-only.
//
// `high_prob` JOINED this list once probability became a real query param.
// Before that it was a board-only signal: its COUNT came from the server
// aggregate over the whole org while its filter ran client-side over the
// page_size:200 fetch, so past 200 deals the chip showed a number it could not
// back with rows. It carries open_only alongside the bound because that is what
// the chip means and says — its own tooltip reads "Active deals (not closed)" —
// and close_won pins probability to 100, so the bound alone would drag in every
// win ever recorded.
const OPP_STAGE_KEYS = new Set(['qualifying', 'developing', 'proposing', 'closing']);
// The same four, as the Stage facet's CSV value. `open_only=true` is expressed
// as this so the narrowing is visible in the Stage box and savable in a view —
// see `externalGridFacets`. Derived from the set so the two cannot drift.
const OPEN_STAGE_VALUES = [...OPP_STAGE_KEYS].join(',');
const HIGH_PROB_MIN = 70;
function oppFunnelFacets(f: OpportunityFilter): Record<string, string> {
  if (OPP_STAGE_KEYS.has(f)) return { stage: f };
  if (f === 'closed_won') return { stage: 'won' };
  if (f === 'closed_lost') return { stage: 'lost' };
  if (f === 'hot') return { heat: 'hot' };
  if (f === 'high_prob') return { prob_range: `gte:${HIGH_PROB_MIN}`, open_only: 'true' };
  return {}; // 'all' + unmapped
}

// Heat chip styling — shared by the board kanban cards and the inline
// quick-picker popover. Keys MUST match the OppHeat enum on the backend
// (sizzling | hot | warm | cold | comatose).
const HEAT_CHIP_TONE: Record<string, string> = {
  sizzling: 'bg-destructive/15 text-destructive border border-destructive/40',
  hot:      'bg-destructive/10 text-destructive border border-destructive/30',
  warm:     'bg-warning/10 text-warning border border-warning/30',
  cold:     'bg-info/10 text-info border border-info/30',
  comatose: 'bg-muted text-muted-foreground border border-muted-foreground/30',
};

// ClosedLostReason taxonomy now lives with the shared CloseDealDialog
// (components/deal/CloseDealDialog.tsx) — imported above for the CLOSE
// OUTCOME label lookup in the side panel.

/** A compact "this filter came from outside the grid" pill for the filter row.
 *  The full wording lives on the title so the row stays one line. */
const FilterChip = ({
  label, title, onClear,
}: { label: string; title: string; onClear: () => void }) => (
  <span
    title={title}
    className="inline-flex max-w-[22rem] items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-2 text-sm text-foreground"
  >
    <Filter className="h-3.5 w-3.5 shrink-0 text-primary" />
    <span className="truncate">{label}</span>
    <button
      onClick={onClear}
      aria-label={`Clear filter: ${label}`}
      className="shrink-0 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
    >
      <X className="h-3 w-3" />
    </button>
  </span>
);

const Opportunities = () => {
  // Empty list is a valid "ok" — the inner page renders its own "+ New"
  // quick-create even on a fresh org, so the first deal can be created
  // directly (not just by promoting a lead, which the old empty-state
  // copy implied was the only path).
  const state = useRemoteData(
    ['opportunities', 'list'],
    () => OpportunitiesApi.list({ page_size: 200 }).then((r) => unwrapList(r, toOpportunity)),
    { isEmpty: () => false },
  );

  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No opportunities yet"
      emptyMessage="No opportunities in the system. Promote a qualified lead to create one."
    >
      {(rows) => <OpportunitiesInner remoteOpps={rows} />}
    </RemoteBoundary>
  );
};

const OpportunitiesInner = ({ remoteOpps }: { remoteOpps: Opportunity[] }) => {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();

  // After creating a deal, OPEN it. Previously both create flows closed their
  // modal and left the user on the list, where the grid's reload signal made
  // the whole table visibly refetch — which read as "it threw my work away
  // and went back to all opportunities" rather than "it saved".
  //
  // The list URL rides along, so Back from the new deal returns to the view
  // they were filtering when they hit New, not a bare list.
  const openCreatedDeal = (opp: { id?: string } | null | undefined) => {
    if (!opp?.id) return;   // never navigate to /deals/undefined
    navigate(`/deals/${opp.id}`, returnToState(location));
  };
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const canCreate = canWritePipeline(user?.role);
  // Narrower than create, deliberately: importing pipeline writes TCV
  // straight into weighted pipeline and forecast, so it stays admin-only
  // (mirrors `_IMPORT_ROLES` in bulk_import_service.py).
  const canImportOpps = canImport('opportunity', user?.role);
  const [showImport, setShowImport] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  // POPULATION counts from the server (2026-08-21). The header and the board
  // columns counted the fetched array, capped at page_size=200, so a 483-deal
  // book showed 200. Same react-query key the KPI strip uses, so it is served
  // from cache rather than a second request.
  const boardState = useRemoteData(
    ['kpis', 'opportunities', kpiRangeKey({ period: 'quarter' })],
    () => EntityKpis.opportunities({ period: 'quarter' }),
  );
  const board = boardState.status === 'ok' ? boardState.data.board : undefined;
  // "Needs you now" is opt-in: hidden until the user opens it from the header,
  // and dismissible. Default closed so the page opens on the data, not a queue.
  // Deal analytics panel — owned HERE so its trigger can sit with the other
  // header actions (mirrors Leads; see OpportunitiesGrid.analyticsOpen).
  const [showOppAnalytics, setShowOppAnalytics] = useState(false);
  const [showNeedsAttention, setShowNeedsAttention] = useState(false);
  const [selectedOpp, setSelectedOpp] = useState<string | null>(null);
  const [view, setView] = useState<'board' | 'list'>('list');
  const [dragOverStage, setDragOverStage] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  // C-7 — shared close dialog (non-null = open with that outcome) and
  // shared edit drawer. Both components are the same ones the canonical
  // Deal Workspace uses; the panel merely opens them.
  const [closeDialogOutcome, setCloseDialogOutcome] = useState<CloseOutcome | null>(null);
  const [showEditDrawer, setShowEditDrawer] = useState(false);
  // ─── Activity Timeline + Log Activity (side panel) ─────────────────
  // Bumps on every successful Log Activity so the inline timeline
  // re-fetches and shows the newly logged entry immediately.
  const [showLogActivity, setShowLogActivity] = useState(false);
  const [activityRefreshKey, setActivityRefreshKey] = useState(0);
  useEffect(() => { setActivityRefreshKey(0); }, [selectedOpp]);
  // BUG-004 — auto-open create modal when Pipeline → "New Deal" sends us here
  // with ?create=1. Strip the flag after opening so refreshing doesn't keep
  // reopening it.
  const [showCreateModal, setShowCreateModal] = useState(false);
  // Bumped after a create so the server-driven grid refetches (new deal visible).
  const [gridReload, setGridReload] = useState(0);
  // Refetch the server-driven List grid (['opportunities','grid',…]) + the
  // page list after any mutation — the board updates optimistically via
  // setAllOpportunities, but the grid is a separate query that otherwise
  // showed stale data after edits/stage-changes/closes.
  const invalidateOpps = useInvalidateEntity('opportunities');
  // Quick Create is the default one-screen path; the wizard is the "guided"
  // fallback (all fields + inline account/offering creation).
  const [showQuickCreate, setShowQuickCreate] = useState(false);
  useEffect(() => {
    if (searchParams.get('create') === '1') {
      setShowCreateModal(true);
      const p = new URLSearchParams(searchParams);
      p.delete('create');
      setSearchParams(p, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [allOpportunities, setAllOpportunities] = useState<Opportunity[]>(remoteOpps);
  const [regressionAsk, setRegressionAsk] = useState<{ oppId: string; targetStage: string } | null>(null);

  useEffect(() => {
    setAllOpportunities(remoteOpps);
  }, [remoteOpps]);

  // Search hits the SERVER, then merges what it finds into the loaded page.
  //
  // The list fetch asks for page_size: 200, the server's hard maximum. Past 200
  // deals the rest of the pipeline was simply not in the browser, and because
  // the filter below runs over `allOpportunities` in memory, those deals could
  // not be searched, selected or opened AT ALL — the record existed and its own
  // endpoint returned it. Identical defect to the Leads page; same shape of fix.
  //
  // This does NOT make the grid server-paginated (rule 10's full fix) — the
  // decks, board and counts still render one page. It makes every deal
  // REACHABLE, which is the part that was broken.
  useEffect(() => {
    const term = searchTerm.trim();
    if (term.length < 2) return;   // 1 char matches half the pipeline
    let cancelled = false;
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const resp = await OpportunitiesApi.list({ q: term, page_size: 200 });
          if (cancelled) return;
          const found = unwrapList(resp, toOpportunity);
          setAllOpportunities((prev) => {
            const known = new Set(prev.map((o) => o.id));
            const fresh = found.filter((o) => !known.has(o.id));
            return fresh.length ? [...prev, ...fresh] : prev;
          });
        } catch {
          // A failed search must not break typing or blank the board.
        }
      })();
    }, 300);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [searchTerm]);

  // ─── Deck filter — URL-persisted as ?filter= so the active deck
  //    survives navigation back from a deal page. Same shape as the
  //    Pipeline page's filter. 'all' clears.
  // Account deep-link filter — set when arriving from an account's "View all
  // opportunities" (so a 150-deal account can actually reach all 150). Applied
  // server-side by the grid; a banner lets the user clear it.
  const accountFilter = searchParams.get('account_id') || undefined;
  const clearAccountFilter = () => {
    const p = new URLSearchParams(searchParams);
    p.delete('account_id');
    setSearchParams(p, { replace: true });
  };
  // ─── KPI-drill windows. A period-scoped tile ("4 due to close this quarter")
  //    must land on exactly the deals it counted, so it drills with a DATE
  //    window rather than a stage. Previously it drilled to `?filter=closing`
  //    — the Closing STAGE — and the landing count (3) disagreed with the tile
  //    (4), because one deal due this quarter sat in Proposing. Two lenses, two
  //    different questions; these params carry the tile's own lens through.
  const closeFrom = searchParams.get('close_date_from') || undefined;
  const closeTo = searchParams.get('close_date_to') || undefined;
  const outcomeFrom = searchParams.get('outcome_from') || undefined;
  const outcomeTo = searchParams.get('outcome_to') || undefined;
  // open_only comes along because the "closing" tile counts OPEN deals only —
  // a decided deal whose close date sits in the window is not "due to close".
  const openOnly = searchParams.get('open_only') || undefined;
  // Region + promise arrive from the Revenue Attainment cards, which narrow by
  // region and (for the weighted forecast) by promise. The GRID already
  // forwards both as facets; only this URL read was missing, so a link
  // carrying them used to show an unfiltered list that looked filtered.
  const regionId = searchParams.get('region_id') || undefined;
  const hasPromise = searchParams.get('has_promise') || undefined;
  const offeringId = searchParams.get('service_offering_id') || undefined;
  // Added 2026-12-09 for the Forecast roll-up's "see this person's deals"
  // link. It is READ here as well as emitted by the drill builder, because a
  // param this page does not read is silently dropped — the link would show
  // everyone's deals under a heading naming one person.
  const ownerUserId = searchParams.get('owner_user_id') || undefined;
  const drillFacets: Record<string, string> = {
    ...(closeFrom ? { close_date_from: closeFrom } : {}),
    ...(closeTo ? { close_date_to: closeTo } : {}),
    ...(outcomeFrom ? { outcome_from: outcomeFrom } : {}),
    ...(outcomeTo ? { outcome_to: outcomeTo } : {}),
    ...(openOnly ? { open_only: openOnly } : {}),
    ...(regionId ? { region_id: regionId } : {}),
    ...(hasPromise ? { has_promise: hasPromise } : {}),
    ...(offeringId ? { service_offering_id: offeringId } : {}),
    ...(ownerUserId ? { owner_user_id: ownerUserId } : {}),
  };
  const hasDrill = Object.keys(drillFacets).length > 0;
  const clearDrill = () => {
    const p = new URLSearchParams(searchParams);
    // Driven off the SHARED vocabulary, never a hand-typed list: unknown
    // params survive every setSearchParams call on this page, so a clear that
    // missed one would drop the visible date chip and leave an invisible
    // region narrowing applied. `account_id`, `filter` and `heat` keep their
    // own clearers, so they are excluded here.
    DRILL_CHIP_PARAMS.forEach((k) => p.delete(k));
    setSearchParams(p, { replace: true });
  };

  // Externally-applied filters (an account deep-link, or a KPI drill-through)
  // belong in the grid's FILTER ROW, beside Stage/Filters/Columns — not in their
  // own banner. They previously rendered as flex children of the horizontal
  // `flex gap-6` body row, so each became a stretched column beside the grid: a
  // tall, mostly-empty box holding one sentence.
  // COMPOSED, not a ternary chain. The chain fell through to "Open deals
  // only" for any drill it did not recognise — so a region narrowing was
  // described by a label that never mentioned the region. Each clause names
  // exactly one narrowing, and the region clause matters most: the grid lets
  // an external facet win over the user's own Region picker, so the chip is
  // the only thing on screen that says why their pick is being ignored.
  const drillClauses: string[] = [
    // LEADS the chip, because it is the narrowing a reader is least likely to
    // guess: the Owner picker in `Filters` stays blank under an external
    // facet (the facet wins without writing itself back into the control), so
    // without this clause a one-person list from the Forecast roll-up looked
    // exactly like everybody's deals. It says "One owner" rather than the
    // person's name on purpose -- the page holds no row data to resolve a
    // name from, and the directory call that could is role-gated (a rep gets
    // a 403, which is the Forecast "Unknown user" bug one page over). The
    // Owner COLUMN already names them on every row.
    ...(ownerUserId ? ['One owner'] : []),
    ...(closeFrom || closeTo
      ? [`Due to close ${formatDate(closeFrom)} – ${formatDate(closeTo)}`] : []),
    ...(outcomeFrom || outcomeTo
      ? [`Decided ${formatDate(outcomeFrom)} – ${formatDate(outcomeTo)}`] : []),
    ...(regionId ? [regionId === 'unassigned' ? 'No region' : 'One region'] : []),
    ...(offeringId ? ['One service offering'] : []),
    ...(hasPromise === 'true' ? ['with a promise'] : []),
    ...(hasPromise === 'false' ? ['without a promise'] : []),
    ...(openOnly ? ['open only'] : []),
  ];
  const drillSummary = drillClauses.join(' · ') || 'Filtered';
  const drillTitle = `Showing ${drillClauses.join(', ') || 'a filtered set'}.`;
  const appliedFilterChips = (accountFilter || hasDrill) ? (
    <>
      {accountFilter && (
        <FilterChip
          label="One account"
          title="Filtered to one account's opportunities."
          onClear={clearAccountFilter}
        />
      )}
      {hasDrill && (
        <FilterChip label={drillSummary} title={drillTitle} onClear={clearDrill} />
      )}
    </>
  ) : undefined;

  const filter: OpportunityFilter = (searchParams.get('filter') as OpportunityFilter) || 'all';
  const setFilter = (next: OpportunityFilter) => {
    const p = new URLSearchParams(searchParams);
    if (next === 'all') p.delete('filter');
    else p.set('filter', next);
    setSearchParams(p, { replace: true });
  };

  // The external facets the grid is handed: the pipeline chip's, then the URL
  // drill's (the drill wins — it is the more specific request).
  //
  // `open_only=true` is translated into the four OPEN STAGES here, because it
  // is the one drill param with no control behind it: the Stage box sat blank
  // while the list was narrowed, and saving a view dropped the narrowing in
  // silence (reported 2026-12-09). The two are the SAME set — `toApiParams`
  // derives `open_only` straight back from an open-stage selection — so this
  // changes which rows come back not at all, and changes everything about
  // whether a reader can see, clear and keep the narrowing.
  //
  // NOT done when the pipeline chip already picked a stage: that selection is
  // NARROWER, and a drill must never widen what the reader chose.
  const externalGridFacets: Record<string, string> = (() => {
    const funnel = oppFunnelFacets(filter);
    const merged = { ...funnel, ...drillFacets };
    if (openOnly && !funnel.stage) {
      delete merged.open_only;
      merged.stage = OPEN_STAGE_VALUES;
    }
    return merged;
  })();

  // ─── Heat filter — cross-cutting dimension that stacks ON TOP of the
  //    deck filter. URL-persisted as ?heat= so "Qualifying + Hot" combos
  //    survive a reload. Driven by the heat chips in the toolbar.
  type HeatFilter = 'all' | 'sizzling' | 'hot' | 'warm' | 'cold' | 'comatose';
  const heatFilter: HeatFilter = (searchParams.get('heat') as HeatFilter) || 'all';
  const setHeatFilter = (next: HeatFilter) => {
    const p = new URLSearchParams(searchParams);
    if (next === 'all') p.delete('heat');
    else p.set('heat', next);
    setSearchParams(p, { replace: true });
  };

  // ─── At-risk roster — agent-flagged deals from the leadership
  //    dashboard endpoint. Powers the "At-Risk" cross-cutting tile.
  //
  //    Only fetched for roles that can see the leadership dashboard;
  //    for everyone else the request would trigger the global 403 toast
  //    (the tile itself silently falls back to 0).
  const atRiskState = useRemoteData<{ id: string; heat?: string }[]>(
    ['reports', 'at-risk-list'],
    async () => {
      const dash = await ReportsApi.salesLeaderDashboard() as { at_risk?: { id: string; heat?: string }[] };
      return Array.isArray(dash.at_risk) ? dash.at_risk : [];
    },
    { enabled: canViewLeaderReports(user?.role) },
  );
  const atRiskIds = useMemo(() => {
    if (atRiskState.status !== 'ok' && atRiskState.status !== 'partial') {
      return new Set<string>();
    }
    return new Set(atRiskState.data.map((r) => r.id));
  }, [atRiskState]);

  // ─── Apply deck filter + search term + heat filter ─────────────────────────
  const filtered = useMemo(() => {
    const term = searchTerm.toLowerCase();
    return allOpportunities.filter((o) => {
      // Text search first.
      if (term && !o.name.toLowerCase().includes(term) && !o.company.toLowerCase().includes(term)) {
        return false;
      }
      // Heat filter — cross-cutting; stacks on top of the deck filter so
      // the user can drill into e.g. "Qualifying + Hot" at once.
      if (heatFilter !== 'all' && (o.heat ?? 'cold') !== heatFilter) {
        return false;
      }
      // Deck filter — mirrors OpportunityPipeline's signal definitions.
      const isTerminal = o.stage === 'closed_won' || o.stage === 'closed_lost';
      switch (filter) {
        case 'all':
          return true;
        case 'qualifying':
        case 'developing':
        case 'proposing':
        case 'closing':
        case 'closed_won':
        case 'closed_lost':
          return o.stage === filter;
        case 'hot':
          return o.heat === 'hot' && !isTerminal;
        case 'high_prob':
          return o.probability >= 70 && !isTerminal;
        case 'stale':
          return o.daysInStage > 14 && !isTerminal;
        case 'at_risk':
          return atRiskIds.has(o.id);
        default:
          return true;
      }
    });
  }, [allOpportunities, searchTerm, filter, heatFilter, atRiskIds]);

  // True when the board shows everything — the only case where a population
  // count belongs in a column header.
  const boardUnfiltered = !searchTerm.trim() && filter === 'all' && heatFilter === 'all';

  const selected = allOpportunities.find(o => o.id === selectedOpp);
  // Count of open deals waiting on a next step — drives the header trigger
  // badge, using the SAME predicate the panel lists by (one brain).
  const needsAttentionCount = allOpportunities.filter(isOppWaiting).length;

  // C-7 — the panel no longer carries its own edit implementation. The
  // shared EditDealDrawer (same component as the canonical Deal Workspace)
  // handles TCV/currency/probability/stage/close-date/region/contact/
  // offering/notes. Close the drawer + dialog when switching deals.
  useEffect(() => {
    setShowEditDrawer(false);
    setCloseDialogOutcome(null);
  }, [selectedOpp]);

  // Shared onSaved/onClosed handler — swap the fresh backend record into
  // the local list so the panel and board update instantly.
  const applyFreshRow = (fresh: Opportunity) => {
    setAllOpportunities((curr) => curr.map((o) => (o.id === fresh.id ? fresh : o)));
    invalidateOpps();  // keep the List grid in sync (edit / close / stage)
  };

  // ─── Competitor intelligence (inline-editable in side panel) ──────────
  // null = read mode; string = edit mode with the in-progress draft.
  const [editingCompetitorIntel, setEditingCompetitorIntel] = useState<string | null>(null);
  const [savingCompetitorIntel, setSavingCompetitorIntel] = useState(false);
  const handleSaveCompetitorIntel = async (oppId: string) => {
    if (editingCompetitorIntel === null) return;
    const nextValue = editingCompetitorIntel.trim();
    const prev = allOpportunities;
    // Optimistic local update so the panel reflects the save instantly.
    setAllOpportunities((curr) => curr.map((o) =>
      o.id === oppId ? { ...o, competitorIntel: nextValue || null } : o
    ));
    setSavingCompetitorIntel(true);
    try {
      const saved = await OpportunitiesApi.updateDetails(oppId, {
        competitor_intel: nextValue || null,
      });
      const real = toOpportunity(saved as Record<string, unknown>);
      setAllOpportunities((curr) => curr.map((o) => (o.id === oppId ? real : o)));
      invalidateOpps();
      setEditingCompetitorIntel(null);
      toast.success('Competitor intelligence saved');
    } catch (err) {
      setAllOpportunities(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to save')
        : 'Failed to save';
      toast.error(msg);
    } finally {
      setSavingCompetitorIntel(false);
    }
  };

  // Reset competitor-intel edit state whenever the user opens a different
  // deal in the side panel — prevents stale draft text bleeding between
  // panels.
  useEffect(() => { setEditingCompetitorIntel(null); }, [selectedOpp]);

  // ─── Heat change (side-panel deal-temperature picker) ───────────────────
  // POST /opportunities/{id}/heat takes the enum value and audits the
  // change. Single-tap UX — no edit-draft staging needed. Optimistic with
  // full rollback on any failure.
  const [savingHeat, setSavingHeat] = useState(false);
  const handleHeatChange = async (oppId: string, nextHeat: string) => {
    const target = allOpportunities.find((o) => o.id === oppId);
    if (!target || target.heat === nextHeat) return;
    const prev = allOpportunities;
    setAllOpportunities((curr) => curr.map((o) =>
      o.id === oppId ? { ...o, heat: nextHeat } : o
    ));
    setSavingHeat(true);
    try {
      const saved = await OpportunitiesApi.changeHeat(oppId, nextHeat);
      const real = toOpportunity(saved as Record<string, unknown>);
      setAllOpportunities((curr) => curr.map((o) => (o.id === oppId ? real : o)));
      invalidateOpps();
      toast.success(`Heat set to ${nextHeat}`);
    } catch (err) {
      setAllOpportunities(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to update heat')
        : 'Failed to update heat';
      toast.error(msg);
    } finally {
      setSavingHeat(false);
    }
  };

  // Kanban drag-drop on the board view — mirrors Pipeline.tsx. Only
  // the 4 in-flight stages are drop targets; closed deals must go
  // through Mark Won / Mark Lost.
  const handleOppDragStart = (e: React.DragEvent<HTMLDivElement>, opp: Opportunity) => {
    e.dataTransfer.setData('text/plain', opp.id);
  };
  const handleOppDrop = async (e: React.DragEvent, targetStage: string) => {
    e.preventDefault();
    setDragOverStage(null);
    const oppId = e.dataTransfer.getData('text/plain');
    if (!oppId) return;
    const target = allOpportunities.find((o) => o.id === oppId);
    if (!target || target.stage === targetStage) return;
    if (targetStage === 'closed_won' || targetStage === 'closed_lost') {
      toast.error('Use Mark Won / Mark Lost from the side panel for closed stages.');
      return;
    }
    // Backward moves are governed — the server refuses them without a
    // recorded reason. Route through the shared PromptDialog instead of
    // 4xx-failing the drop.
    if (isStageRegression(target.stage, targetStage)) {
      setRegressionAsk({ oppId, targetStage });
      return;
    }
    const prev = allOpportunities;
    setAllOpportunities((curr) => curr.map((o) =>
      o.id === oppId ? { ...o, stage: targetStage as Opportunity['stage'], daysInStage: 0 } : o
    ));
    try {
      const saved = await OpportunitiesApi.changeStage(oppId, targetStage);
      const real = toOpportunity(saved as Record<string, unknown>);
      setAllOpportunities((curr) => curr.map((o) => (o.id === oppId ? real : o)));
      invalidateOpps();
      toast.success(`Moved to ${targetStage.replace('_', ' ')}`);
    } catch (err) {
      setAllOpportunities(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Stage change failed')
        : 'Stage change failed';
      toast.error(msg);
    }
  };

  const confirmRegression = async (reason: string) => {
    if (!regressionAsk) return;
    const { oppId, targetStage } = regressionAsk;
    setRegressionAsk(null);
    const prev = allOpportunities;
    setAllOpportunities((curr) => curr.map((o) =>
      o.id === oppId ? { ...o, stage: targetStage as Opportunity['stage'], daysInStage: 0 } : o
    ));
    try {
      const saved = await OpportunitiesApi.changeStage(oppId, targetStage, reason);
      const real = toOpportunity(saved as Record<string, unknown>);
      setAllOpportunities((curr) => curr.map((o) => (o.id === oppId ? real : o)));
      invalidateOpps();
      toast.success(`Moved back to ${targetStage.replace('_', ' ')} (reason recorded)`);
    } catch (err) {
      setAllOpportunities(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Stage change failed')
        : 'Stage change failed';
      toast.error(msg);
    }
  };

  const handleDeleteOpp = () => {
    if (!selected || !isAdmin) return;
    setShowDeleteConfirm(true);
  };

  const submitDeleteOpp = async () => {
    if (!selected || !isAdmin) return;
    const oppId = selected.id;
    const prevList = allOpportunities;
    setDeleting(true);
    // Optimistic — drop from local list + close the panel.
    setAllOpportunities((prev) => prev.filter((o) => o.id !== oppId));
    setSelectedOpp(null);
    try {
      await OpportunitiesApi.delete(oppId);
      setShowDeleteConfirm(false);
      toast.success('Opportunity deleted');
    } catch (err) {
      setAllOpportunities(prevList);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to delete')
        : 'Failed to delete';
      toast.error(msg);
    } finally {
      setDeleting(false);
    }
  };

  // Active filter chip — copy that describes what the user is looking at.
  const activeFilterLabel: Record<OpportunityFilter, string> = {
    all: '',
    qualifying: 'Qualifying',
    developing: 'Developing',
    proposing: 'Proposing',
    closing: 'Closing',
    closed_won: 'Closed-Won',
    closed_lost: 'Closed-Lost',
    hot: 'Hot heat',
    high_prob: 'High probability (≥70%)',
    stale: 'Stale (>14d)',
    at_risk: 'At-Risk (agent-flagged)',
  };

  return (
    <div className="space-y-6">
      {/* Header — title + summary stat + create button, on the shared DS header. */}
      <PageHeader
        title="Opportunities"
        className="mb-0"
        description={
          <>
            {/* Population figures from the server (2026-08-21). This line used
                to count and sum the fetched array — capped at page_size=200 —
                so a 483-deal book read "200 deals · across the first 200
                deals". Labelled, but still the wrong number in the place a
                reader looks first. */}
            {(board?.all ?? allOpportunities.length)} deal{(board?.all ?? allOpportunities.length) === 1 ? '' : 's'} ·{' '}
            {formatCurrencyShort(board?.total_tcv ?? allOpportunities.reduce((s, o) => s + o.value, 0))}
            {board
              ? ' total contract value'
              : (allOpportunities.length >= 200 ? ' across the first 200 deals' : ' total contract value')}
          </>
        }
        actions={
          <>
            {/* Analytics + attention pair — ONE shared implementation with
                Leads (PageHeaderActions), tinted so they read as actions
                rather than page chrome. */}
            <AnalyticsAction
              label="Opportunity analytics"
              icon={BarChart3}
              onClick={() => setShowOppAnalytics(true)}
            />
            <NeedsAttentionAction
              count={needsAttentionCount}
              open={showNeedsAttention}
              onClick={() => setShowNeedsAttention((v) => !v)}
              title="Open deals at risk on time or momentum"
            />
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
            {canImportOpps && (
              <button
                onClick={() => setShowImport(true)}
                className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-card px-3.5 text-sm font-semibold hover:bg-accent"
                title="Import opportunities from a CSV or Excel file"
              >
                <Upload className="h-4 w-4" /> Import
              </button>
            )}
            {canCreate && (
              <button
                onClick={() => setShowQuickCreate(true)}
                className="inline-flex h-9 items-center gap-2 rounded-lg gradient-primary px-4 text-sm font-semibold text-primary-foreground shadow-glow transition-all hover:brightness-105"
              >
                <Plus className="h-4 w-4" /> New Opportunity
              </button>
            )}
          </>
        }
      />

      {/* Funnel — ALWAYS visible, never buried behind the view toggle. List
          shows the compact funnel (chips filter the grid below) + a slim rates
          row (win rate / closing / won — what the funnel can't show); Board
          renders the full interactive pipeline. */}
      {view === 'list' && (
        <div className="space-y-3 rounded-xl border border-border bg-card px-3 py-2.5">
          {/* Insights on top (timeline-driven). */}
          <EntityKpiStrip entity="opportunities" variant="rates" columns={3} dense />
          {/* Funnel filter at the BOTTOM — the clickable filter sits right above
              the grid it filters (current pipeline; period lives on the insights). */}
          <div className="border-t border-border pt-3">
            <div className="mb-2 flex flex-wrap items-baseline gap-x-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Deal pipeline</h3>
              <span className="text-xs text-muted-foreground/70">click a stage to filter the list below</span>
            </div>
            <OpportunityPipeline opps={allOpportunities} counts={board} filter={filter} onFilterChange={setFilter} atRiskIds={atRiskIds} compact />
          </div>
        </div>
      )}

      {/* "Needs you now" — opt-in queue of open deals at risk on time or
          momentum. Opens the Deal Workspace (governed actions live there).
          Mirrors the Leads page placement. */}
      {showNeedsAttention && (
        <OppNeedsAttentionPanel
          opps={allOpportunities}
          onOpen={(id) => navigate(`/deals/${id}`)}
          onClose={() => setShowNeedsAttention(false)}
        />
      )}

      {/* BOARD-ONLY: the deck pills set the page `filter`, which drives the
          client-side Board (`filtered`). The List view is the server-driven
          grid with its OWN keyword + Stage/Heat facets sitting right above it —
          it does not read the page `filter`, so in List these pills were dead
          controls whose "effect" (if any) was a scroll away. One view, one
          filter system; List keeps its working filters adjacent to the grid.
          (Same fix already applied to Leads.) */}
      {view === 'board' && (
        <OpportunityPipeline
          opps={allOpportunities}
          counts={board}
          filter={filter}
          onFilterChange={setFilter}
          atRiskIds={atRiskIds}
          compact={false}
        />
      )}

      {/* Toolbar — split layout: search on the LEFT half, heat-filter
          chips on the RIGHT half. Heat chips stack on top of the deck
          filter (e.g. "Qualifying" deck + "Hot" chip narrows to hot
          qualifying deals). Click an active chip to clear.

          BOARD-ONLY: these controls drive the client-side `filtered` set
          the board renders. The List grid has its own server-driven
          toolbar (keyword + facets + export) — showing both stacked two
          search boxes where one silently did nothing (the "clutter"
          finding). One view, one filter system. */}
      {view === 'board' && (
      <>
      <div className="flex flex-col gap-2 lg:flex-row lg:items-stretch lg:gap-3">
        <div className="relative lg:flex-1 lg:min-w-0">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            placeholder="Search by deal name or account…"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="h-10 w-full rounded-lg border border-input bg-background pl-9 pr-4 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
        </div>
        <div className="flex items-center gap-1.5 lg:flex-1 lg:justify-end">
          <span className="hidden text-xs font-semibold uppercase tracking-wide text-muted-foreground sm:inline mr-1">
            Heat
          </span>
          {(['sizzling', 'hot', 'warm', 'cold', 'comatose'] as const).map((h) => {
            const isActive = heatFilter === h;
            return (
              <button
                key={h}
                type="button"
                onClick={() => setHeatFilter(isActive ? 'all' : h)}
                title={`Filter to ${h} deals${isActive ? ' (click to clear)' : ''}`}
                className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-all hover:-translate-y-0.5 ${
                  isActive
                    ? `${HEAT_CHIP_TONE[h]} shadow-md scale-[1.04] ring-2 ring-current/40`
                    : 'border-border bg-card text-muted-foreground hover:border-foreground/40 hover:text-foreground'
                }`}
              >
                <span className="capitalize">{h}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Active-filter chips + result count — a secondary toolbar line. */}
      <div className="flex flex-wrap items-center gap-2 -mt-1">
        {filter !== 'all' && (
          <div className="inline-flex items-center gap-2 rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs text-primary">
            <span className="text-xs uppercase tracking-wide">Deck:</span>
            <span className="font-medium">{activeFilterLabel[filter]}</span>
            <button
              onClick={() => setFilter('all')}
              className="ml-1 rounded p-0.5 hover:bg-primary/10"
              aria-label="Clear deck filter"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}
        {heatFilter !== 'all' && (
          <div className="inline-flex items-center gap-2 rounded-lg border border-primary/30 bg-primary/5 px-3 py-1 text-xs text-primary">
            <span className="text-xs uppercase tracking-wide">Heat:</span>
            <span className="font-medium capitalize">{heatFilter}</span>
            <button
              onClick={() => setHeatFilter('all')}
              className="ml-1 rounded p-0.5 hover:bg-primary/10"
              aria-label="Clear heat filter"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}
        <div className="ml-auto text-xs text-muted-foreground tabular-nums">
          {filtered.length} result{filtered.length === 1 ? '' : 's'}
        </div>
      </div>
      </>
      )}

      <div className="flex gap-6 min-h-[calc(100vh-22rem)]">
        {/* Body — either the rich card list (default) or a kanban
            board grouped by stage. Drag-and-drop on the board calls
            changeStage. Closed deals are excluded from the board
            columns; use Mark Won / Mark Lost on the side panel for
            those terminal transitions.

            min-h-[calc(100vh-22rem)] on the parent ensures the board
            columns + side panel stretch to fill the viewport rather
            than collapsing to their content height (which left an
            empty band at the bottom on lightly-populated columns). */}
        {view === 'board' ? (() => {
          // Clicking a stage deck focuses the board to that single
          // full-width column; otherwise all four show. Equal-width panels
          // (1fr grid) each with a stage header for clear progression.
          // Active stages always render as the default 4-column board.
          // Terminal stages (closed_won/closed_lost) are NOT shown by
          // default — they only appear as a focused single column when
          // the user explicitly clicks the won/lost deck chip.
          const activeBoardStages: Opportunity['stage'][] = ['qualifying', 'developing', 'proposing', 'closing'];
          const allFocusableStages: Opportunity['stage'][] = [...activeBoardStages, 'closed_won', 'closed_lost'];
          const focusOppStage = allFocusableStages.includes(filter as Opportunity['stage']) ? (filter as Opportunity['stage']) : null;
          const stagesToRender = focusOppStage ? [focusOppStage] : activeBoardStages;
          return (
          <div className={`flex-1 grid auto-rows-fr gap-3 pb-4 ${
            focusOppStage ? 'grid-cols-1' : 'grid-cols-1 sm:grid-cols-2 lg:grid-cols-4'
          }`}>
            {stagesToRender.map((stage) => {
              const colOpps = filtered.filter((o) => o.stage === stage);
              // Unfiltered board ⇒ the population count (the array is one
              // page). Filtered ⇒ the filtered subset, because that is what the
              // user asked to see; substituting a population number there would
              // be a different kind of lie.
              const colCount = boardUnfiltered
                ? (board?.stages?.[stage] ?? colOpps.length)
                : colOpps.length;
              return (
                <div
                  key={stage}
                  className={`flex flex-col rounded-xl border border-border bg-muted/20 p-3 transition-all ${dragOverStage === stage ? 'ring-2 ring-primary/40 bg-primary/5' : ''}`}
                  onDragOver={(e) => { e.preventDefault(); setDragOverStage(stage); }}
                  onDragLeave={() => setDragOverStage(null)}
                  onDrop={(e) => handleOppDrop(e, stage)}
                >
                  <div className="mb-3 flex items-center gap-2">
                    <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${stageColors[stage]}`}>{stageLabels[stage]}</span>
                    <span className="ml-auto rounded-full bg-secondary px-2 py-0.5 text-xs font-semibold tabular-nums text-muted-foreground">{colCount}</span>
                  </div>
                  <div className="space-y-2.5 min-h-[120px] flex-1">
                    <AnimatePresence>
                      {colOpps.map((opp) => {
                        const isFlagged = atRiskIds.has(opp.id);
                        const isHot = opp.heat === 'hot';
                        return (
                          <motion.div
                            key={opp.id}
                            draggable
                            onDragStart={(e) => handleOppDragStart(e, opp)}
                            onClick={() => setSelectedOpp(selectedOpp === opp.id ? null : opp.id)}
                            initial={{ opacity: 0, y: 8 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, scale: 0.95 }}
                            transition={{ duration: 0.18 }}
                            className={`group cursor-grab active:cursor-grabbing rounded-xl border bg-card p-3 shadow-card transition-all hover:-translate-y-0.5 hover:shadow-glow ${
                              selectedOpp === opp.id ? 'border-primary ring-2 ring-primary/20' : 'border-border hover:border-primary/40'
                            }`}
                          >
                            <div className="flex items-start gap-2">
                              <div className="min-w-0 flex-1">
                                {/* Row 1: deal name only — always single line.
                                    Truncation happens on overflow so every
                                    card has a predictable header height. */}
                                {/* `title` so a truncated name is still
                                    readable on hover. The grid's name column
                                    has carried one all along; the board and
                                    card views did not, which made the full
                                    name unreachable by any means here. */}
                                <p className="truncate text-sm font-semibold" title={opp.name}>{opp.name}</p>
                                {/* Row 2: badges — at-risk + heat chip on a
                                    dedicated line so card heights stay uniform
                                    regardless of badge count (previous flex-wrap
                                    layout pushed badges to row 2 only on some
                                    cards, making rows misalign across columns). */}
                                <div className="mt-1 flex items-center gap-1.5">
                                  {isFlagged && (
                                    <span className="shrink-0 inline-flex items-center gap-0.5 rounded-full bg-destructive/10 px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide text-destructive">
                                      <AlertCircle className="h-2.5 w-2.5" /> at-risk
                                    </span>
                                  )}
                                  {/* Interactive heat chip — always renders the
                                      current temperature so the board is scannable
                                      at a glance, and tapping it opens a 5-option
                                      picker without leaving the board view. */}
                                  <Popover>
                                    <PopoverTrigger asChild>
                                      <button
                                        type="button"
                                        onClick={(e) => e.stopPropagation()}
                                        title="Change deal heat"
                                        className={`shrink-0 inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide transition-all hover:brightness-110 ${HEAT_CHIP_TONE[opp.heat ?? 'cold']}`}
                                      >
                                        {opp.heat ?? 'cold'}
                                      </button>
                                    </PopoverTrigger>
                                    <PopoverContent
                                      align="start"
                                      className="w-44 p-1"
                                      onClick={(e) => e.stopPropagation()}
                                    >
                                      <p className="px-2 py-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                                        Set deal heat
                                      </p>
                                      {(['sizzling', 'hot', 'warm', 'cold', 'comatose'] as const).map((h) => {
                                        const isCurrent = (opp.heat ?? 'cold') === h;
                                        return (
                                          <button
                                            key={h}
                                            type="button"
                                            onClick={(e) => {
                                              e.stopPropagation();
                                              if (!isCurrent) handleHeatChange(opp.id, h);
                                            }}
                                            disabled={savingHeat || isCurrent}
                                            className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-xs transition-colors disabled:cursor-not-allowed ${
                                              isCurrent ? 'bg-accent font-semibold' : 'hover:bg-accent'
                                            }`}
                                          >
                                            <span className="capitalize">{h}</span>
                                            {isCurrent && <Check className="ml-auto h-3 w-3 text-primary" />}
                                          </button>
                                        );
                                      })}
                                    </PopoverContent>
                                  </Popover>
                                </div>
                                <p className="truncate text-xs text-muted-foreground">{opp.company}</p>
                              </div>
                              <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
                            </div>
                            <div className="mt-2 flex items-baseline justify-between gap-2">
                              <span className="text-base font-bold text-primary tabular-nums">{formatCurrencyShort(opp.value, opp.currency)}</span>
                              <span className="text-xs text-muted-foreground">{opp.currency}</span>
                            </div>
                            <div className="mt-2 flex items-center gap-2">
                              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary">
                                <div className="h-full rounded-full gradient-primary transition-[width] duration-500" style={{ width: `${Math.max(0, Math.min(100, opp.probability))}%` }} />
                              </div>
                              <span className="text-xs font-semibold text-primary tabular-nums">{opp.probability}%</span>
                            </div>
                            <div className="mt-2 flex items-center justify-between text-xs text-muted-foreground">
                              <span className="inline-flex items-center gap-1 truncate"><User className="h-3 w-3 shrink-0" /> {opp.owner}</span>
                              {opp.daysInStage > 14 && (
                                <span className="inline-flex items-center gap-1 shrink-0 text-warning">
                                  <Sparkles className="h-3 w-3" /> {opp.daysInStage}d
                                </span>
                              )}
                            </div>
                          </motion.div>
                        );
                      })}
                    </AnimatePresence>
                    {colOpps.length === 0 && (
                      <p className="rounded-lg border border-dashed border-border bg-muted/10 p-3 text-center text-xs text-muted-foreground">
                        Drop deals here
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
          );
        })() : view === 'list' ? (
          // Full-width block so the grid's analytics panel stacks ABOVE the
          // table (not squished beside it as a flex sibling). Mirrors Leads.
          <div className="w-full min-w-0">
            <OpportunitiesGrid
              accountId={accountFilter}
              // The board's currency spread, so the Expected TCV filter can say
              // which currencies it is comparing across rather than implying
              // one. Already fetched above for the KPI strip -- no new request.
              currencyMix={board?.currencies}
              // A link from Today, a dashboard or Revenue Attainment promised a
              // specific set of rows. Tell the grid, so a saved DEFAULT view
              // never silently replaces them.
              deepLinked={Boolean(
                accountFilter || closeFrom || closeTo || outcomeFrom || outcomeTo
                || openOnly || filter !== 'all'
                || Object.keys(drillFacets).length > 0,
              )}
              reloadSignal={gridReload}
              funnelFacets={externalGridFacets}
              appliedFilterChips={appliedFilterChips}
              analyticsOpen={showOppAnalytics}
              onCloseAnalytics={() => setShowOppAnalytics(false)}
            />
          </div>
        ) : (
        <div className="space-y-3 w-full">
          {filtered.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border bg-muted/20 p-8 text-center">
              <Search className="mx-auto mb-2 h-6 w-6 text-muted-foreground" />
              <p className="text-sm font-medium">No deals match your filters</p>
              <p className="mt-1 text-xs text-muted-foreground">
                {filter !== 'all' && (
                  <>
                    Filter active: <strong>{activeFilterLabel[filter]}</strong>.{' '}
                  </>
                )}
                {searchTerm && (
                  <>
                    Search: <strong>"{searchTerm}"</strong>.{' '}
                  </>
                )}
                Clear filters or create a new deal.
              </p>
            </div>
          ) : (
            <AnimatePresence>
              {filtered.map((opp, i) => {
                const isSelected = selectedOpp === opp.id;
                const isTerminal = opp.stage === 'closed_won' || opp.stage === 'closed_lost';
                const isFlagged = atRiskIds.has(opp.id);
                return (
                  <motion.div
                    key={opp.id}
                    initial={{ opacity: 0, y: 10 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -10 }}
                    transition={{ delay: Math.min(i * 0.02, 0.3) }}
                    onClick={() => setSelectedOpp(isSelected ? null : opp.id)}
                    className={`group cursor-pointer rounded-xl border bg-card p-4 shadow-card transition-all hover:-translate-y-0.5 hover:shadow-glow ${
                      isSelected ? 'border-primary shadow-glow ring-2 ring-primary/20' : 'border-border hover:border-primary/40'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <p className="truncate font-semibold" title={opp.name}>{opp.name}</p>
                          {isFlagged && (
                            <span className="shrink-0 inline-flex items-center gap-1 rounded-full bg-destructive/10 px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide text-destructive">
                              <AlertCircle className="h-2.5 w-2.5" /> at-risk
                            </span>
                          )}
                          {opp.heat === 'hot' && !isTerminal && (
                            <span className="shrink-0 inline-flex items-center gap-1 rounded-full bg-destructive/10 px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide text-destructive">
                              <Flame className="h-2.5 w-2.5" /> hot
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-muted-foreground">{opp.company} · {opp.serviceLine}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <div className="text-right">
                          <p className="text-lg font-bold text-primary tabular-nums">{formatCurrencyShort(opp.value, opp.currency)}</p>
                          <p className="text-xs text-muted-foreground">{opp.currency}</p>
                        </div>
                        <Link
                          to={`/deals/${opp.id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="rounded-md p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-accent hover:text-primary group-hover:opacity-100"
                          title="Open full deal page"
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                        </Link>
                      </div>
                    </div>

                    {/* Probability bar — visual cue alongside the % badge. */}
                    <div className="mt-3 flex items-center gap-2">
                      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary">
                        <div
                          className="h-full rounded-full gradient-primary transition-[width] duration-500"
                          style={{ width: `${Math.max(0, Math.min(100, opp.probability))}%` }}
                        />
                      </div>
                      <span className="text-xs font-semibold text-primary tabular-nums">
                        {opp.probability}%
                      </span>
                    </div>

                    <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                      <span className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${stageColors[opp.stage]}`}>
                        {stageLabels[opp.stage]}
                      </span>
                      <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                        <User className="h-3 w-3" /> {opp.owner}
                      </span>
                      {opp.expectedClose && (
                        <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                          <Calendar className="h-3 w-3" /> {formatDate(opp.expectedClose)}
                        </span>
                      )}
                      {opp.daysInStage > 14 && !isTerminal && (
                        <span className="inline-flex items-center gap-1 text-xs text-warning">
                          <AlertCircle className="h-3 w-3" /> {opp.daysInStage}d in stage
                        </span>
                      )}
                    </div>
                  </motion.div>
                );
              })}
            </AnimatePresence>
          )}
        </div>
        )}

        {/* Detail panel — Canvas Overlay.
            Mirrors the Leads drawer: a right-anchored slide-in that
            takes ~40% of the viewport on desktop with a translucent
            backdrop over the list. Was previously a 420px sticky
            sidebar; the wider canvas gives the deal panel enough
            room for Mark Won / Mark Lost, edit forms, activity
            history, and competitor intel without cramping. */}
        {selected && (
          <Sheet open onOpenChange={(o) => { if (!o) setSelectedOpp(null); }}>
            {/* Slide-in canvas — ~40% of viewport on desktop, wider on
                narrower breakpoints so it stays readable. */}
            <SheetContent
              side="right"
              aria-label="Opportunity details"
              className="w-full sm:w-[80vw] md:w-[55vw] lg:w-[40vw] sm:max-w-[700px] gap-0 border-border bg-card p-0 shadow-2xl"
            >
            <div className="h-full overflow-y-auto p-6 sm:p-8 space-y-4">
              <div className="flex items-start justify-between">
                <div>
                  <SheetTitle className="text-lg font-bold">{selected.name}</SheetTitle>
                  <p className="text-sm text-muted-foreground">{selected.company}</p>
                </div>
                <div className="flex items-center gap-1 pr-6">
                  {/* C-7 — deep link to the canonical Deal Workspace. The
                      panel is a peek; the workspace is where the deal's
                      full story (Coach, insights, timeline, close) lives. */}
                  <Link
                    to={`/deals/${selected.id}`}
                    className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/5 px-2 py-1 text-xs font-medium text-primary hover:bg-primary/10"
                    title="Open the full deal workspace"
                  >
                    <ExternalLink className="h-3 w-3" /> Workspace
                  </Link>
                  {/* C-7 — Edit opens the SHARED EditDealDrawer (same
                      component as the Deal Workspace). Hidden for closed
                      deals — immutable for audit integrity (Down-Size is
                      the closed-won TCV path). */}
                  {selected.stage !== 'closed_won' && selected.stage !== 'closed_lost' && (
                    <button
                      onClick={() => setShowEditDrawer(true)}
                      className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent"
                      title="Edit deal details"
                    >
                      <Pencil className="h-3 w-3" /> Edit
                    </button>
                  )}
                  {/* Admin-only delete. Backend re-checks org_admin/super_admin. */}
                  {isAdmin && (
                    <button
                      onClick={handleDeleteOpp}
                      disabled={deleting}
                      className="inline-flex items-center gap-1 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1 text-xs font-medium text-destructive hover:bg-destructive/20 disabled:opacity-50"
                      title="Delete opportunity (admin)"
                    >
                      {deleting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Trash2 className="h-3 w-3" />}
                    </button>
                  )}
                </div>
              </div>

              {/* CLOSE OUTCOME — surfaced at the TOP of the panel so the
                  rep can identify why a closed deal closed at a glance,
                  without having to scroll to the bottom. Only renders for
                  terminal stages; active deals show the Mark Won / Mark
                  Lost actions further down. */}
              {selected.stage === 'closed_won' && (
                <div className="rounded-lg border border-success/30 bg-card dark:bg-success/10 p-3 space-y-2">
                  <div className="inline-flex items-center gap-2 text-xs font-semibold text-success">
                    <Trophy className="h-3.5 w-3.5" /> Closed Won
                  </div>
                  {((selected.closedWonReasons?.length ?? 0) > 0 || selected.closedWonNotes) ? (
                    <div className="space-y-1.5 text-xs">
                      {(selected.closedWonReasons?.length ?? 0) > 0 && (
                        <div className="flex justify-between gap-2">
                          {/* Plural label only when it IS plural — "Reasons" over
                              a single chip reads like something is missing. */}
                          <span className="text-muted-foreground">
                            {selected.closedWonReasons!.length > 1 ? 'Reasons' : 'Reason'}
                          </span>
                          <span className="flex flex-wrap justify-end gap-1">
                            {selected.closedWonReasons!.map((r) => (
                              <span key={r}
                                className="rounded-full border border-border bg-muted/50 px-2 py-0.5 text-[11px] font-medium">
                                {r}
                              </span>
                            ))}
                          </span>
                        </div>
                      )}
                      {selected.closedWonNotes && (
                        <div>
                          <div className="text-muted-foreground mb-0.5">Notes</div>
                          <p className="text-foreground/90 whitespace-pre-wrap">{selected.closedWonNotes}</p>
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="text-xs italic text-muted-foreground">
                      No win-reason captured at close time.
                    </p>
                  )}
                </div>
              )}
              {selected.stage === 'closed_lost' && (
                <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/10 p-3 space-y-2">
                  <div className="inline-flex items-center gap-2 text-xs font-semibold text-destructive">
                    <XCircle className="h-3.5 w-3.5" /> Closed Lost
                  </div>
                  {(selected.closedLostReason || selected.closedLostCompetitor || selected.closedLostNotes) ? (
                    <div className="space-y-1.5 text-xs">
                      {selected.closedLostReason && (
                        <div className="flex justify-between gap-2">
                          <span className="text-muted-foreground">Reason</span>
                          <span className="font-medium text-right">
                            {CLOSED_LOST_REASONS.find((r) => r.value === selected.closedLostReason)?.label
                              ?? selected.closedLostReason}
                          </span>
                        </div>
                      )}
                      {selected.closedLostCompetitor && (
                        <div className="flex justify-between gap-2">
                          <span className="text-muted-foreground">Competitor</span>
                          <span className="font-medium text-right">{selected.closedLostCompetitor}</span>
                        </div>
                      )}
                      {selected.closedLostNotes && (
                        <div>
                          <div className="text-muted-foreground mb-0.5">Notes</div>
                          <p className="text-foreground/90 whitespace-pre-wrap">{selected.closedLostNotes}</p>
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="text-xs italic text-muted-foreground">
                      No loss-reason captured at close time.
                    </p>
                  )}
                </div>
              )}

              {/* Deal Value + Probability — read-only peek; edits go through
                  the shared EditDealDrawer (C-7). */}
              <div className="grid grid-cols-2 gap-3">
                <div className="rounded-lg bg-accent/50 p-3">
                  <p className="text-xs text-muted-foreground mb-1">Deal Value</p>
                  <p className="text-lg font-bold">{formatCurrency(selected.value, selected.currency)}</p>
                </div>
                <div className="rounded-lg bg-accent/50 p-3">
                  <p className="text-xs text-muted-foreground mb-1">Probability</p>
                  <p className="text-lg font-bold">{selected.probability}%</p>
                </div>
              </div>

              {/* DEAL HEAT — single-tap picker for buyer engagement
                  temperature. Backed by POST /opportunities/{id}/heat.
                  Hidden for terminal stages (closed deals don't have a
                  meaningful "current heat"). */}
              {selected.stage !== 'closed_won' && selected.stage !== 'closed_lost' && (
                <div>
                  <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <Flame className="h-3 w-3 text-destructive" />
                    Deal Heat
                  </p>
                  <div className="grid grid-cols-5 gap-1.5">
                    {([
                      // active = solid-filled chip with white text + checkmark
                      // idle   = muted outline, no fill (so the selection is unmistakable)
                      { value: 'sizzling', label: 'Sizzling', activeBg: 'bg-destructive border-destructive text-destructive-foreground', tip: 'Imminent decision (hours/days).' },
                      { value: 'hot',      label: 'Hot',      activeBg: 'bg-destructive/85 border-destructive text-destructive-foreground', tip: 'Buyer actively engaged — meetings happening.' },
                      { value: 'warm',     label: 'Warm',     activeBg: 'bg-warning border-warning text-warning-foreground', tip: 'Some traction but no urgency yet.' },
                      { value: 'cold',     label: 'Cold',     activeBg: 'bg-info border-info text-info-foreground', tip: 'Default — no recent meaningful contact.' },
                      { value: 'comatose', label: 'Comatose', activeBg: 'bg-muted-foreground border-muted-foreground text-background', tip: 'Hasn’t moved in a long time / contact gone dark.' },
                    ] as const).map((h) => {
                      const isActive = (selected.heat ?? 'cold') === h.value;
                      return (
                        <button
                          key={h.value}
                          type="button"
                          onClick={() => handleHeatChange(selected.id, h.value)}
                          disabled={savingHeat}
                          title={h.tip}
                          className={`relative flex flex-col items-center gap-0.5 rounded-md border px-1.5 py-1.5 text-xs font-semibold transition-all hover:-translate-y-0.5 disabled:cursor-wait ${
                            isActive
                              ? `${h.activeBg} shadow-md scale-[1.04]`
                              : 'border-border bg-card text-muted-foreground hover:border-foreground/40 hover:text-foreground'
                          }`}
                        >
                          {isActive && (
                            // Use foreground/background tokens so the badge
                            // stays high-contrast in BOTH themes. The prior
                            // `border-current + Check inherits current`
                            // collapsed to white-on-white in light mode for
                            // sizzling/hot/warm, and dark-on-dark in dark
                            // mode for comatose. ring-2 ring-card gives it
                            // a clean ring against any chip background.
                            <span className="absolute -top-1 -right-1 flex h-3.5 w-3.5 items-center justify-center rounded-full bg-foreground shadow-sm ring-2 ring-card">
                              <Check className="h-2.5 w-2.5 text-background" strokeWidth={3} />
                            </span>
                          )}
                          <span className="leading-tight">{h.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Stage progression — read-only peek; stage moves go through
                  the shared EditDealDrawer or the board drag-drop (C-7). */}
              <div>
                <div className="flex items-center justify-between mb-2">
                  <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <TrendingUp className="h-3 w-3 text-info" />
                    Stage Progression
                  </p>
                </div>
                <div className="flex gap-1">
                  {stageOrder.map((stage, i) => {
                    const stageIndex = stageOrder.indexOf(selected.stage);
                    const isClosed = selected.stage === 'closed_won' || selected.stage === 'closed_lost';
                    return (
                      <div key={stage} className={`h-2 flex-1 rounded-full ${isClosed || i <= stageIndex ? 'gradient-primary' : 'bg-secondary'}`} />
                    );
                  })}
                </div>
                <div className="mt-1 flex justify-between text-xs text-muted-foreground">
                  <span>{stageLabels[selected.stage] ?? selected.stage}</span>
                  <span>{selected.daysInStage} days in stage</span>
                </div>
              </div>


              {/* Team & Ownership */}
              <div>
                <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                  <Users className="h-3 w-3 text-primary" />
                  Deal Team
                </p>
                <div className="space-y-2">
                  <div className="flex items-center gap-2 rounded-lg border border-border p-2">
                    <div className="flex h-7 w-7 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">
                      {selected.owner.split(' ').map(n => n[0]).join('')}
                    </div>
                    <div className="flex-1">
                      <p className="text-xs font-medium">{selected.owner}</p>
                      <p className="text-xs text-muted-foreground">Owner</p>
                    </div>
                  </div>
                  {selected.team.map(member => (
                    <div key={member} className="flex items-center gap-2 rounded-lg border border-border p-2">
                      <div className="flex h-7 w-7 items-center justify-center rounded-full bg-secondary text-xs font-bold">
                        {member.split(' ').map(n => n[0]).join('')}
                      </div>
                      <div className="flex-1">
                        <p className="text-xs font-medium">{member}</p>
                        <p className="text-xs text-muted-foreground">Pre-Sales / Support</p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Competitor Intelligence — inline-editable multi-line text.
                  Persists to opportunities.competitor_intel via PATCH
                  /opportunities/{id}/details. Distinct from the
                  closed_lost_competitor field (single name set at close);
                  this is live narrative for the active sales cycle. */}
              <div>
                <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                  <Swords className="h-3 w-3 text-warning" />
                  Competitor Intelligence
                </p>
                <div className="rounded-lg border border-border p-3">
                  <div className="flex items-center gap-2 mb-2">
                    <Swords className="h-3.5 w-3.5 text-warning" />
                    <span className="text-xs font-medium">Known Competitors</span>
                    {editingCompetitorIntel === null && (
                      <button
                        type="button"
                        onClick={() => setEditingCompetitorIntel(selected.competitorIntel ?? '')}
                        className="ml-auto inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium hover:bg-accent"
                      >
                        <Pencil className="h-2.5 w-2.5" />
                        {selected.competitorIntel ? 'Edit' : 'Add'}
                      </button>
                    )}
                  </div>
                  {editingCompetitorIntel === null ? (
                    selected.competitorIntel ? (
                      <p className="text-xs text-muted-foreground whitespace-pre-wrap">
                        {selected.competitorIntel}
                      </p>
                    ) : (
                      <p className="text-xs italic text-muted-foreground">
                        No competitor intelligence captured yet. Click Add to capture who else is in the deal, their positioning, and any BAFO pressure.
                      </p>
                    )
                  ) : (
                    <div className="space-y-2">
                      <textarea
                        value={editingCompetitorIntel}
                        onChange={(e) => setEditingCompetitorIntel(e.target.value)}
                        autoFocus
                        rows={4}
                        placeholder="e.g. Accenture in for fixed-bid, IBM mentioned but not active. Buyer indicated price is the main lever."
                        className="w-full rounded-md border border-input bg-background p-2 text-xs outline-none focus:ring-2 focus:ring-ring resize-y min-h-[80px]"
                      />
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          onClick={() => setEditingCompetitorIntel(null)}
                          disabled={savingCompetitorIntel}
                          className="rounded-md border border-border bg-card px-2.5 py-1 text-xs font-medium hover:bg-accent disabled:opacity-50"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          onClick={() => handleSaveCompetitorIntel(selected.id)}
                          disabled={savingCompetitorIntel}
                          className="inline-flex items-center gap-1 rounded-md gradient-primary px-2.5 py-1 text-xs font-medium text-primary-foreground shadow-glow disabled:opacity-50"
                        >
                          {savingCompetitorIntel ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}
                          Save
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </div>

              {/* CONTRACT (CLM) — read-only mirror of the CLM tool's view
                  (NDA / MSA / SOW / Redline). CLM owns contract truth; the
                  StaffMind never edits it (one authoritative owner per capability).
                  The sync writes `claim_status_surface`; this panel only
                  renders it. */}
              <div>
                <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                  <FileText className="h-3 w-3 text-info" />
                  Contract Lifecycle Management (CLM)
                </p>
                <div className="rounded-lg border border-border p-3 space-y-2.5">
                  <ClmRow
                    label="NDA"
                    sublabel="Non-Disclosure Agreement"
                    value={selected.clmStatus?.ndaStatus ?? null}
                  />
                  <ClmRow
                    label="MSA"
                    sublabel="Master Services Agreement"
                    value={selected.clmStatus?.msaStatus ?? null}
                  />
                  <ClmRow
                    label="SOW"
                    sublabel="Statement of Work"
                    value={selected.clmStatus?.sowStatus ?? null}
                  />
                  <ClmRow
                    label="Redline"
                    sublabel="Negotiation State"
                    value={selected.clmStatus?.redlineState ?? null}
                    redline
                  />
                  {selected.clmStatus?.lastSyncedAt && (
                    <p className="border-t border-border pt-2 text-xs text-muted-foreground">
                      Synced from CLM {formatDateTime(selected.clmStatus.lastSyncedAt)}
                    </p>
                  )}
                  {!selected.clmStatus && (
                    <p className="border-t border-border pt-2 text-xs italic text-muted-foreground">
                      No contract record yet — status appears here once the deal enters legal in the CLM tool.
                    </p>
                  )}
                </div>
              </div>

              {/* DETAILS — read-only peek; region / close date / primary
                  contact / service line edits go through the shared
                  EditDealDrawer (C-7). */}
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <Building className="h-3 w-3 text-primary" />
                    Details
                  </p>
                </div>
                <div className="space-y-2 text-sm">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="text-muted-foreground shrink-0">Service Line</span>
                    <span className="truncate text-right">{selected.serviceLine}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="text-muted-foreground shrink-0">Region</span>
                    <span className="truncate text-right">{selected.region}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="text-muted-foreground shrink-0">Expected Close</span>
                    <span>{formatDate(selected.expectedClose)}</span>
                  </div>
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="text-muted-foreground shrink-0">Primary Contact</span>
                    <span className="truncate text-right">
                      {selected.primaryContactName ?? <span className="italic text-muted-foreground">Not set</span>}
                    </span>
                  </div>
                </div>
              </div>

              {/* Notes — read-only peek; editing happens in the shared
                  EditDealDrawer or on the Deal Workspace (C-7). */}
              <div>
                <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                  <StickyNote className="h-3 w-3 text-info" />
                  Notes
                </p>
                <div className="rounded-lg border border-border bg-muted/20 p-2.5 text-xs text-muted-foreground min-h-[3rem]">
                  {selected.notes && selected.notes.trim().length > 0
                    ? selected.notes
                    : <span className="italic">No notes yet — click Edit to add some.</span>}
                </div>
              </div>

              {/* Activity Timeline + Log Activity. Same component used on
                  the Lead side panel and Account side panel — every entry
                  here is a real /activities row anchored to this deal. */}
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <Activity className="h-3 w-3 text-primary" />
                    Activity History
                  </p>
                  <button
                    onClick={() => setShowLogActivity(true)}
                    className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
                  >
                    <MessageSquarePlus className="h-3 w-3" /> Log Activity
                  </button>
                </div>
                <ActivityTimeline opportunityId={selected.id} refreshKey={activityRefreshKey} />
              </div>

              {/* Close Deal — Mark Won / Mark Lost only render for active
                  deals and open the SHARED CloseDealDialog (C-7 — same
                  governed flow as the Deal Workspace). Terminal deals have
                  their CLOSE OUTCOME block at the top of the panel. */}
              {selected.stage !== 'closed_won' && selected.stage !== 'closed_lost' && (
                <div className="flex gap-2">
                  <button
                    onClick={() => setCloseDialogOutcome('won')}
                    className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-primary/10 text-primary border border-primary/20 px-3 py-2 text-xs font-medium hover:bg-primary/20 transition-colors"
                  >
                    <Trophy className="h-3.5 w-3.5" /> Mark Won
                  </button>
                  <button
                    onClick={() => setCloseDialogOutcome('lost')}
                    className="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg bg-destructive/10 text-destructive border border-destructive/20 px-3 py-2 text-xs font-medium hover:bg-destructive/20 transition-colors"
                  >
                    <XCircle className="h-3.5 w-3.5" /> Mark Lost
                  </button>
                </div>
              )}
            </div>
            </SheetContent>
          </Sheet>
        )}
      </div>

      {/* Log Activity modal — anchored to the currently-selected deal. */}
      {selected && (
        <LogActivityModal
          open={showLogActivity}
          onClose={() => setShowLogActivity(false)}
          onLogged={() => setActivityRefreshKey((k) => k + 1)}
          opportunityId={selected.id}
          anchorLabel={selected.name}
        />
      )}

      {/* C-7 — the ONE close flow (shared with the canonical Deal Workspace).
          Provisional-only wins; reason/notes captured for the audit trail. */}
      <CloseDealDialog
        open={closeDialogOutcome !== null && !!selected}
        outcome={closeDialogOutcome ?? 'won'}
        opportunity={selected ?? null}
        onClose={() => setCloseDialogOutcome(null)}
        onClosed={applyFreshRow}
      />

      {/* C-7 — the ONE edit flow (shared with the canonical Deal Workspace). */}
      <EditDealDrawer
        open={showEditDrawer && !!selected}
        opportunity={selected ?? null}
        onClose={() => setShowEditDrawer(false)}
        onSaved={applyFreshRow}
      />

      <ConfirmDialog
        open={showDeleteConfirm}
        title="Delete opportunity"
        destructive
        busy={deleting}
        confirmLabel="Delete opportunity"
        icon={<Trash2 className="h-5 w-5 text-destructive" />}
        message={
          <>
            <p>Delete <span className="font-semibold">{selected?.name}</span>?</p>
            <div className="rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 p-3 text-xs text-muted-foreground">
              Removes this deal from all boards, the pipeline, and reports. It
              cannot be undone from the UI. The record is soft-deleted in the
              database for audit purposes.
            </div>
          </>
        }
        onConfirm={submitDeleteOpp}
        onClose={() => setShowDeleteConfirm(false)}
      />

      {/* Create Opportunity wizard — replaces the legacy single-modal
          create flow. Multi-step with per-step validation and smart
          defaults. See components/opportunities/OpportunityCreateWizard.tsx. */}
      <OpportunityCreateWizard
        open={showCreateModal}
        onClose={() => setShowCreateModal(false)}
        onCreated={(opp) => {
          // Prepend to the legacy board/pills state AND bump the grid's
          // reload signal — the server-driven grid has its own query and
          // would otherwise not show the new deal until the next refetch.
          setAllOpportunities((prev) => [opp, ...prev]);
          setGridReload((k) => k + 1);
          invalidateOpps();
          openCreatedDeal(opp);
        }}
      />

      {/* Import — THE shared flow (rule 12). Imported deals set stage and
          outcome under IMPORT authority, so a historical win fires no CS
          handoff or delivery push; the mapping step's Stage hint says Won and
          Lost are outcomes, not stages. */}
      <ImportDataModal
        open={showImport}
        onClose={() => setShowImport(false)}
        entityType="opportunity"
        entityLabel="opportunities"
        onImported={() => { setGridReload((k) => k + 1); invalidateOpps(); }}
      />

      {/* One-screen Quick Create — the default "easy" path; "Use guided setup"
          inside it opens the full wizard above. */}
      <OpportunityQuickCreate
        open={showQuickCreate}
        onClose={() => setShowQuickCreate(false)}
        onCreated={(opp) => {
          setAllOpportunities((prev) => [opp, ...prev]);
          setGridReload((k) => k + 1);
          invalidateOpps();
          openCreatedDeal(opp);
        }}
        onGuided={() => setShowCreateModal(true)}
      />

      {/* Backward stage moves are recorded with a reason (deal governance).
          Lives here, with the state it reads — it was previously pasted into
          the presentational ClmRow, where the names were out of scope. */}
      <PromptDialog
        open={!!regressionAsk}
        title="Moving the deal backward"
        message="Backward stage moves are recorded with a reason (deal governance)."
        label="Why is this deal moving back?"
        required
        confirmLabel="Move stage"
        onConfirm={(reason) => void confirmRegression(reason)}
        onClose={() => setRegressionAsk(null)}
      />
    </div>
  );
};

// ─── CLM artefact status row ───────────────────────────────────────────────
// Renders one line of the CONTRACT (CLM) block — label on left, colored
// pill on right. Handles the ClaimArtefactStatus enum + the ClaimRedlineState
// enum (passed via `redline`). Maps backend snake_case enum values to
// human-readable labels + tone classes.

const CLM_ARTEFACT_LABELS: Record<string, string> = {
  not_started: 'Not started',
  in_draft: 'In draft',
  sent_to_customer: 'Sent to customer',
  in_redline: 'In redline',
  countersigned: 'Countersigned',
  cancelled: 'Cancelled',
};
const CLM_ARTEFACT_TONES: Record<string, string> = {
  not_started: 'bg-muted/50 text-muted-foreground border border-border',
  in_draft: 'bg-info/10 text-info border border-info/30',
  sent_to_customer: 'bg-warning/10 text-warning border border-warning/30',
  in_redline: 'bg-warning/15 text-warning border border-warning/40',
  countersigned: 'bg-success/10 text-success border border-success/30',
  cancelled: 'bg-muted text-muted-foreground border border-border line-through',
};
const CLM_REDLINE_LABELS: Record<string, string> = {
  none: 'None',
  with_legal: 'With legal',
  with_customer: 'With customer',
  resolved: 'Resolved',
};
const CLM_REDLINE_TONES: Record<string, string> = {
  none: 'bg-muted/50 text-muted-foreground border border-border',
  with_legal: 'bg-info/10 text-info border border-info/30',
  with_customer: 'bg-warning/10 text-warning border border-warning/30',
  resolved: 'bg-success/10 text-success border border-success/30',
};

// Read-only by design: contract status is CLM-owned truth; the StaffMind only
// mirrors it (one authoritative owner per capability).
const ClmRow = ({
  label,
  sublabel,
  value,
  redline = false,
}: {
  label: string;
  sublabel?: string;
  value: string | null;
  redline?: boolean;
}) => {
  const labels = redline ? CLM_REDLINE_LABELS : CLM_ARTEFACT_LABELS;
  const tones = redline ? CLM_REDLINE_TONES : CLM_ARTEFACT_TONES;
  const displayLabel = value ? (labels[value] ?? value) : '—';
  const tone = value ? (tones[value] ?? 'bg-muted/50 text-muted-foreground border border-border') : 'border border-dashed border-border text-muted-foreground';

  // Two-line label: acronym bold on top, expanded name muted underneath.
  // Keeps the side panel compact while still telling reps what the
  // acronym actually means.
  return (
    <div className="flex items-center justify-between gap-2">
      <div className="min-w-0">
        <p className="text-xs font-medium leading-tight">{label}</p>
        {sublabel && <p className="text-xs text-muted-foreground leading-tight">{sublabel}</p>}
      </div>
      <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold ${tone}`}>
        {value ? displayLabel : 'Not set'}
      </span>
    </div>
  );
};

export default Opportunities;
