import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams, Link, useNavigate } from 'react-router-dom';
import { useReturnTo } from '@/lib/navigation/returnTo';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import {
  ArrowLeft, Calendar, Clock, DollarSign, Users, Target,
  CheckCircle2, AlertCircle, FileText,
  TrendingUp, Shield, Sparkles, Loader2,
  Activity, Briefcase, ExternalLink, Inbox, TrendingDown,
  MessageSquarePlus, RefreshCw, ChevronDown, ChevronRight,
  Pencil, Trophy, XCircle, Check, Trash2, X,
  ArrowRight, Flame, HelpCircle, UserPlus2,
} from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { ReassignOwnerModal } from '@/components/shared/ReassignOwnerModal';
import { RecordHistoryCard } from '@/components/shared/RecordHistoryCard';
import { canWritePipeline, isManagerPlus, OPPORTUNITY_OWNER_ROLES } from '@/lib/roles';
import { LogActivityModal } from '@/components/LogActivityModal';
import { AiInsightsDrawer, MetricCard, type Tone, type AiInsightsDrawerHandle } from '@/components/enterprise';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { BookmarkToggle } from '@/components/shared/BookmarkToggle';
import { PromptDialog } from '@/components/ui/PromptDialog';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { useQueryClient } from '@tanstack/react-query';
import { formatApiError } from '@/lib/api/formatError';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { formatCurrency, formatDate, formatDateShort, formatDateTime, timeAgo } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import useDocumentTitle from '@/hooks/useDocumentTitle';
import type { Opportunity } from '../lib/types';
import { useRemoteData } from '@/lib/api/useRemoteData';
import type { RemoteState } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Opportunities as OpportunitiesApi,
  Agents as AgentsApi,
  Decisions as DecisionsApi,
  Coach as CoachApi,
  OpportunityWorkspace as WorkspaceApi,
} from '@/lib/api/endpoints';
import type {
  CoachAssessment, CoachRisk,
  OpportunityWorkspaceRecord,
  WorkspaceHealth, WorkspaceHealthRubric, WorkspaceReadiness, WorkspaceReadinessRung,
  WorkspaceBuyingCommittee, WorkspaceRelationshipSignal,
  WorkspaceNextBestAction, WorkspaceTimelineEvent,
} from '@/lib/api/endpoints';
import { toOpportunity } from '@/lib/api/adapters';
import { DealGoalsCard } from '@/components/opportunities/DealGoalsCard';
import { DealPartnersCard } from '@/components/opportunities/DealPartnersCard';
import { DealProposalsCard, type DealProposalsHandle } from '@/components/opportunities/DealProposalsCard';
import { CloseDealDialog, type CloseOutcome } from '@/components/deal/CloseDealDialog';
import { EditDealDrawer } from '@/components/deal/EditDealDrawer';
import { MyTasksPanel } from '@/components/tasks/MyTasksPanel';
import { AttachmentPanel } from '@/components/shared/AttachmentPanel';
import { SupportingDocuments } from '@/components/shared/SupportingDocuments';
import { AIInsightStrip } from '@/components/ai/AIInsightStrip';
import { Reports as ReportsApi } from '@/lib/api/endpoints';
import { canViewLeaderReports } from '@/lib/api/reportPermissions';
import { useAuth } from '@/contexts/AuthContext';


type HealthBand = 'healthy' | 'watch' | 'at_risk';

const bandColor = (band: HealthBand) => {
  if (band === 'healthy') return 'text-success';
  if (band === 'watch') return 'text-warning';
  return 'text-destructive';
};

const bandBg = (band: HealthBand) => {
  if (band === 'healthy') return 'bg-card dark:bg-success/10 border-success/20';
  if (band === 'watch') return 'bg-card dark:bg-warning/10 border-warning/20';
  return 'bg-card dark:bg-destructive/10 border-destructive/20';
};

const bandBar = (band: HealthBand) => {
  if (band === 'healthy') return 'bg-success';
  if (band === 'watch') return 'bg-warning';
  return 'bg-destructive';
};

const bandLabel: Record<HealthBand, string> = {
  healthy: 'Healthy', watch: 'Watch', at_risk: 'At risk',
};

const stageColors: Record<string, string> = {
  qualifying: 'bg-primary/10 text-primary',
  developing: 'bg-info/10 text-info',
  proposing: 'bg-warning/10 text-warning',
  closing: 'bg-success/10 text-success',
  closed_won: 'bg-green-600/10 text-green-600',
  closed_lost: 'bg-destructive/10 text-destructive',
};

const stageSteps = ['qualifying', 'developing', 'proposing', 'closing'];

const STAGE_EXIT_RUNG: Record<string, keyof WorkspaceReadiness | undefined> = {
  qualifying: undefined,
  developing: 'proposal',
  proposing: 'negotiation',
  closing: 'contract_request',
};
const stageLabels: Record<string, string> = {
  qualifying: 'Qualifying', developing: 'Developing', proposing: 'Proposing', closing: 'Closing',
  closed_won: 'Closed Won', closed_lost: 'Closed Lost',
};

type StageGuidance = { meaning: string; whatHappensNext: string; successCriteria: string[] };
const STAGE_GUIDANCE: Record<string, StageGuidance> = {
  qualifying: {
    meaning: 'Confirm this is a genuine prospect — validate the need and find the stakeholders.',
    whatHappensNext: 'Moves to Developing for solution discovery and deeper engagement.',
    successCriteria: [
      'Customer requirements understood.',
      'Key decision makers identified.',
      'Budget and need confirmed.',
    ],
  },
  developing: {
    meaning: "Map the solution to the customer's needs and build the business case.",
    whatHappensNext: 'Moves to Proposing once the value case holds up.',
    successCriteria: [
      'Solution mapped to requirements.',
      'Stakeholders engaged.',
      'Budget and timeline validated.',
    ],
  },
  proposing: {
    meaning: 'A formal proposal or quote goes in front of the customer for a decision.',
    whatHappensNext: "Advances to Closing once the customer's ready to move forward.",
    successCriteria: [
      'Proposal delivered to the customer.',
      'Commercial terms agreed in principle.',
      'Sign-off process understood.',
    ],
  },
  closing: {
    meaning: 'Final negotiation, contracting, and approvals before the deal is won or lost.',
    whatHappensNext: 'Contract execution marks the opportunity Won or Lost.',
    successCriteria: [
      'Final terms agreed.',
      'Contract/legal review underway.',
      'Clear path to signature.',
    ],
  },
  closed_won: {
    meaning: 'Signed and won — revenue is booked and delivery takes over.',
    whatHappensNext: 'BoB, forecast, and account status update automatically.',
    successCriteria: [],
  },
  closed_lost: {
    meaning: "Customer didn't proceed, or the deal is no longer viable.",
    whatHappensNext: 'Loss reason feeds win/loss analysis for future deals.',
    successCriteria: [],
  },
};

const DealDetail = () => {
  const { id } = useParams();
  const state = useRemoteData(
    ['opportunity', id ?? ''],
    () => OpportunitiesApi.get(id ?? '').then((r) => toOpportunity(r)),
    { enabled: !!id },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="Deal not found"
      emptyMessage="This opportunity may have been deleted or you don't have access. Return to the pipeline to pick another."
    >
      {(opp) => <DealDetailInner opp={opp} refetch={state.retry} />}
    </RemoteBoundary>
  );
};

const DealDetailInner = ({ opp: remoteOpp, refetch }: { opp: Opportunity; refetch: () => void }) => {
  const { user } = useAuth();
  const [opp, setOpp] = useState<Opportunity>(remoteOpp);
  useEffect(() => { setOpp(remoteOpp); }, [remoteOpp]);

  useDocumentTitle(opp.name ? `Deal · ${opp.name}` : 'Deal Workspace');

  const qc = useQueryClient();
  const refreshLists = () => {
    qc.invalidateQueries({ queryKey: ['opportunities'] });
    qc.invalidateQueries({ queryKey: ['reports'] });
  };

  const workspaceState = useRemoteData<OpportunityWorkspaceRecord>(
    ['opportunity', opp.id, 'workspace'],
    () => WorkspaceApi.get(opp.id),
    { enabled: !!opp.id },
  );

  const [dealTab, setDealTab] = useState<'overview' | 'activity'>('overview');
  const [showLogActivity, setShowLogActivity] = useState(false);

  const coachDrawerRef = useRef<AiInsightsDrawerHandle>(null);

  useEffect(() => {
    if (window.location.hash !== '#activity-history') return;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const el = document.getElementById('activity-history');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      history.replaceState(null, '', window.location.pathname + window.location.search);
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [showDownSizeModal, setShowDownSizeModal] = useState(false);
  const [downSizeNewTcv, setDownSizeNewTcv] = useState('');
  const downSizeGuard = useFieldGuard<'tcv'>();
  const [downSizeEndDate, setDownSizeEndDate] = useState('');
  const [downSizeReason, setDownSizeReason] = useState('');
  const [downSizeEmailRef, setDownSizeEmailRef] = useState('');
  const isClosedWon = opp.stage === 'closed_won';
  const isClosedLost = opp.stage === 'closed_lost';
  const isProvisionalWon = isClosedWon && !!opp.wonProvisional;

  const isClosed = isClosedWon || isClosedLost;
  const canReassign = isManagerPlus(user?.role);

  const canRename =
    canWritePipeline(user?.role) &&
    !isClosed &&
    (isManagerPlus(user?.role) || opp.ownerUserId === user?.id);

  const renameDeal = async (next: string) => {
    const name = next.trim();
    if (name.length < 3) {
      toast.error('A deal needs a name of at least 3 characters.');
      throw new Error('name required');
    }
    try {
      const saved = await OpportunitiesApi.updateDetails(opp.id, { name });
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      toast.success('Deal renamed');
    } catch (err) {
      toast.error(formatApiError(err, 'Rename failed'));
      throw err;
    }
  };
  const [showReassign, setShowReassign] = useState(false);

  const [showReopenModal, setShowReopenModal] = useState(false);
  const [reopening, setReopening] = useState(false);
  const submitReopen = async (reason: string) => {
    setReopening(true);
    try {
      const saved = await OpportunitiesApi.reopen(opp.id, reason);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      setShowReopenModal(false);
      toast.success('Opportunity re-opened — back in Closing.');
    } catch (err) {
      toast.error(formatApiError(err, 'Re-open failed'));
    } finally {
      setReopening(false);
    }
  };

  const [showRevertWonModal, setShowRevertWonModal] = useState(false);
  const [revertingWon, setRevertingWon] = useState(false);
  const submitRevertWon = async (reason: string) => {
    setRevertingWon(true);
    try {
      const saved = await OpportunitiesApi.revertWon(opp.id, reason);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      setShowRevertWonModal(false);
      toast.success('Win reverted — deal is back in Closing. Re-call its value and probability.');
    } catch (err) {
      toast.error(formatApiError(err, 'Revert failed'));
    } finally {
      setRevertingWon(false);
    }
  };

  const handleSubmitDownSize = async () => {
    const newTcv = Number(downSizeNewTcv);
    if (!Number.isFinite(newTcv) || newTcv <= 0) {
      downSizeGuard.block('tcv', 'New Total Contract Value must be a positive number.');
      return;
    }
    if (newTcv >= opp.value) {
      downSizeGuard.block('tcv', 'New Total Contract Value must be less than current value.');
      return;
    }
    downSizeGuard.clear();
    const prevOpp = opp;
    setOpp(o => ({
      ...o,
      value: newTcv,
      expectedClose: downSizeEndDate || o.expectedClose,
    }));
    setShowDownSizeModal(false);
    try {
      const body: Record<string, unknown> = {
        new_tcv: newTcv,
        currency: opp.currency,
      };
      if (downSizeEndDate) body.new_end_date = downSizeEndDate;
      if (downSizeReason) body.reason = downSizeReason;
      if (downSizeEmailRef) body.supporting_email_ref = downSizeEmailRef;
      const saved = await OpportunitiesApi.downSize(opp.id, body);
      const fresh = toOpportunity(saved as Record<string, unknown>);
      setOpp(fresh);
      toast.success('Opportunity down-sized — Delivery feed retrofitted.');
      setDownSizeNewTcv('');
      setDownSizeEndDate('');
      setDownSizeReason('');
      setDownSizeEmailRef('');
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to down-size opportunity'));
    }
  };


  const atRiskState = useRemoteData<{ id: string; heat?: string }[]>(
    ['reports', 'at-risk-list'],
    async () => {
      const dash = await ReportsApi.salesLeaderDashboard() as { at_risk?: { id: string; heat?: string }[] };
      return Array.isArray(dash.at_risk) ? dash.at_risk : [];
    },
    { enabled: canViewLeaderReports(user?.role) },
  );
  const atRiskHeat = (() => {
    if (atRiskState.status !== 'ok' && atRiskState.status !== 'partial') return null;
    const match = atRiskState.data.find((r) => r.id === opp.id);
    return match?.heat ?? null;
  })();

  const [closeDialogOutcome, setCloseDialogOutcome] = useState<CloseOutcome | null>(null);
  const proposalsRef = useRef<DealProposalsHandle>(null);
  const [confirmAdvance, setConfirmAdvance] = useState<
    { stage: string; nextStage: string; blocker: string } | null
  >(null);
  const [finalizeOpen, setFinalizeOpen] = useState(false);
  const canFinalize = !!user && ['sales_manager', 'exec', 'org_admin', 'super_admin'].includes(user.role);
  const navigate = useNavigate();
  const backToList = useReturnTo('/opportunities');
  const canDeleteOpp = !!user && ['org_admin', 'super_admin'].includes(user.role);
  const [showDeleteOpp, setShowDeleteOpp] = useState(false);
  const deleteOpp = async () => {
    try {
      await OpportunitiesApi.delete(opp.id);
      toast.success('Opportunity deleted (recoverable)');
      navigate(backToList);
    } catch (err) {
      toast.error(formatApiError(err, 'Delete failed'));
    }
  };
  const [showEditDrawer, setShowEditDrawer] = useState(false);

  const handleAdvanceStage = async () => {
    const idx = stageSteps.indexOf(opp.stage);
    if (idx === -1 || idx >= stageSteps.length - 1) {
      setCloseDialogOutcome('won');
      return;
    }
    const nextBackendStage = stageSteps[idx + 1];
    const prevOpp = opp;
    setOpp(o => ({ ...o, stage: nextBackendStage as Opportunity['stage'], daysInStage: 0 }));
    try {
      const saved = await OpportunitiesApi.changeStage(opp.id, nextBackendStage);
      const fresh = toOpportunity(saved as Record<string, unknown>);
      setOpp(fresh);
      refetch();
      workspaceState.retry();
      refreshLists();
      toast.success(`Advanced to ${nextBackendStage}`);
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to change stage'));
    }
  };

  const [stageBackTarget, setStageBackTarget] = useState<string | null>(null);
  const [stageBackBusy, setStageBackBusy] = useState(false);

  const commitStageChange = async (stage: string, reason?: string): Promise<boolean> => {
    const prevOpp = opp;
    setOpp(o => ({ ...o, stage: stage as Opportunity['stage'], daysInStage: 0 }));
    try {
      const saved = await OpportunitiesApi.changeStage(opp.id, stage, reason);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      workspaceState.retry();
      refreshLists();
      toast.success(`Moved to ${stageLabels[stage] ?? stage}`);
      return true;
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to change stage'));
      return false;
    }
  };

  const handleSetStage = async (stage: string) => {
    if (opp.stage === stage) return;
    const fromIdx = stageSteps.indexOf(opp.stage);
    const toIdx = stageSteps.indexOf(stage);
    if (fromIdx !== -1 && toIdx !== -1 && toIdx < fromIdx) {
      setStageBackTarget(stage);
      return;
    }
    await commitStageChange(stage);
  };

  const submitStageBack = async (reason: string) => {
    if (!stageBackTarget) return;
    setStageBackBusy(true);
    const ok = await commitStageChange(stageBackTarget, reason);
    setStageBackBusy(false);
    if (ok) setStageBackTarget(null);
  };

  const handleSetHeat = async (heat: string) => {
    if ((opp.heat ?? '').toLowerCase() === heat) return;
    const prevOpp = opp;
    setOpp(o => ({ ...o, heat }));
    try {
      const saved = await OpportunitiesApi.changeHeat(opp.id, heat);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      refreshLists();
      toast.success(`Deal heat set to ${heat}`);
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to update deal heat'));
    }
  };

  const [inlineEdit, setInlineEdit] = useState<'probability' | 'expectedClose' | null>(null);
  const [probabilityDraft, setProbabilityDraft] = useState('');
  const [expectedCloseDraft, setExpectedCloseDraft] = useState('');
  const [inlineSaving, setInlineSaving] = useState(false);

  const saveProbability = async (pct: number) => {
    if (Number.isNaN(pct) || pct < 0 || pct > 100) {
      toast.error('Probability must be between 0 and 100.');
      return;
    }
    setInlineSaving(true);
    const prevOpp = opp;
    setOpp(o => ({ ...o, probability: pct }));
    try {
      const saved = await OpportunitiesApi.changeProbability(opp.id, pct);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      refreshLists();
      toast.success('Probability updated');
      setInlineEdit(null);
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to update probability'));
    } finally {
      setInlineSaving(false);
    }
  };

  const saveExpectedClose = async (dateStr: string) => {
    setInlineSaving(true);
    const prevOpp = opp;
    setOpp(o => ({ ...o, expectedClose: dateStr }));
    try {
      const saved = await OpportunitiesApi.updateDetails(opp.id, { expected_close_date: dateStr || null });
      setOpp(toOpportunity(saved as Record<string, unknown>));
      refetch();
      refreshLists();
      toast.success(dateStr ? 'Expected close date updated' : 'Expected close date cleared');
      setInlineEdit(null);
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to update expected close date'));
    } finally {
      setInlineSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-sm">
          <Link to={backToList} className="shrink-0 font-medium text-muted-foreground transition-colors hover:text-foreground">Opportunities</Link>
          <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground/50" />
          <span className="truncate font-semibold text-foreground">{opp.name}</span>
        </nav>
        <Link to={backToList} className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium transition-colors hover:bg-accent">
          <ArrowLeft className="h-4 w-4" /> Back to Opportunities
        </Link>
      </div>

      <div className="rounded-xl border border-border bg-card p-4 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4 sm:flex-nowrap">
          <div className="flex min-w-0 items-center gap-3.5">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-primary text-base font-bold text-primary-foreground">
              {opp.name.trim().charAt(0).toUpperCase() || '?'}
            </div>
            <div className="min-w-0">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                {canRename ? (
                  <InlineEditCell
                    ariaLabel="deal name"
                    value={opp.name}
                    placeholder="Deal name"
                    display={(
                      <h2 title={opp.name} className="min-w-0 break-words text-lg font-bold leading-tight tracking-tight text-foreground">{opp.name}</h2>
                    )}
                    onSave={renameDeal}
                  />
                ) : (
                  <h2 title={opp.name} className="min-w-0 break-words text-lg font-bold leading-tight tracking-tight text-foreground">{opp.name}</h2>
                )}
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-0.5 text-xs">
                <span className="inline-flex min-w-0 items-center gap-1.5">
                  <span className="font-semibold uppercase tracking-wide text-muted-foreground/70">Account</span>
                  {opp.accountId ? (
                    <Link to={`/accounts?account_id=${opp.accountId}`} className="truncate font-medium text-foreground hover:underline" title={`Open ${opp.company}`}>{opp.company}</Link>
                  ) : (
                    <span className="truncate font-medium text-foreground">{opp.company || '—'}</span>
                  )}
                  {opp.region && (
                    <span className="whitespace-nowrap text-muted-foreground">· {opp.region}</span>
                  )}
                </span>
                {opp.primaryContactName && (
                  <span className="inline-flex items-center gap-1.5">
                    <span className="font-semibold uppercase tracking-wide text-muted-foreground/70">Primary contact</span>
                    {opp.primaryContactId ? (
                      <Link to={`/contacts?contact_id=${opp.primaryContactId}`} className="truncate font-medium text-foreground hover:underline" title={`Open ${opp.primaryContactName}`}>{opp.primaryContactName}</Link>
                    ) : (
                      <span className="truncate font-medium text-foreground">{opp.primaryContactName}</span>
                    )}
                  </span>
                )}
                {opp.createdAt && (
                  <span className="inline-flex items-center gap-1.5" title={`Created ${formatDateTime(opp.createdAt)}`}>
                    <span className="font-semibold uppercase tracking-wide text-muted-foreground/70">Created</span>
                    <span className="whitespace-nowrap font-medium text-foreground">{formatDate(opp.createdAt)}</span>
                  </span>
                )}
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                <span
                  className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-bold ${isProvisionalWon ? 'bg-warning/15 text-warning' : (stageColors[opp.stage] ?? 'bg-muted text-muted-foreground')}`}
                  title={isProvisionalWon ? 'Provisional win — revenue not booked yet' : 'Current pipeline stage'}
                >
                  {isProvisionalWon ? 'Won · provisional' : (stageLabels[opp.stage] ?? opp.stage)}
                </span>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-muted/50 px-2.5 py-0.5 text-xs font-semibold text-foreground">
                  <span className="max-w-[150px] truncate">{opp.owner}</span>
                </span>
                <span className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/50 px-2.5 py-0.5 text-xs font-medium text-muted-foreground">
                  <Briefcase className="h-3 w-3" /> {opp.serviceLine}
                </span>
                {opp.additionalServiceOfferings?.map((o) => (
                  <span key={o.id}
                    className="inline-flex items-center rounded-full border border-border bg-muted/50 px-2 py-0.5 text-xs text-muted-foreground"
                    title="Additional service offering (the primary owns the revenue)">
                    +{o.name}
                  </span>
                ))}
                {opp.originatingLeadId && (
                  <Link to={`/leads?lead_id=${opp.originatingLeadId}`} className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/50 px-2.5 py-0.5 text-xs font-medium text-foreground hover:bg-accent" title="Open the lead this opportunity was promoted from">
                    <Inbox className="h-3 w-3" /> From lead
                  </Link>
                )}
              </div>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
            <BookmarkToggle entityType="opportunity" entityId={opp.id} label={opp.name} className="rounded-lg border-border bg-card text-warning hover:bg-accent" />
            {isClosedWon ? (
              <>
                {isProvisionalWon && canFinalize && (
                  <button onClick={() => setFinalizeOpen(true)} data-testid="open-finalize-win" title="Book the revenue for this provisional win (executed contract or approved exception)"
                    className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-success/30 bg-success/10 px-3 py-1.5 text-xs font-semibold text-success transition-colors hover:bg-success/15">
                    <Trophy className="h-3.5 w-3.5" /> Finalize (book revenue)
                  </button>
                )}
                <button onClick={() => setShowDownSizeModal(true)} data-testid="open-down-size-dialog"
                  className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent">
                  <TrendingDown className="h-3.5 w-3.5" /> Down-Size
                </button>
                {(canFinalize || (isProvisionalWon && user?.id === opp.ownerUserId)) && (
                  <button onClick={() => setShowRevertWonModal(true)} data-testid="open-revert-won" title="Correct a mis-booked win — the deal returns to Closing; reason is captured in the audit trail"
                    className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent">
                    Revert win…
                  </button>
                )}
              </>
            ) : isClosedLost ? (
              <button onClick={() => setShowReopenModal(true)} data-testid="reopen-closed-lost" title="Re-open this opportunity (sales_manager+ only; within 90 days of close)"
                className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent">
                Re-open deal
              </button>
            ) : (
              <>
                <button onClick={() => setShowEditDrawer(true)} data-testid="open-edit-deal" title="Edit deal details"
                  className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent">
                  <Pencil className="h-3.5 w-3.5" /> Edit
                </button>
                <button onClick={() => setCloseDialogOutcome('won')} data-testid="open-mark-won" title="Records a provisional win. A sales manager finalizes it (executed contract or approved exception) to book the revenue."
                  className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-success/30 bg-success/10 px-3 py-1.5 text-xs font-semibold text-success transition-colors hover:bg-success/15">
                  <Trophy className="h-3.5 w-3.5" /> Mark Won
                </button>
                <button onClick={() => setCloseDialogOutcome('lost')} data-testid="open-mark-lost"
                  className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-1.5 text-xs font-semibold text-destructive transition-colors hover:bg-destructive/15">
                  <XCircle className="h-3.5 w-3.5" /> Mark Lost
                </button>
              </>
            )}
            {canDeleteOpp && (
              <button onClick={() => setShowDeleteOpp(true)} aria-label="Delete opportunity" title="Delete this opportunity (soft — recoverable)"
                className="inline-flex items-center justify-center rounded-lg border border-destructive/30 bg-destructive/10 px-2.5 py-1.5 text-xs font-semibold text-destructive transition-colors hover:bg-destructive/15">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>
      </div>

      <ConfirmActionDialog
        open={showDeleteOpp}
        onClose={() => setShowDeleteOpp(false)}
        onConfirm={deleteOpp}
        tone="danger"
        title="Delete opportunity?"
        confirmLabel="Delete"
        message={<><span className="font-medium text-foreground">{opp.name}</span> will be removed from the pipeline and reports. This is a soft delete — recoverable by an admin; nothing is permanently erased.</>}
      />

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {(() => {
          const editable = !isClosedWon && !isClosedLost;
          const probabilityNeedsInput = editable && opp.probability === 0;
          const expectedCloseNeedsInput = editable && !opp.expectedClose;
          const tileClass = 'rounded-xl border-2 border-foreground/15 dark:border-border p-3 shadow-md';
          return (
            <>
              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0 }}>
                <MetricCard icon={DollarSign} tone="primary"
                  label={isClosedWon ? 'Closed Amount' : 'Deal Value'}
                  value={
                    isClosedWon && opp.wonAmount !== undefined
                      ? formatCurrency(opp.wonAmount, opp.wonCurrency ?? opp.currency)
                      : formatCurrency(opp.value, opp.currency)
                  }
                  sublabel={
                    isClosedWon
                      ? opp.wonAmount !== undefined
                        ? `Pursued at ${formatCurrency(opp.value, opp.currency)}`
                        : 'Estimate — no closed amount captured'
                      : undefined
                  }
                  valueClassName="text-xl whitespace-nowrap" className={tileClass} />
              </motion.div>

              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.05 }}>
                <MetricCard icon={Target} tone="success" label="Probability"
                  valueClassName="text-xl whitespace-nowrap" className={tileClass}
                  value={inlineEdit === 'probability' ? (
                    <span className="flex items-center gap-1">
                      <input type="number" min={0} max={100} autoFocus value={probabilityDraft} disabled={inlineSaving}
                        onChange={(e) => setProbabilityDraft(e.target.value)}
                        onKeyDown={(e) => { if (e.key === 'Enter') saveProbability(Number(probabilityDraft)); if (e.key === 'Escape') setInlineEdit(null); }}
                        className="w-14 rounded-md border border-input bg-background px-1.5 py-0.5 text-base font-semibold text-foreground outline-none focus:ring-2 focus:ring-ring" />
                      <button onClick={() => saveProbability(Number(probabilityDraft))} disabled={inlineSaving} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Save"><CheckCircle2 className="h-4 w-4" /></button>
                      <button onClick={() => setInlineEdit(null)} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Cancel"><X className="h-4 w-4" /></button>
                    </span>
                  ) : editable ? (
                    <button type="button" title="Click to set probability"
                      onClick={() => { setProbabilityDraft(String(opp.probability)); setInlineEdit('probability'); }}
                      className="group inline-flex items-center gap-1.5 hover:underline">
                      {opp.probability}%
                      <Pencil className="h-3 w-3 shrink-0 text-muted-foreground/50 group-hover:text-muted-foreground" />
                    </button>
                  ) : `${opp.probability}%`}
                  footer={(probabilityNeedsInput && inlineEdit !== 'probability') ? (
                    <button type="button"
                      onClick={() => { setProbabilityDraft(String(opp.probability)); setInlineEdit('probability'); }}
                      title="Not set yet — click to fill it in"
                      className="inline-flex items-center gap-1 text-xs font-medium text-warning hover:underline">
                      <AlertCircle className="h-3 w-3 shrink-0" /> Needs input
                    </button>
                  ) : undefined} />
              </motion.div>

              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 }}>
                <MetricCard icon={Calendar} tone="info" label="Expected Close"
                  valueClassName="text-xl whitespace-nowrap" className={tileClass}
                  value={inlineEdit === 'expectedClose' ? (
                    <span className="flex items-center gap-1">
                      <input type="date" autoFocus value={expectedCloseDraft} disabled={inlineSaving}
                        onChange={(e) => setExpectedCloseDraft(e.target.value)}
                        onKeyDown={(e) => { if (e.key === 'Enter') saveExpectedClose(expectedCloseDraft); if (e.key === 'Escape') setInlineEdit(null); }}
                        className="w-[9.5rem] rounded-md border border-input bg-background px-1.5 py-0.5 text-sm font-semibold text-foreground outline-none focus:ring-2 focus:ring-ring" />
                      <button onClick={() => saveExpectedClose(expectedCloseDraft)} disabled={inlineSaving} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Save"><CheckCircle2 className="h-4 w-4" /></button>
                      <button onClick={() => setInlineEdit(null)} className="rounded p-0.5 text-muted-foreground hover:bg-accent" title="Cancel"><X className="h-4 w-4" /></button>
                    </span>
                  ) : editable ? (
                    <button type="button" title="Click to set the expected close date"
                      onClick={() => { setExpectedCloseDraft(opp.expectedClose ?? ''); setInlineEdit('expectedClose'); }}
                      className="group inline-flex items-center gap-1.5 hover:underline">
                      {formatDateShort(opp.expectedClose)}
                      <Pencil className="h-3 w-3 shrink-0 text-muted-foreground/50 group-hover:text-muted-foreground" />
                    </button>
                  ) : formatDateShort(opp.expectedClose)}
                  footer={(expectedCloseNeedsInput && inlineEdit !== 'expectedClose') ? (
                    <button type="button"
                      onClick={() => { setExpectedCloseDraft(opp.expectedClose ?? ''); setInlineEdit('expectedClose'); }}
                      title="Not set yet — click to fill it in"
                      className="inline-flex items-center gap-1 text-xs font-medium text-warning hover:underline">
                      <AlertCircle className="h-3 w-3 shrink-0" /> Needs input
                    </button>
                  ) : undefined} />
              </motion.div>

              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 }}>
                <MetricCard icon={Clock} tone={opp.daysInStage > 14 ? 'warning' : 'neutral'} label="Days in Stage"
                  value={`${opp.daysInStage}d`}
                  valueClassName="text-xl whitespace-nowrap" className={tileClass} />
              </motion.div>
            </>
          );
        })()}
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.2 }}
          className="rounded-xl border-2 border-foreground/15 dark:border-border bg-card p-3 shadow-md"
        >
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Deal Team</p>
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">
              {opp.owner.split(' ').map((n) => n[0]).join('').slice(0, 2)}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium">{opp.owner}</p>
              <p className="text-xs text-muted-foreground">
                Owner{opp.team.length > 0 ? ` · +${opp.team.length} team` : ''}
              </p>
            </div>
            {canReassign && (
              isClosed ? (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      disabled
                      aria-label="Reassign owner (unavailable on a closed deal)"
                      className="shrink-0 rounded-md p-1.5 text-muted-foreground/50"
                    >
                      <UserPlus2 className="h-4 w-4" />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent side="left">
                    A closed deal keeps its owner — the result is already credited to them.
                  </TooltipContent>
                </Tooltip>
              ) : (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      onClick={() => setShowReassign(true)}
                      aria-label="Reassign owner"
                      data-testid="deal-reassign-owner"
                      className="shrink-0 rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                    >
                      <UserPlus2 className="h-4 w-4" />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent side="left">Reassign owner</TooltipContent>
                </Tooltip>
              )
            )}
          </div>
        </motion.div>
      </div>

      <div className="grid gap-4 lg:grid-cols-2 lg:items-stretch">
      {(() => {
        const isWon = opp.stage === 'closed_won';
        const isLost = opp.stage === 'closed_lost';
        const openIdx = stageSteps.indexOf(opp.stage);
        const steps: Array<{ key: string; label: string; kind: 'stage' | 'won' | 'lost' }> = [
          ...stageSteps.map((s) => ({ key: s, label: stageLabels[s], kind: 'stage' as const })),
          ...(isWon ? [{ key: 'closed_won', label: 'Won', kind: 'won' as const }] : []),
          ...(isLost ? [{ key: 'closed_lost', label: 'Lost', kind: 'lost' as const }] : []),
        ];
        const curIdx = isWon || isLost ? steps.length - 1 : openIdx;
        const statusText = isWon
          ? (isProvisionalWon ? 'Won · provisional' : 'Won')
          : isLost ? 'Lost' : `Stage ${openIdx + 1} of ${stageSteps.length}`;
        const statusColor = isWon
          ? (isProvisionalWon ? 'text-warning' : 'text-success')
          : isLost ? 'text-destructive' : 'text-primary';
        return (
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className="flex h-full flex-col justify-center rounded-xl border border-border bg-card p-5 shadow-card"
          >
            <div className="mb-1.5 flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              <span>Deal Flow</span>
              <span className={statusColor}>{statusText}</span>
            </div>
            {!isWon && !isLost && (
              <p className="mb-4 text-[11px] italic text-muted-foreground">click a stage to advance</p>
            )}
            <div className="flex items-start">
              {steps.map((s, i) => {
                const done = !isLost && i < curIdx;
                const active = i === curIdx;
                const clickable = s.kind === 'stage' && !active && !isWon && !isLost
                  && (i < curIdx || i === curIdx + 1);
                const circle =
                  s.kind === 'won' ? (isProvisionalWon ? 'bg-warning text-white' : 'bg-success text-white') :
                  s.kind === 'lost' ? 'bg-destructive text-white' :
                  active ? 'bg-primary text-primary-foreground ring-4 ring-primary/20 ring-offset-1 ring-offset-card' :
                  done ? 'bg-primary text-primary-foreground' :
                  `border-2 border-border bg-muted text-muted-foreground ${clickable ? 'group-hover:bg-primary/20 group-hover:text-primary' : ''}`;
                const glyph =
                  s.kind === 'won' ? '★' :
                  s.kind === 'lost' ? '✕' :
                  done ? '✓' : i + 1;
                return (
                  <div key={s.key} className={`flex items-center ${i < steps.length - 1 ? 'flex-1' : ''}`}>
                    <button
                      type="button"
                      disabled={!clickable}
                      onClick={() => clickable && handleSetStage(s.key)}
                      title={clickable ? `Move to ${s.label}` : undefined}
                      className={`group flex flex-col items-center gap-1.5 ${clickable ? 'cursor-pointer' : 'cursor-default'}`}
                    >
                      <div className={`flex h-10 w-10 items-center justify-center rounded-full text-sm font-bold transition ${circle}`}>
                        {glyph}
                      </div>
                      <span className={`text-sm ${active ? 'font-semibold text-foreground' : `text-muted-foreground ${clickable ? 'group-hover:text-foreground' : ''}`}`}>{s.label}</span>
                    </button>
                    {i < steps.length - 1 && (
                      <div className={`mx-1 mt-5 h-1 flex-1 self-start rounded-full ${!isLost && i < curIdx ? 'bg-primary' : 'bg-border'}`} />
                    )}
                  </div>
                );
              })}
            </div>
            <div className="mt-5 border-t border-border/60 pt-4">
              <div className="mb-2 flex items-center justify-between gap-2">
                <p className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-primary">
                  <Flame className="h-3 w-3 text-warning" /> Deal heat
                </p>
                <span
                  className="text-[11px] italic text-muted-foreground"
                  title="You set deal heat manually — it reflects your read on the deal."
                >
                  set manually
                </span>
              </div>
              <div className="flex flex-wrap gap-2">
                {([['sizzling', 'Sizzling'], ['hot', 'Hot'], ['warm', 'Warm'], ['cold', 'Cold'], ['comatose', 'Comatose']] as const).map(([k, label]) => {
                  const on = (opp.heat ?? '').toLowerCase() === k;
                  return (
                    <button
                      key={k}
                      onClick={() => handleSetHeat(k)}
                      disabled={isClosedWon || isClosedLost}
                      className={`rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${on ? 'border-warning bg-warning text-white' : 'border-border bg-card text-muted-foreground hover:bg-accent hover:text-foreground'}`}
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
            </div>
          </motion.div>
        );
      })()}

      <div className="flex h-full flex-col justify-center rounded-xl border border-border border-l-2 border-l-primary/40 bg-card p-5 shadow-card">
        {(() => {
          const openIdx = stageSteps.indexOf(opp.stage);
          const nextStage = openIdx >= 0 && openIdx < stageSteps.length - 1 ? stageSteps[openIdx + 1] : null;
          const nextLabel = nextStage ? stageLabels[nextStage] : null;
          const terminal = isClosedWon || isClosedLost;
          const guidance = STAGE_GUIDANCE[opp.stage];
          const wsData = workspaceState.status === 'ok' || workspaceState.status === 'partial' ? workspaceState.data : null;
          const closedWonRung = wsData?.readiness?.closed_won;
          const contractOnFile = !terminal && !!closedWonRung?.ready
            && closedWonRung.reasons?.[0]?.toLowerCase().includes('document');

          const blockingAction = (() => {
            if (terminal || !wsData?.readiness) return null;
            const key = STAGE_EXIT_RUNG[opp.stage];
            if (key) {
              const rung = wsData.readiness[key];
              if (rung && !rung.ready) {
                const a = RUNG_ACTIONS[key];
                return {
                  label: a.label,
                  hint: a.hint,
                  why: rung.blockers?.[0] ?? 'This step is not done yet.',
                  run: () => {
                    if (key === 'closed_won') { setCloseDialogOutcome('won'); return; }
                    if (key === 'contract_request') { setShowLogActivity(true); return; }
                    document.getElementById('deal-proposals')
                      ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    if (key === 'proposal') proposalsRef.current?.openDraft();
                    else proposalsRef.current?.sendLatestDraft();
                  },
                };
              }
            }
            return null;
          })();
          return (
            <>
              {contractOnFile && (
                <button
                  type="button"
                  onClick={() => setCloseDialogOutcome('won')}
                  className="mb-3 flex w-full items-start gap-2 rounded-lg border border-success/30 bg-success/5 p-2.5 text-left transition-colors hover:bg-success/10"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                  <span className="text-xs text-foreground/90">
                    <span className="font-semibold text-success">Signed contract on file.</span>{' '}
                    Ready to review and mark this deal Won — click to open Mark Won.
                  </span>
                </button>
              )}
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-primary">
                    Current stage · {stageLabels[opp.stage] ?? opp.stage}
                  </p>
                  <p className="mt-1 text-lg font-bold tracking-tight text-foreground">
                    {terminal ? (isClosedWon ? 'Deal won' : 'Deal lost')
                      : blockingAction ? blockingAction.label
                      : nextLabel ? `Advance to ${nextLabel}`
                      : 'Ready to close'}
                  </p>
                  <p className="mt-0.5 text-sm text-muted-foreground" data-testid="stage-subline">
                    {terminal ? 'This deal is closed — no further stage moves.'
                      : blockingAction ? blockingAction.why
                      : nextLabel ? 'Everything this stage needs is done — ready to advance.'
                      : 'Mark the deal Won or Lost to close it out.'}
                  </p>
                </div>
                {!terminal && (
                  <div className="flex shrink-0 items-center gap-2">
                    {blockingAction && (
                      <button
                        onClick={blockingAction.run}
                        data-testid="stage-primary-action"
                        title={blockingAction.hint}
                        className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground transition-colors hover:bg-primary/90"
                      >
                        <ArrowRight className="h-4 w-4" /> {blockingAction.label}
                      </button>
                    )}
                    <button
                      onClick={() => {
                        if (blockingAction) {
                          setConfirmAdvance({
                            stage: stageLabels[opp.stage] ?? opp.stage,
                            nextStage: nextLabel ?? 'the next stage',
                            blocker: blockingAction.why,
                          });
                          return;
                        }
                        void handleAdvanceStage();
                      }}
                      data-testid={blockingAction ? 'stage-advance' : 'stage-primary-action'}
                      className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-sm transition-colors ${
                        blockingAction
                          ? 'border border-border bg-card font-medium hover:bg-accent'
                          : 'bg-primary font-semibold text-primary-foreground hover:bg-primary/90'
                      }`}
                    >
                      {!blockingAction && (nextLabel
                        ? <ArrowRight className="h-4 w-4" />
                        : <Trophy className="h-4 w-4" />)}
                      {nextLabel ? <>Advance to {nextLabel}</> : <>Close the deal</>}
                    </button>
                    <button onClick={() => setShowLogActivity(true)}
                      className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium transition-colors hover:bg-accent">
                      <MessageSquarePlus className="h-3.5 w-3.5" /> Log activity
                    </button>
                  </div>
                )}
              </div>

              {guidance && (
                <div className="mt-3 space-y-1.5 border-t border-border/60 pt-2.5 text-xs">
                  <p className="leading-snug text-muted-foreground">
                    <span className="font-semibold text-foreground/80">Means: </span>
                    {guidance.meaning}
                  </p>
                  <p className="leading-snug text-muted-foreground">
                    <span className="font-semibold text-foreground/80">Then: </span>
                    {guidance.whatHappensNext}
                  </p>
                  {guidance.successCriteria.length > 0 && (
                    <div className="flex flex-wrap gap-x-3 gap-y-0.5 pt-0.5"
                         data-testid="stage-criteria">
                      <span className="text-muted-foreground/80">Needs:</span>
                      {guidance.successCriteria.map((c, i) => (
                        <span key={i} className="inline-flex items-center gap-1 text-muted-foreground">
                          <span aria-hidden className="text-muted-foreground/50">·</span>
                          {c}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </>
          );
        })()}
      </div>
      </div>

      <ConfirmActionDialog
        open={!!confirmAdvance}
        onClose={() => setConfirmAdvance(null)}
        onConfirm={handleAdvanceStage}
        title={`Move to ${confirmAdvance?.nextStage ?? ''}?`}
        confirmLabel={`Yes, move to ${confirmAdvance?.nextStage ?? ''}`}
        message={
          <>
            This deal is still in <strong>{confirmAdvance?.stage}</strong>, and
            this stage is not finished:
            <span className="mt-2 block rounded-md border border-border bg-muted/40 px-3 py-2 text-foreground">
              {confirmAdvance?.blocker}
            </span>
            <span className="mt-2 block">
              You can move it anyway — the stage is guidance, not a lock.
            </span>
          </>
        }
      />

      {isProvisionalWon && (
        <div className="flex items-start gap-2 rounded-xl border border-warning/30 bg-warning/5 p-3 text-sm">
          <Shield className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
          <p className="text-foreground/90">
            <span className="font-semibold text-warning">Provisional win — revenue not booked yet.</span>{' '}
            A sales manager finalizes it (with an executed contract or an approved exception), or a CLM-executed
            contract books it automatically. It counts as a firm win in Revenue Attainment only once finalized.
          </p>
        </div>
      )}

      <div className="flex items-center gap-1 border-b border-border">
        {([['overview', 'Overview'], ['activity', 'Activity']] as const).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setDealTab(key)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors ${
              dealTab === key ? 'border-primary text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <AiInsightsDrawer
        ref={coachDrawerRef}
        hideTrigger
        title="Deal Coach"
        description="The agent's assessment of this deal — deterministic signals & risks, narrated by the LLM."
      >
        <DealCoachCard opportunityId={opp.id} onReassessed={() => workspaceState.retry()} />
      </AiInsightsDrawer>

      {dealTab === 'overview' && (<>
      <div className="grid gap-4 lg:grid-cols-2 lg:items-stretch">
        <WorkspaceNextBestActionCallout state={workspaceState} />

        <WorkspaceHealthCard
          state={workspaceState}
          onExpandCoach={() => coachDrawerRef.current?.open()}
        />
      </div>

      <WorkspaceReadinessStrip state={workspaceState} />

      <div className="grid gap-6 lg:grid-cols-3">
        <DealGoalsCard opportunityId={opp.id} accountId={opp.accountId ?? null} />
        <DealPartnersCard opportunityId={opp.id} />
        <DealProposalsCard
          ref={proposalsRef}
          opportunityId={opp.id}
          accountId={opp.accountId ?? null}
          defaultAmount={opp.value}
          defaultCurrency={opp.currency}
          isOpenDeal={opp.stage !== 'closed_won' && opp.stage !== 'closed_lost'}
          onChanged={() => { refetch(); workspaceState.retry(); }}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-2 lg:items-stretch">
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ delay: 0.15 }}
          className="flex min-h-0 flex-col"
        >
          <RecordHistoryCard
            entityType="opportunities"
            entityId={opp.id}
            className="p-5"
            fill
            headerActions={(
              <div className="flex items-center gap-3">
                <button
                  onClick={() => setShowLogActivity(true)}
                  className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
                >
                  <MessageSquarePlus className="h-3 w-3" /> Log Activity
                </button>
                <Link to="/activities" className="text-xs text-primary hover:underline">View All</Link>
              </div>
            )}
            activity={<WorkspaceTimeline state={workspaceState} />}
          />
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="flex h-full min-h-0 flex-col rounded-xl border border-border bg-card p-5 shadow-card"
        >
          <AttachmentPanel entityType="opportunity" entityId={opp.id} />
        </motion.div>
      </div>

      </>)}

      {dealTab === 'activity' && (
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">

          <AIInsightStrip opp={opp} atRiskHeat={atRiskHeat} />

          <CallPrepPanel opportunityId={opp.id} />

          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            className="rounded-xl border border-border bg-card p-5 shadow-card"
          >
            <MyTasksPanel
              opportunityId={opp.id}
              onChanged={() => workspaceState.retry()}
            />
          </motion.div>

          <DealNotesCard
            opp={opp}
            editable={!isClosedWon && !isClosedLost}
            onSaved={(fresh) => setOpp(fresh)}
          />
        </div>

        <div className="space-y-6">
          {opp.team.length > 0 && (
            <motion.div
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.05 }}
              className="rounded-xl border border-border bg-card p-5 shadow-card"
            >
              <h3 className="mb-3 text-sm font-semibold">Team Members</h3>
              <div className="space-y-3">
                {opp.team.map((member) => (
                  <div key={member} className="flex items-center gap-3">
                    <div className="flex h-9 w-9 items-center justify-center rounded-full bg-secondary text-xs font-bold text-secondary-foreground">
                      {member.split(' ').map((n) => n[0]).join('')}
                    </div>
                    <div>
                      <p className="text-sm font-medium">{member}</p>
                      <p className="text-xs text-muted-foreground">Pre-Sales / Support</p>
                    </div>
                  </div>
                ))}
              </div>
            </motion.div>
          )}

          <WorkspaceBuyingCommitteeCard state={workspaceState} />

          <WorkspaceRelationshipIntelligenceCard state={workspaceState} />

        </div>
      </div>
      )}

      <Dialog open={showDownSizeModal} onOpenChange={(o) => { if (!o) setShowDownSizeModal(false); }}>
        <DialogContent
          className="max-w-md gap-0 rounded-xl sm:rounded-xl border-border bg-card"
          data-testid="down-size-dialog"
        >
            <div className="mb-4 flex items-center gap-3">
              <div className="rounded-lg bg-warning/10 p-2">
                <TrendingDown className="h-5 w-5 text-warning" />
              </div>
              <div className="flex-1">
                <DialogTitle className="text-lg font-bold">Down-Size Engagement</DialogTitle>
                <p className="text-xs text-muted-foreground">{opp.name}</p>
              </div>
            </div>

            <div className="mb-4 rounded-lg border border-border bg-muted/50 p-3 text-xs text-muted-foreground">
              Current Total Contract Value: <span className="font-semibold text-foreground">{formatCurrency(opp.value, opp.currency)}</span>
              <br />
              Currency: <span className="font-mono">{opp.currency}</span> (auto-derived)
            </div>

            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">
                  New Total Contract Value *
                </label>
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  placeholder="e.g. 600000"
                  value={downSizeNewTcv}
                  onChange={(e) => setDownSizeNewTcv(e.target.value)}
                  {...downSizeGuard.mark('tcv')}
                  className={cn('h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring',
                                downSizeGuard.bad('tcv'))}
                />
                <FieldError guard={downSizeGuard} field="tcv" />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">
                  New End Date (optional)
                </label>
                <input
                  type="date"
                  value={downSizeEndDate}
                  onChange={(e) => setDownSizeEndDate(e.target.value)}
                  className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">
                  Reason
                </label>
                <textarea
                  rows={3}
                  placeholder="e.g. Customer reduced scope from 12 → 6 months..."
                  value={downSizeReason}
                  onChange={(e) => setDownSizeReason(e.target.value)}
                  className="w-full resize-none rounded-lg border border-input bg-background p-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">
                  Supporting Email Reference (optional)
                </label>
                <input
                  type="text"
                  placeholder="e.g. Outlook message-id or URL"
                  value={downSizeEmailRef}
                  onChange={(e) => setDownSizeEmailRef(e.target.value)}
                  className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
            </div>

            <div className="mt-6 flex gap-2">
              <button
                onClick={() => setShowDownSizeModal(false)}
                className="flex-1 rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-accent transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleSubmitDownSize}
                className="flex-1 rounded-lg bg-warning px-4 py-2 text-sm font-medium text-white hover:bg-warning/90 transition-colors"
                data-testid="confirm-down-size"
              >
                Confirm Down-Size
              </button>
            </div>
        </DialogContent>
      </Dialog>

      <LogActivityModal
        open={showLogActivity}
        onClose={() => setShowLogActivity(false)}
        onLogged={() => {
          workspaceState.retry();
        }}
        opportunityId={opp.id}
        anchorLabel={opp.name}
      />

      <PromptDialog
        open={showReopenModal}
        title="Re-open deal"
        message={`This deal will return to Closing stage. Restricted to sales_manager+ within 90 days of close. Rationale is captured in the audit trail.`}
        label="Why are you re-opening this deal?"
        placeholder="e.g. Customer reconsidered after Q3 budget review."
        required
        confirmLabel="Re-open"
        busy={reopening}
        extra={
          <SupportingDocuments
            entityType="opportunity"
            entityId={opp.id}
            label="Attach re-open evidence"
            hint="Saved to this deal's Documents — e.g. the customer note that revived it."
          />
        }
        onConfirm={(reason) => submitReopen(reason)}
        onClose={() => setShowReopenModal(false)}
      />

      <PromptDialog
        open={!!stageBackTarget}
        title="Move to an earlier stage"
        message={stageBackTarget
          ? `Moving this deal back to ${stageLabels[stageBackTarget] ?? stageBackTarget} needs a reason — it's recorded in the audit trail.`
          : ''}
        label="Why are you moving the deal back?"
        placeholder="e.g. Customer paused; re-scoping the proposal."
        required
        confirmLabel="Move stage"
        busy={stageBackBusy}
        onConfirm={(reason) => submitStageBack(reason)}
        onClose={() => setStageBackTarget(null)}
      />

      <PromptDialog
        open={showRevertWonModal}
        title="Revert win"
        message={`This unwinds the win: the deal returns to Closing with its value to be re-called, and the book is corrected. Contract-backed wins and wins with recorded actuals cannot be reverted. The reason is captured in the audit trail.`}
        label="Why is this win being reverted?"
        placeholder="e.g. Booked against the wrong deal — duplicate of OPP-4F2A."
        required
        confirmLabel="Revert win"
        busy={revertingWon}
        extra={
          <SupportingDocuments
            entityType="opportunity"
            entityId={opp.id}
            label="Attach correction evidence"
            hint="Saved to this deal's Documents. Un-booking revenue is high-governance — the memo behind it belongs on the record."
          />
        }
        onConfirm={(reason) => submitRevertWon(reason)}
        onClose={() => setShowRevertWonModal(false)}
      />

      <CloseDealDialog
        open={closeDialogOutcome !== null || finalizeOpen}
        outcome={finalizeOpen ? 'won' : (closeDialogOutcome ?? 'won')}
        intent={finalizeOpen ? 'finalize' : 'close'}
        opportunity={opp}
        onClose={() => { setCloseDialogOutcome(null); setFinalizeOpen(false); }}
        onClosed={(fresh) => { setOpp(fresh); refetch(); }}
      />

      <EditDealDrawer
        open={showEditDrawer}
        opportunity={opp}
        onClose={() => setShowEditDrawer(false)}
        onSaved={(fresh) => { setOpp(fresh); refetch(); }}
      />

      <ReassignOwnerModal
        open={showReassign}
        onClose={() => setShowReassign(false)}
        entityLabel="Deal"
        recordName={opp.name}
        currentOwnerName={opp.owner}
        ownerRoles={OPPORTUNITY_OWNER_ROLES}
        submit={(newOwnerUserId) =>
          OpportunitiesApi.reassign(opp.id, { new_owner_user_id: newOwnerUserId })
            .then((saved) => setOpp(toOpportunity(saved as Record<string, unknown>)))
        }
        onReassigned={() => refetch()}
      />
    </div>
  );
};


const DealNotesCard = ({
  opp,
  editable,
  onSaved,
}: {
  opp: Opportunity;
  editable: boolean;
  onSaved: (fresh: Opportunity) => void;
}) => {
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => { setDraft(null); }, [opp.id]);

  const handleSave = async () => {
    if (draft === null) return;
    const next = draft.trim() === '' ? null : draft;
    if (next === (opp.notes || null)) {
      setDraft(null);
      return;
    }
    setSaving(true);
    try {
      const saved = await OpportunitiesApi.updateDetails(opp.id, { notes: next });
      onSaved(toOpportunity(saved as Record<string, unknown>));
      setDraft(null);
      toast.success('Notes saved');
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to save notes'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.3 }}
      className="rounded-xl border border-border bg-card p-5 shadow-card"
    >
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold">Deal Notes</h3>
        {editable && draft === null && (
          <button
            onClick={() => setDraft(opp.notes ?? '')}
            className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
            data-testid="edit-deal-notes"
          >
            <Pencil className="h-3 w-3" /> {opp.notes?.trim() ? 'Edit' : 'Add notes'}
          </button>
        )}
      </div>
      {draft === null ? (
        opp.notes?.trim() ? (
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-muted-foreground">{opp.notes}</p>
        ) : (
          <p className="text-sm italic text-muted-foreground">
            {editable ? 'No notes yet — click Add notes to capture context.' : 'No notes were captured on this deal.'}
          </p>
        )
      ) : (
        <div>
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            autoFocus
            placeholder="Free-form notes — competitive intel, customer constraints, internal context…"
            className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
            rows={4}
          />
          <div className="mt-2 flex justify-end gap-2">
            <button
              onClick={() => setDraft(null)}
              disabled={saving}
              className="rounded-lg border border-border px-3 py-1.5 text-xs font-medium hover:bg-accent disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center gap-1 rounded-lg gradient-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50"
              data-testid="save-deal-notes"
            >
              {saving ? <Loader2 className="h-3 w-3 animate-spin" /> : <Check className="h-3 w-3" />}
              Save Notes
            </button>
          </div>
        </div>
      )}
    </motion.div>
  );
};



const sortRisks = (risks: CoachRisk[]): CoachRisk[] =>
  [...risks].sort((a, b) =>
    (a.coaching.priority - b.coaching.priority)
    || (a.severity === b.severity ? 0 : a.severity === 'high' ? -1 : 1));

const dedupeRisksByCode = (risks: CoachRisk[]): CoachRisk[] => {
  const seen = new Set<string>();
  return risks.filter((r) => (seen.has(r.code) ? false : (seen.add(r.code), true)));
};

const riskSeverityBadge: Record<CoachRisk['severity'], string> = {
  high: 'bg-destructive/10 text-destructive',
  medium: 'bg-warning/10 text-warning',
};

const DealCoachCard = ({ opportunityId, onReassessed }: { opportunityId: string; onReassessed?: () => void }) => {
  const [assessment, setAssessment] = useState<CoachAssessment | null>(null);
  const [loading, setLoading] = useState(true);
  const [reassessing, setReassessing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openRisks, setOpenRisks] = useState<Record<string, boolean>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setAssessment(await CoachApi.assessment(opportunityId));
    } catch (err) {
      setAssessment(null);
      setError(formatApiError(err, 'Deal Coach is unavailable'));
    } finally {
      setLoading(false);
    }
  }, [opportunityId]);

  useEffect(() => {
    setAssessment(null);
    setOpenRisks({});
    void load();
  }, [load]);

  const handleReassess = async () => {
    setReassessing(true);
    setError(null);
    try {
      setAssessment(await CoachApi.reassess(opportunityId));
      setOpenRisks({});
      onReassessed?.();
      toast.success('Deal Coach reassessed this deal from fresh evidence.');
    } catch (err) {
      toast.error(formatApiError(err, 'Reassessment failed'));
    } finally {
      setReassessing(false);
    }
  };

  const busy = loading || reassessing;
  const risks = assessment ? dedupeRisksByCode(sortRisks(assessment.risks ?? [])) : [];

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.05 }}
      className="rounded-xl border border-primary/25 bg-card dark:bg-primary/5 p-5 shadow-card"
      data-testid="deal-coach-card"
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Shield className="h-5 w-5 text-primary" />
        <h3 className="text-sm font-semibold">Deal Coach</h3>
        <span
          className="shrink-0 rounded-full bg-primary/10 px-1.5 text-xs font-medium uppercase tracking-wide text-primary"
          title={assessment
            ? `Signal source: real backend agent — assessment ${assessment.id} (trigger: ${assessment.trigger}, ${assessment.evidence_refs.length} evidence refs)`
            : 'Signal source: real backend agent'}
        >
          agent
        </span>
        {assessment?.assessed_at && (
          <span className="text-xs text-muted-foreground" title={formatDateTime(assessment.assessed_at)}>
            assessed {timeAgo(assessment.assessed_at) || '—'}
          </span>
        )}
        <button
          onClick={handleReassess}
          disabled={busy}
          className="ml-auto inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary/10 px-3 py-1.5 text-xs font-medium text-primary hover:bg-primary/20 disabled:opacity-50"
          data-testid="deal-coach-reassess"
        >
          {reassessing
            ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Coach is thinking…</>
            : <><RefreshCw className="h-3.5 w-3.5" /> Reassess</>}
        </button>
      </div>

      {loading && (
        <p className="inline-flex items-center gap-1.5 text-xs italic text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Coach is thinking… reading the deal's activities, meetings, and commitments.
        </p>
      )}

      {!loading && !assessment && error && (
        <div className="flex items-start gap-3 rounded-lg border border-destructive/30 bg-card dark:bg-destructive/5 p-3">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <div className="min-w-0 flex-1">
            <p className="text-xs font-semibold text-destructive">Couldn't load the coach's assessment</p>
            <p className="mt-0.5 text-xs text-muted-foreground">{error}</p>
          </div>
          <button
            onClick={() => void load()}
            className="shrink-0 rounded-md border border-border px-2.5 py-1 text-xs font-medium hover:bg-accent"
          >
            Retry
          </button>
        </div>
      )}

      {!loading && assessment && (
        <div className="space-y-4">
          {assessment.narrative && (
            <Markdown
              text={assessment.narrative}
              className="text-sm leading-relaxed text-foreground/90"
            />
          )}

          {risks.length === 0 ? (
            <div className="flex items-center gap-2 rounded-lg border border-success/30 bg-card dark:bg-success/5 p-3">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
              <p className="text-xs text-foreground/90">
                No structural risks from current evidence — keep the cadence.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              {risks.map((r, idx) => {
                const key = `${r.code}-${idx}`;
                const open = !!openRisks[key];
                return (
                  <div
                    key={key}
                    className={`rounded-lg border p-3 ${
                      r.severity === 'high'
                        ? 'border-destructive/30 bg-card dark:bg-destructive/5'
                        : 'border-warning/30 bg-card dark:bg-warning/5'
                    }`}
                  >
                    <div className="flex items-center gap-2">
                      <span className={`shrink-0 rounded-full px-1.5 text-xs font-medium uppercase tracking-wide ${riskSeverityBadge[r.severity]}`}>
                        {r.severity}
                      </span>
                      <p className="text-xs font-semibold leading-snug">{r.label}</p>
                    </div>
                    {r.evidence.length > 0 && (
                      <ul className="mt-1.5 space-y-0.5">
                        {r.evidence.map((line, i) => (
                          <li key={i} className="text-xs leading-relaxed text-muted-foreground">
                            {line}
                          </li>
                        ))}
                      </ul>
                    )}
                    <p className="mt-1.5 text-xs font-medium text-foreground/90">
                      Do: <span className="font-normal">{r.coaching.action}</span>
                    </p>
                    <button
                      type="button"
                      onClick={() => setOpenRisks((s) => ({ ...s, [key]: !s[key] }))}
                      className="mt-1.5 inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
                      aria-expanded={open}
                    >
                      {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                      {open ? 'Hide detail' : 'Why & what to expect'}
                    </button>
                    {open && (
                      <div className="mt-1.5 space-y-1 border-t border-border/60 pt-2">
                        <p className="text-xs leading-relaxed text-muted-foreground">
                          <span className="font-medium text-foreground/80">Impact:</span> {r.coaching.impact}
                        </p>
                        <p className="text-xs leading-relaxed text-muted-foreground">
                          <span className="font-medium text-foreground/80">Expected outcome:</span> {r.coaching.expected_outcome}
                        </p>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <p className="text-xs text-muted-foreground/80">
            Risk score {assessment.risk_score} (high = 3, medium = 1)
            {' · '}{assessment.evidence_refs.length} evidence ref{assessment.evidence_refs.length === 1 ? '' : 's'}
            {' · '}assessment <span className="font-mono">{assessment.id.slice(0, 8)}</span>
          </p>
        </div>
      )}
    </motion.div>
  );
};


const CallPrepPanel = ({ opportunityId }: { opportunityId: string }) => {
  const [loading, setLoading] = useState(false);
  const [brief, setBrief] = useState<string | null>(null);
  const [briefAt, setBriefAt] = useState<string | null>(null);
  const [loadingCached, setLoadingCached] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setBrief(null);
    setBriefAt(null);
    setExpanded(false);
    setLoadingCached(true);
    (async () => {
      try {
        const dec = await DecisionsApi.latest('AGT-04', 'opportunities', opportunityId) as
          | { output?: { brief_markdown?: string }; created_at?: string }
          | null;
        if (cancelled) return;
        if (dec && dec.output?.brief_markdown) {
          setBrief(dec.output.brief_markdown);
          setBriefAt(dec.created_at ?? null);
        }
      } catch {
      } finally {
        if (!cancelled) setLoadingCached(false);
      }
    })();
    return () => { cancelled = true; };
  }, [opportunityId]);
  const handleRun = async () => {
    setLoading(true);
    setBrief(null);
    setExpanded(false);
    try {
      const resp = await AgentsApi.callPrep({ opportunity_id: opportunityId }) as {
        output?: { brief_markdown?: string };
      };
      setBrief(resp.output?.brief_markdown ?? '(agent returned no brief)');
      setBriefAt(new Date().toISOString());
      toast.success('Call-prep brief ready — saved automatically');
    } catch (err) {
      toast.error(formatApiError(err, 'Call-prep agent failed'));
    } finally {
      setLoading(false);
    }
  };
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.1 }}
      className="rounded-xl border border-primary/20 bg-card dark:bg-primary/5 p-5"
    >
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold">Pre-meeting Call Prep</h3>
        </div>
        <button
          onClick={handleRun}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary/10 px-3 py-1.5 text-xs font-medium text-primary hover:bg-primary/20 disabled:opacity-50"
        >
          {loading ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Generating…</> : <><Sparkles className="h-3.5 w-3.5" /> {brief ? 'Regenerate brief' : 'Generate brief'}</>}
        </button>
      </div>
      {!brief && !loading && loadingCached && (
        <p className="text-xs italic text-muted-foreground inline-flex items-center gap-1.5">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading saved brief…
        </p>
      )}
      {!brief && !loading && !loadingCached && (
        <p className="text-xs italic text-muted-foreground">
          Click <span className="font-medium">Generate brief</span> to ask the agent for a who's-who, where-we-stand, open-items, talk-track, and risks brief for this deal. Result auto-saves so you don't need to re-run on the next visit. Run it ~1 hour before the customer call.
        </p>
      )}
      {loading && (
        <p className="text-xs italic text-muted-foreground">
          Agent is reading the deal's activity history + stakeholder graph and drafting a brief. Usually 5-15 seconds.
        </p>
      )}
      {brief && (
        <div className="space-y-2">
          <div className="relative rounded-lg border border-border bg-card overflow-hidden">
            <div
              className={`p-3 text-xs leading-relaxed text-foreground/90 transition-[max-height] duration-200 ${
                expanded ? 'max-h-none' : 'max-h-[5rem] overflow-hidden'
              }`}
            >
              <Markdown text={brief} />
            </div>
            {!expanded && (
              <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-card to-transparent" />
            )}
          </div>
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            className="text-xs font-medium text-primary hover:underline"
          >
            {expanded ? 'Show less' : 'Show more'}
          </button>
          {briefAt && (
            <p className="text-xs italic text-muted-foreground">
              Last refreshed <span className="font-medium not-italic text-foreground/80">{formatDateTime(briefAt)}</span> · click <span className="font-medium not-italic">Regenerate brief</span> to refresh
            </p>
          )}
        </div>
      )}
    </motion.div>
  );
};


const humanizeCode = (code: string): string => {
  const words = code.replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

type WorkspaceState = RemoteState<OpportunityWorkspaceRecord>;

const HealthScoreRubric = ({ rubric }: { rubric: WorkspaceHealthRubric }) => (
  <Popover>
    <PopoverTrigger asChild>
      <button
        type="button"
        aria-label="How is the Health score calculated?"
        className="ml-auto inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      >
        <HelpCircle className="h-3.5 w-3.5" />
        How is this scored?
      </button>
    </PopoverTrigger>
    <PopoverContent align="end" className="w-80 text-xs">
      <p className="mb-2 text-sm font-semibold">How the Health score works</p>
      <p className="mb-2 leading-snug text-muted-foreground">
        Your score is the <span className="font-medium text-foreground">exact sum</span> of the
        factors listed on the card — nothing hidden. Here's every factor the model can apply:
      </p>

      <div className="space-y-2">
        <div className="flex items-start gap-2">
          <span className="mt-0.5 shrink-0 rounded bg-muted px-1 font-mono font-semibold tabular-nums">
            {rubric.baseline}
          </span>
          <span className="leading-snug">
            <span className="font-medium">Baseline</span>
            <span className="text-muted-foreground"> — every open deal starts here.</span>
          </span>
        </div>

        <div className="flex items-start gap-2">
          <span className="mt-0.5 shrink-0 rounded bg-destructive/10 px-1 font-mono font-semibold tabular-nums text-destructive">
            −{rubric.risk_point_cost}
          </span>
          <span className="leading-snug">
            <span className="font-medium">Coach risk</span>
            <span className="text-muted-foreground">
              {' '}— subtracted for <em>each</em> weighted risk point the Deal Coach finds
              (so risks are counted once, never twice).
            </span>
          </span>
        </div>

        {rubric.credits.map((c) => (
          <div key={c.label} className="flex items-start gap-2">
            <span className="mt-0.5 shrink-0 rounded bg-success/10 px-1 font-mono font-semibold tabular-nums text-success">
              {c.points}
            </span>
            <span className="leading-snug">
              <span className="font-medium">{humanizeCode(c.label)}</span>
              <span className="text-muted-foreground"> — {c.when}</span>
            </span>
          </div>
        ))}
      </div>

      <div className="mt-3 border-t border-border/60 pt-2">
        <p className="mb-1 font-medium">Bands</p>
        <div className="flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground">
          {rubric.bands.map((b, i) => {
            const next = rubric.bands[i - 1];
            const range = i === 0
              ? `${b.min}+`
              : `${b.min}–${(next?.min ?? 101) - 1}`;
            return (
              <span key={b.band} className={bandColor(b.band as HealthBand)}>
                {b.label} <span className="tabular-nums">{range}</span>
              </span>
            );
          })}
        </div>
      </div>
    </PopoverContent>
  </Popover>
);

const WorkspaceHealthCard = ({ state, onExpandCoach }: { state: WorkspaceState; onExpandCoach?: () => void }) => (
  <RemoteBoundary
    state={state}
    emptyTitle="Health unavailable"
    emptyMessage="No workspace intelligence for this deal yet."
    loadingRows={4}
    compact
  >
    {(ws) => {
      const h: WorkspaceHealth = ws.health;
      const band = h.band as HealthBand;
      return (
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className={`rounded-xl border p-5 shadow-card ${bandBg(band)}`}
          data-testid="workspace-health-card"
        >
          <div className="mb-3 flex items-center gap-2">
            <Sparkles className={`h-5 w-5 ${bandColor(band)}`} />
            <h3 className="text-sm font-semibold">Health score</h3>
            <span
              className="shrink-0 rounded-full bg-primary/10 px-1.5 text-xs font-medium uppercase tracking-wide text-primary"
              title="Source: Opportunity Intelligence — the score is the exact sum of the factors below"
            >
              intelligence
            </span>
            {h.rubric && <HealthScoreRubric rubric={h.rubric} />}
          </div>
          <div className="flex flex-col gap-4">
            <div className="shrink-0">
              <div className="flex items-center gap-3">
                <span className={`text-4xl font-bold ${bandColor(band)}`}>{h.score}</span>
                <span className="mb-1 self-end text-sm text-muted-foreground">/100</span>
                <span className={`ml-auto inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${bandBg(band)} ${bandColor(band)}`}>
                  {bandLabel[band]}
                </span>
              </div>
              <div className="mt-3 h-2 w-full rounded-full bg-background/50">
                <motion.div
                  initial={{ width: 0 }}
                  animate={{ width: `${h.score}%` }}
                  transition={{ delay: 0.3, duration: 0.8 }}
                  className={`h-2 rounded-full ${bandBar(band)}`}
                />
              </div>
            </div>
            <ul className="grid flex-1 gap-1.5 border-t border-border/60 pt-3">
              {h.factors.map((f, i) => (
                <li key={`${f.label}-${i}`} className="flex items-start gap-2 text-xs">
                  <span
                    className={`mt-0.5 shrink-0 rounded px-1 font-mono font-semibold tabular-nums ${
                      f.points > 0 ? 'bg-success/10 text-success'
                      : f.points < 0 ? 'bg-destructive/10 text-destructive'
                      : 'bg-muted text-muted-foreground'
                    }`}
                  >
                    {f.points > 0 ? `+${f.points}` : f.points}
                  </span>
                  <span className="leading-snug text-foreground/90">
                    <span className="font-medium">{humanizeCode(f.label)}</span>
                    <span className="text-muted-foreground"> — {f.evidence}</span>
                  </span>
                </li>
              ))}
            </ul>
          </div>
          {onExpandCoach && (
            <div className="mt-4 border-t border-border/60 pt-3">
              <button
                type="button"
                onClick={onExpandCoach}
                data-testid="expand-deal-coach"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-primary hover:underline"
              >
                <Sparkles className="h-3.5 w-3.5" /> See the Deal Coach's full assessment <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </motion.div>
      );
    }}
  </RemoteBoundary>
);

const NBA_SOURCE_LABEL: Record<WorkspaceNextBestAction['source'], string> = {
  deal_coach: 'deal coach',
  readiness: 'readiness',
  cadence: 'cadence',
};

const WorkspaceNextBestActionCallout = ({ state }: { state: WorkspaceState }) => (
  <RemoteBoundary
    state={state}
    emptyTitle="No recommendation"
    emptyMessage="No workspace intelligence for this deal yet."
    loadingRows={2}
    compact
  >
    {(ws) => {
      const nba: WorkspaceNextBestAction = ws.recommendations.next_best_action;
      return (
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="rounded-xl border border-primary/25 bg-card dark:bg-primary/5 p-5 shadow-card"
          data-testid="workspace-next-best-action"
        >
          <div className="mb-2 flex items-center gap-2">
            <TrendingUp className="h-5 w-5 text-primary" />
            <h3 className="text-sm font-semibold">Next best action</h3>
            <span
              className="shrink-0 rounded-full bg-primary/10 px-1.5 text-xs font-medium uppercase tracking-wide text-primary"
              title="Source: Opportunity Intelligence — relayed from the source below"
            >
              {NBA_SOURCE_LABEL[nba.source] ?? nba.source}
            </span>
          </div>
          <p className="text-sm font-medium leading-snug text-foreground/90">{nba.action}</p>
          <p className="mt-1 text-xs text-muted-foreground">{nba.why}</p>
          {nba.evidence.length > 0 && (
            <ul className="mt-2 space-y-0.5 border-t border-border/60 pt-2">
              {nba.evidence.map((line, i) => (
                <li key={i} className="text-xs leading-relaxed text-muted-foreground">{line}</li>
              ))}
            </ul>
          )}
        </motion.div>
      );
    }}
  </RemoteBoundary>
);

const RUNG_ACTIONS: Record<keyof WorkspaceReadiness, { label: string; hint: string }> = {
  proposal:         { label: 'Draft a proposal',  hint: 'Opens the proposal editor.' },
  negotiation:      { label: 'Send the proposal', hint: 'Queues it for approval, then it goes to the customer.' },
  contract_request: { label: 'Record the reply',  hint: 'Log what the customer said about the proposal.' },
  closed_won:       { label: 'Mark the deal won', hint: 'Records the win for a manager to finalise.' },
};

const READINESS_RUNGS: { key: keyof WorkspaceReadiness; label: string }[] = [
  { key: 'proposal', label: 'Ready to propose' },
  { key: 'negotiation', label: 'Proposal sent' },
  { key: 'contract_request', label: 'Customer accepted' },
  { key: 'closed_won', label: 'Contract signed' },
];

const WorkspaceReadinessStrip = ({ state }: { state: WorkspaceState }) => (
  <RemoteBoundary
    state={state}
    emptyTitle="Nothing to check yet"
    emptyMessage="This deal has no activity to assess so far."
    loadingRows={2}
    compact
  >
    {(ws) => {
      const r: WorkspaceReadiness = ws.readiness;
      return (
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="rounded-xl border border-border bg-card p-5 shadow-card"
          data-testid="workspace-readiness-strip"
        >
          <div className="mb-3">
            <div className="flex items-center gap-2">
              <Target className="h-5 w-5 text-primary" />
              <h3 className="text-sm font-semibold">What this deal still needs</h3>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              Four things that must be true before it can close. They tick off as the work happens —
              this is guidance, not a lock.
            </p>
          </div>
          <div className="grid grid-cols-2 gap-2 xl:grid-cols-4">
            {READINESS_RUNGS.map(({ key, label }) => {
              const rung: WorkspaceReadinessRung = r[key];
              const firstLine = rung.ready
                ? (rung.reasons[0] ?? 'Ready.')
                : (rung.blockers[0] ?? 'Not ready.');
              return (
                <div
                  key={key}
                  className={`rounded-lg border p-3 ${
                    rung.ready
                      ? 'border-success/30 bg-card dark:bg-success/5'
                      : 'border-warning/30 bg-card dark:bg-warning/5'
                  }`}
                >
                  <div className="flex items-center gap-1.5">
                    {rung.ready
                      ? <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
                      : <AlertCircle className="h-4 w-4 shrink-0 text-warning" />}
                    <span className="text-xs font-semibold">{label}</span>
                    <span className={`ml-auto rounded-full px-1.5 text-xs font-medium uppercase tracking-wide ${
                      rung.ready ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning'
                    }`}>
                      {rung.ready ? 'done' : 'not yet'}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs leading-snug text-muted-foreground">{firstLine}</p>
                </div>
              );
            })}
          </div>
        </motion.div>
      );
    }}
  </RemoteBoundary>
);

export const committeeEngagementBadge = (
  engagement: string | undefined,
  lastTouchDays: number | null | undefined,
): { text: string; tone: string; hint: string } => {
  if (lastTouchDays == null) {
    return {
      text: 'Never contacted',
      tone: 'bg-warning/10 text-warning',
      hint: 'No activity logged with this contact on this deal yet.',
    };
  }
  if (engagement === 'engaged') {
    return {
      text: 'Active',
      tone: 'bg-success/10 text-success',
      hint: `Last activity on this deal ${lastTouchDays} day(s) ago.`,
    };
  }
  return {
    text: 'Gone quiet',
    tone: 'bg-muted text-muted-foreground',
    hint: `No activity with this contact on this deal for ${lastTouchDays} days.`,
  };
};

const WorkspaceBuyingCommitteeCard = ({ state }: { state: WorkspaceState }) => (
  <motion.div
    initial={{ opacity: 0, y: 10 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ delay: 0.1 }}
    className="rounded-xl border border-border bg-card p-5 shadow-card"
    data-testid="workspace-buying-committee"
  >
    <div className="mb-3 flex items-center gap-2">
      <Users className="h-5 w-5 text-primary" />
      <h3 className="text-sm font-semibold">Buying committee</h3>
    </div>
    <RemoteBoundary
      state={state}
      emptyTitle="No committee"
      emptyMessage="No contacts mapped to this account yet."
      loadingRows={3}
      compact
    >
      {(ws) => {
        const c: WorkspaceBuyingCommittee = ws.buying_committee;
        return (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="rounded-full bg-muted px-2 py-0.5 font-medium text-muted-foreground">
                {c.engaged_count} engaged
              </span>
              {c.single_threaded && (
                <span className="rounded-full bg-destructive/10 px-2 py-0.5 font-medium text-destructive">
                  single-threaded
                </span>
              )}
              {(['primary', 'decision_maker', 'influencer'] as const).map((p) => (
                <span
                  key={p}
                  className={`rounded-full px-2 py-0.5 font-medium ${
                    c.personas_present[p]
                      ? 'bg-success/10 text-success'
                      : 'bg-warning/10 text-warning'
                  }`}
                  title={c.personas_present[p] ? 'Present on this deal' : 'Missing on this deal'}
                >
                  {c.personas_present[p] ? '✓ ' : '⚠ '}{humanizeCode(p)}
                </span>
              ))}
            </div>

            {c.members.length === 0 ? (
              <p className="text-xs italic text-muted-foreground">
                No contacts mapped to this account yet.
              </p>
            ) : (
              <div className="space-y-3">
                {c.members.map((m) => (
                  <Link
                    key={m.contact_id}
                    to={`/contacts?contact_id=${m.contact_id}`}
                    title={`Open ${m.name || 'contact'}`}
                    className="flex items-center gap-3 rounded-lg border border-transparent p-1.5 -m-1.5 transition-colors hover:border-border hover:bg-accent/40"
                  >
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-bold">
                      {m.name.split(' ').map((n) => n[0]).join('').slice(0, 2) || '—'}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium">{m.name || 'Unnamed contact'}</p>
                      <p className="truncate text-xs text-muted-foreground">
                        {m.title || '—'}
                        {m.last_touch_days != null && ` · last touch ${m.last_touch_days}d ago`}
                      </p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      {(() => {
                        const badge = committeeEngagementBadge(m.engagement, m.last_touch_days);
                        return (
                          <span
                            className={`rounded-full px-2 py-0.5 text-xs font-medium ${badge.tone}`}
                            title={badge.hint}
                          >
                            {badge.text}
                          </span>
                        );
                      })()}
                      <div className="flex gap-1">
                        {m.is_primary && (
                          <span className="rounded bg-primary/10 px-1 text-xs font-medium text-primary" title="Primary contact">P</span>
                        )}
                        {m.is_decision_maker && (
                          <span className="rounded bg-info/10 px-1 text-xs font-medium text-info" title="Decision maker">DM</span>
                        )}
                        {m.is_influencer && (
                          <span className="rounded bg-warning/10 px-1 text-xs font-medium text-warning" title="Influencer">I</span>
                        )}
                      </div>
                    </div>
                  </Link>
                ))}
              </div>
            )}

            {c.silent_stakeholders.length > 0 && (
              <div className="rounded-lg border border-warning/30 bg-card dark:bg-warning/5 p-2.5">
                <p className="text-xs font-medium text-warning">
                  {c.silent_stakeholders.length} silent stakeholder{c.silent_stakeholders.length === 1 ? '' : 's'}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {c.silent_stakeholders.map((s) => s.name).filter(Boolean).join(', ')}
                </p>
              </div>
            )}

            {c.not_tracked.length > 0 && (
              <p className="border-t border-border/60 pt-2 text-xs italic text-muted-foreground">
                Not tracked yet: {c.not_tracked.map(humanizeCode).join(', ')}. {c.note}
              </p>
            )}
          </div>
        );
      }}
    </RemoteBoundary>
  </motion.div>
);

const WorkspaceRelationshipIntelligenceCard = ({ state }: { state: WorkspaceState }) => (
  <motion.div
    initial={{ opacity: 0, y: 10 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ delay: 0.15 }}
    className="rounded-xl border border-border bg-card p-5 shadow-card"
    data-testid="workspace-relationship-intelligence"
  >
    <div className="mb-3 flex items-center gap-2">
      <Shield className="h-5 w-5 text-primary" />
      <h3 className="text-sm font-semibold">Relationship intelligence</h3>
    </div>
    <RemoteBoundary
      state={state}
      emptyTitle="No signals"
      emptyMessage="No workspace intelligence for this deal yet."
      loadingRows={2}
      compact
    >
      {(ws) => {
        const signals: WorkspaceRelationshipSignal[] = ws.relationship_intelligence;
        if (signals.length === 0) {
          return (
            <div className="flex items-center gap-2 rounded-lg border border-success/30 bg-card dark:bg-success/5 p-3">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
              <p className="text-xs text-foreground/90">
                No relationship risks from current evidence — the committee is healthy.
              </p>
            </div>
          );
        }
        return (
          <div className="space-y-2">
            {signals.map((s, i) => (
              <div key={`${s.code}-${i}`} className="rounded-lg border border-warning/30 bg-card dark:bg-warning/5 p-3">
                <p className="text-xs font-semibold">{humanizeCode(s.code)}</p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{s.evidence}</p>
                <p className="mt-1.5 text-xs font-medium text-foreground/90">
                  Do: <span className="font-normal">{s.action}</span>
                </p>
              </div>
            ))}
          </div>
        );
      }}
    </RemoteBoundary>
  </motion.div>
);


const TIMELINE_KIND_META: Record<string, { icon: typeof Activity; tone: string }> = {
  meeting:        { icon: Users,        tone: 'text-primary' },
  email:          { icon: MessageSquarePlus, tone: 'text-info' },
  call:           { icon: MessageSquarePlus, tone: 'text-info' },
  proposal:       { icon: FileText,     tone: 'text-warning' },
  ai_action:      { icon: Sparkles,     tone: 'text-primary' },
  risk_assessment:{ icon: Shield,       tone: 'text-destructive' },
  milestone:      { icon: Trophy,       tone: 'text-success' },
};

const timelineRefLink = (ev: WorkspaceTimelineEvent): string | null => {
  if (ev.ref.type === 'action_intent') return '/approvals';
  if (ev.ref.type === 'deal_assessment') return '#';
  return null;
};

const TIMELINE_PREVIEW_COUNT = 3;

export const WorkspaceTimeline = ({ state }: { state: WorkspaceState }) => {
  const [expanded, setExpanded] = useState(false);
  return (
  <RemoteBoundary
    state={state}
    emptyTitle="No timeline yet"
    emptyMessage="Log an activity, send a proposal, or let an agent act — events land here."
    loadingRows={4}
    compact
  >
    {(ws) => {
      const events = ws.timeline;
      if (events.length === 0) {
        return (
          <p className="text-sm italic text-muted-foreground">
            No events yet — log an activity to start the deal's living history.
          </p>
        );
      }
      const shown = expanded ? events : events.slice(0, TIMELINE_PREVIEW_COUNT);
      const hidden = events.length - shown.length;
      return (
        <div className="space-y-3">
          {shown.map((ev, i) => {
            const meta = TIMELINE_KIND_META[ev.kind] ?? { icon: Activity, tone: 'text-muted-foreground' };
            const Icon = meta.icon;
            const href = timelineRefLink(ev);
            const body = (
              <>
                <div className={`mt-0.5 shrink-0 rounded-lg bg-muted p-1.5 ${meta.tone}`}>
                  <Icon className="h-3.5 w-3.5" />
                </div>
                <div className="min-w-0 flex-1">
                  <p className="text-sm leading-snug text-foreground/90">{ev.title}</p>
                  <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                    <span>{ev.ts ? formatDateTime(ev.ts) : '—'}</span>
                    <span className="text-border">·</span>
                    <span className="rounded-full bg-muted px-1.5 font-medium">{humanizeCode(ev.kind)}</span>
                    <span className="text-border">·</span>
                    <span>{humanizeCode(ev.source)}</span>
                    {href && href !== '#' && <ExternalLink className="h-3 w-3" />}
                  </p>
                </div>
              </>
            );
            const rowClass = 'flex items-start gap-3 rounded-lg border border-border/60 p-2.5';
            return href && href !== '#' ? (
              <Link key={`${ev.ref.type}-${ev.ref.id}-${i}`} to={href} className={`${rowClass} transition-colors hover:bg-accent`}>
                {body}
              </Link>
            ) : (
              <div key={`${ev.ref.type}-${ev.ref.id}-${i}`} className={rowClass}>
                {body}
              </div>
            );
          })}
          {(hidden > 0 || expanded) && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              aria-expanded={expanded}
              className="text-xs font-medium text-primary hover:underline"
            >
              {expanded
                ? `Show fewer — ${events.length} events in total`
                : `Show ${hidden} more ${hidden === 1 ? 'event' : 'events'}`}
            </button>
          )}
        </div>
      );
    }}
  </RemoteBoundary>
  );
};

export default DealDetail;
