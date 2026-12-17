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
import { CloseDealDialog, CLOSED_LOST_REASONS, type CloseOutcome } from '@/components/deal/CloseDealDialog';
import { EditDealDrawer } from '@/components/deal/EditDealDrawer';
import { useAuth } from '@/contexts/AuthContext';
import { STAGE_LABEL, STAGE_PILL } from '@/lib/opportunityStages';

const stageColors = STAGE_PILL;
const stageLabels = STAGE_LABEL;

const stageOrder = ['qualifying', 'developing', 'proposing', 'closing'];

const OPP_STAGE_KEYS = new Set(['qualifying', 'developing', 'proposing', 'closing']);
const OPEN_STAGE_VALUES = [...OPP_STAGE_KEYS].join(',');
const HIGH_PROB_MIN = 70;
function oppFunnelFacets(f: OpportunityFilter): Record<string, string> {
  if (OPP_STAGE_KEYS.has(f)) return { stage: f };
  if (f === 'closed_won') return { stage: 'won' };
  if (f === 'closed_lost') return { stage: 'lost' };
  if (f === 'hot') return { heat: 'hot' };
  if (f === 'high_prob') return { prob_range: `gte:${HIGH_PROB_MIN}`, open_only: 'true' };
  return {};
}

const HEAT_CHIP_TONE: Record<string, string> = {
  sizzling: 'bg-destructive/15 text-destructive border border-destructive/40',
  hot:      'bg-destructive/10 text-destructive border border-destructive/30',
  warm:     'bg-warning/10 text-warning border border-warning/30',
  cold:     'bg-info/10 text-info border border-info/30',
  comatose: 'bg-muted text-muted-foreground border border-muted-foreground/30',
};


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

  const openCreatedDeal = (opp: { id?: string } | null | undefined) => {
    if (!opp?.id) return;
    navigate(`/deals/${opp.id}`, returnToState(location));
  };
  const isAdmin = user?.role === 'org_admin' || user?.role === 'super_admin';
  const canCreate = canWritePipeline(user?.role);
  const canImportOpps = canImport('opportunity', user?.role);
  const [showImport, setShowImport] = useState(false);
  const [searchTerm, setSearchTerm] = useState('');
  const boardState = useRemoteData(
    ['kpis', 'opportunities', kpiRangeKey({ period: 'quarter' })],
    () => EntityKpis.opportunities({ period: 'quarter' }),
  );
  const board = boardState.status === 'ok' ? boardState.data.board : undefined;
  const [showOppAnalytics, setShowOppAnalytics] = useState(false);
  const [showNeedsAttention, setShowNeedsAttention] = useState(false);
  const [selectedOpp, setSelectedOpp] = useState<string | null>(null);
  const [view, setView] = useState<'board' | 'list'>('list');
  const [dragOverStage, setDragOverStage] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [closeDialogOutcome, setCloseDialogOutcome] = useState<CloseOutcome | null>(null);
  const [showEditDrawer, setShowEditDrawer] = useState(false);
  const [showLogActivity, setShowLogActivity] = useState(false);
  const [activityRefreshKey, setActivityRefreshKey] = useState(0);
  useEffect(() => { setActivityRefreshKey(0); }, [selectedOpp]);
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [gridReload, setGridReload] = useState(0);
  const invalidateOpps = useInvalidateEntity('opportunities');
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

  useEffect(() => {
    const term = searchTerm.trim();
    if (term.length < 2) return;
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
        }
      })();
    }, 300);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [searchTerm]);

  const accountFilter = searchParams.get('account_id') || undefined;
  const clearAccountFilter = () => {
    const p = new URLSearchParams(searchParams);
    p.delete('account_id');
    setSearchParams(p, { replace: true });
  };
  const closeFrom = searchParams.get('close_date_from') || undefined;
  const closeTo = searchParams.get('close_date_to') || undefined;
  const outcomeFrom = searchParams.get('outcome_from') || undefined;
  const outcomeTo = searchParams.get('outcome_to') || undefined;
  const openOnly = searchParams.get('open_only') || undefined;
  const regionId = searchParams.get('region_id') || undefined;
  const hasPromise = searchParams.get('has_promise') || undefined;
  const offeringId = searchParams.get('service_offering_id') || undefined;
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
    DRILL_CHIP_PARAMS.forEach((k) => p.delete(k));
    setSearchParams(p, { replace: true });
  };

  const drillClauses: string[] = [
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

  const externalGridFacets: Record<string, string> = (() => {
    const funnel = oppFunnelFacets(filter);
    const merged = { ...funnel, ...drillFacets };
    if (openOnly && !funnel.stage) {
      delete merged.open_only;
      merged.stage = OPEN_STAGE_VALUES;
    }
    return merged;
  })();

  type HeatFilter = 'all' | 'sizzling' | 'hot' | 'warm' | 'cold' | 'comatose';
  const heatFilter: HeatFilter = (searchParams.get('heat') as HeatFilter) || 'all';
  const setHeatFilter = (next: HeatFilter) => {
    const p = new URLSearchParams(searchParams);
    if (next === 'all') p.delete('heat');
    else p.set('heat', next);
    setSearchParams(p, { replace: true });
  };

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

  const filtered = useMemo(() => {
    const term = searchTerm.toLowerCase();
    return allOpportunities.filter((o) => {
      if (term && !o.name.toLowerCase().includes(term) && !o.company.toLowerCase().includes(term)) {
        return false;
      }
      if (heatFilter !== 'all' && (o.heat ?? 'cold') !== heatFilter) {
        return false;
      }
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

  const boardUnfiltered = !searchTerm.trim() && filter === 'all' && heatFilter === 'all';

  const selected = allOpportunities.find(o => o.id === selectedOpp);
  const needsAttentionCount = allOpportunities.filter(isOppWaiting).length;

  useEffect(() => {
    setShowEditDrawer(false);
    setCloseDialogOutcome(null);
  }, [selectedOpp]);

  const applyFreshRow = (fresh: Opportunity) => {
    setAllOpportunities((curr) => curr.map((o) => (o.id === fresh.id ? fresh : o)));
    invalidateOpps();
  };

  const [editingCompetitorIntel, setEditingCompetitorIntel] = useState<string | null>(null);
  const [savingCompetitorIntel, setSavingCompetitorIntel] = useState(false);
  const handleSaveCompetitorIntel = async (oppId: string) => {
    if (editingCompetitorIntel === null) return;
    const nextValue = editingCompetitorIntel.trim();
    const prev = allOpportunities;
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

  useEffect(() => { setEditingCompetitorIntel(null); }, [selectedOpp]);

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
      <PageHeader
        title="Opportunities"
        className="mb-0"
        description={
          <>
            {(board?.all ?? allOpportunities.length)} deal{(board?.all ?? allOpportunities.length) === 1 ? '' : 's'} ·{' '}
            {formatCurrencyShort(board?.total_tcv ?? allOpportunities.reduce((s, o) => s + o.value, 0))}
            {board
              ? ' total contract value'
              : (allOpportunities.length >= 200 ? ' across the first 200 deals' : ' total contract value')}
          </>
        }
        actions={
          <>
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

      {view === 'list' && (
        <div className="space-y-3 rounded-xl border border-border bg-card px-3 py-2.5">
          <EntityKpiStrip entity="opportunities" variant="rates" columns={3} dense />
          <div className="border-t border-border pt-3">
            <div className="mb-2 flex flex-wrap items-baseline gap-x-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Deal pipeline</h3>
              <span className="text-xs text-muted-foreground/70">click a stage to filter the list below</span>
            </div>
            <OpportunityPipeline opps={allOpportunities} counts={board} filter={filter} onFilterChange={setFilter} atRiskIds={atRiskIds} compact />
          </div>
        </div>
      )}

      {showNeedsAttention && (
        <OppNeedsAttentionPanel
          opps={allOpportunities}
          onOpen={(id) => navigate(`/deals/${id}`)}
          onClose={() => setShowNeedsAttention(false)}
        />
      )}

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
        {view === 'board' ? (() => {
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
                                <p className="truncate text-sm font-semibold" title={opp.name}>{opp.name}</p>
                                <div className="mt-1 flex items-center gap-1.5">
                                  {isFlagged && (
                                    <span className="shrink-0 inline-flex items-center gap-0.5 rounded-full bg-destructive/10 px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide text-destructive">
                                      <AlertCircle className="h-2.5 w-2.5" /> at-risk
                                    </span>
                                  )}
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
          <div className="w-full min-w-0">
            <OpportunitiesGrid
              accountId={accountFilter}
              currencyMix={board?.currencies}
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

        {selected && (
          <Sheet open onOpenChange={(o) => { if (!o) setSelectedOpp(null); }}>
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
                  <Link
                    to={`/deals/${selected.id}`}
                    className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/5 px-2 py-1 text-xs font-medium text-primary hover:bg-primary/10"
                    title="Open the full deal workspace"
                  >
                    <ExternalLink className="h-3 w-3" /> Workspace
                  </Link>
                  {selected.stage !== 'closed_won' && selected.stage !== 'closed_lost' && (
                    <button
                      onClick={() => setShowEditDrawer(true)}
                      className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent"
                      title="Edit deal details"
                    >
                      <Pencil className="h-3 w-3" /> Edit
                    </button>
                  )}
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

              {selected.stage === 'closed_won' && (
                <div className="rounded-lg border border-success/30 bg-card dark:bg-success/10 p-3 space-y-2">
                  <div className="inline-flex items-center gap-2 text-xs font-semibold text-success">
                    <Trophy className="h-3.5 w-3.5" /> Closed Won
                  </div>
                  {((selected.closedWonReasons?.length ?? 0) > 0 || selected.closedWonNotes) ? (
                    <div className="space-y-1.5 text-xs">
                      {(selected.closedWonReasons?.length ?? 0) > 0 && (
                        <div className="flex justify-between gap-2">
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

              {selected.stage !== 'closed_won' && selected.stage !== 'closed_lost' && (
                <div>
                  <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                    <Flame className="h-3 w-3 text-destructive" />
                    Deal Heat
                  </p>
                  <div className="grid grid-cols-5 gap-1.5">
                    {([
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

      {selected && (
        <LogActivityModal
          open={showLogActivity}
          onClose={() => setShowLogActivity(false)}
          onLogged={() => setActivityRefreshKey((k) => k + 1)}
          opportunityId={selected.id}
          anchorLabel={selected.name}
        />
      )}

      <CloseDealDialog
        open={closeDialogOutcome !== null && !!selected}
        outcome={closeDialogOutcome ?? 'won'}
        opportunity={selected ?? null}
        onClose={() => setCloseDialogOutcome(null)}
        onClosed={applyFreshRow}
      />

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

      <OpportunityCreateWizard
        open={showCreateModal}
        onClose={() => setShowCreateModal(false)}
        onCreated={(opp) => {
          setAllOpportunities((prev) => [opp, ...prev]);
          setGridReload((k) => k + 1);
          invalidateOpps();
          openCreatedDeal(opp);
        }}
      />

      <ImportDataModal
        open={showImport}
        onClose={() => setShowImport(false)}
        entityType="opportunity"
        entityLabel="opportunities"
        onImported={() => { setGridReload((k) => k + 1); invalidateOpps(); }}
      />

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
