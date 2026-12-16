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

// MVP-2 (CTO-REVIEW-V1 duplication / "delete duplicate logic"): the
// client-side deal-health heuristic was DELETED. Deal health is now the
// backend-computed, EXPLAINED score from GET /opportunities/{id}/workspace —
// score + band + the factor list (each factor carries its evidence). No number
// is displayed without its factors (005 §: never a bare score). Colour is keyed
// off the backend's band, never off a re-derived client threshold.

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

/**
 * The readiness rung that gates leaving each stage — where one exists.
 *
 * The stage machine (qualifying -> developing -> proposing -> closing -> won)
 * and the readiness ladder (proposal / negotiation / contract_request /
 * closed_won) are DIFFERENT ladders. The first attempt at the stage panel
 * scanned every rung and took the first unmet one, which put "Mark the deal
 * won — Contract not yet executed" in front of a deal sitting in Qualifying
 * (found 2026-08-31). A rung only speaks to the transition it actually gates.
 *
 * `qualifying` maps to nothing on purpose: no readiness rung describes
 * qualifying a deal, and inventing one would be the fabrication this file
 * spends its comments avoiding. Those stages advance with no warning and no
 * alternate call-to-action — which is correct, because we have nothing true to
 * say about them.
 */
const STAGE_EXIT_RUNG: Record<string, keyof WorkspaceReadiness | undefined> = {
  qualifying: undefined,        // nothing in the readiness ladder covers this
  developing: 'proposal',       // to Proposing: is there a proposal to put up?
  proposing: 'negotiation',     // to Closing: has the proposal actually gone out?
  closing: 'contract_request',  // to Won: has the customer accepted?
};
const stageLabels: Record<string, string> = {
  qualifying: 'Qualifying', developing: 'Developing', proposing: 'Proposing', closing: 'Closing',
  closed_won: 'Closed Won', closed_lost: 'Closed Lost',
};

// Per-stage education for the Next Steps card — what the stage means, what
// happens once the primary action is done, and what "done" looks like. Kept
// as data (not hardcoded per-stage JSX) so every open/terminal stage renders
// through the one card below; add a stage, add a row here.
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
  // Keep local state in sync when the deal query refetches (C-7: replaces
  // the old window.location.reload() "state management").
  useEffect(() => { setOpp(remoteOpp); }, [remoteOpp]);

  // Browser tab title — the deal's own name, not the generic "Deal
  // Workspace" the shared AppLayout nav-map falls back to (it has no way to
  // know the record's name at that level; this runs later and overrides it,
  // per AppLayout's own documented convention).
  useDocumentTitle(opp.name ? `Deal · ${opp.name}` : 'Deal Workspace');

  // MVP-2 — the living opportunity workspace: ONE composed backend read
  // (health + readiness + buying committee + relationship intelligence + next
  // best action + memory + timeline). Uses the shared 4-state machine; each
  // consuming section renders its own RemoteBoundary so a slow/failed workspace
  // never blocks the rest of the deal page.
  // Invalidate the Opportunities list cache after a mutation here so the grid
  // (useRemoteData → react-query, 30s staleTime) reflects heat/stage changes
  // instead of serving stale rows when the user navigates back.
  const qc = useQueryClient();
  const refreshLists = () => {
    qc.invalidateQueries({ queryKey: ['opportunities'] });
    // Stage / won / lost / value changes move the weighted forecast + BoB, so
    // refresh the revenue reads (Revenue Attainment, Forecasting, dashboards).
    qc.invalidateQueries({ queryKey: ['reports'] });
  };

  const workspaceState = useRemoteData<OpportunityWorkspaceRecord>(
    ['opportunity', opp.id, 'workspace'],
    () => WorkspaceApi.get(opp.id),
    { enabled: !!opp.id },
  );

  // Log-Activity modal. On a successful log we refetch the workspace so the
  // Living Timeline picks up the new entry immediately.
  const [dealTab, setDealTab] = useState<'overview' | 'activity'>('overview');
  const [showLogActivity, setShowLogActivity] = useState(false);

  // The Deal Coach drawer's own trigger button is hidden on this page — the
  // Health score card (its "small report on the score") is the door into it
  // instead, so this ref opens the SAME drawer from that card's CTA.
  const coachDrawerRef = useRef<AiInsightsDrawerHandle>(null);

  // Calendar deep-links (`/deals/<id>#activity-history`) want to land
  // directly on the timeline. The browser's built-in hash scroll fires too
  // early — before the timeline block has rendered — so we re-run the scroll
  // once on mount after two animation frames (lets framer-motion's `delay`
  // commit so the section is in the DOM and at its final position).
  useEffect(() => {
    if (window.location.hash !== '#activity-history') return;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const el = document.getElementById('activity-history');
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      // Strip the hash so refresh doesn't keep re-scrolling.
      history.replaceState(null, '', window.location.pathname + window.location.search);
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // FR-T-09 — Down-Size dialog (visible only when opp is closed_won, which
  // the adapter derives from close_outcome ∈ {won, won_provisional}).
  const [showDownSizeModal, setShowDownSizeModal] = useState(false);
  const [downSizeNewTcv, setDownSizeNewTcv] = useState('');
  const downSizeGuard = useFieldGuard<'tcv'>();
  const [downSizeEndDate, setDownSizeEndDate] = useState('');
  const [downSizeReason, setDownSizeReason] = useState('');
  const [downSizeEmailRef, setDownSizeEmailRef] = useState('');
  const isClosedWon = opp.stage === 'closed_won';
  const isClosedLost = opp.stage === 'closed_lost';
  // A provisional win is closed_won but NOT yet booked (rep-marked; a manager or
  // a CLM-executed contract finalizes it). Surface it apart from a booked win so
  // "won" never overstates the number.
  const isProvisionalWon = isClosedWon && !!opp.wonProvisional;

  // ─── Owner reassignment (UAT 2026-08-25) ─────────────────────────────────
  // `isClosed` covers provisional wins too: the adapter derives stage from
  // close_outcome, and OpportunityService.reassign refuses ANY close_outcome —
  // the two must agree or the button would open a dialog the server rejects.
  const isClosed = isClosedWon || isClosedLost;
  // Mirrors OpportunityService.reassign's require_role. Reassignment has no
  // owner exception: the owner cannot hand their own deal on.
  const canReassign = isManagerPlus(user?.role);

  // RENAME. Mirrors `OpportunityService.update_details`: a pipeline-write
  // role, owner-or-manager+, and nothing at all once the deal is closed.
  //
  // Gated explicitly rather than reusing the "Edit" button's condition — that
  // one checks closed-state ONLY, not role, so inheriting it would offer the
  // pencil wider than the server allows.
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
      // Rethrow so InlineEditCell keeps the editor open and red with what was
      // typed still in it, rather than reverting behind a toast.
      throw err;
    }
  };
  const [showReassign, setShowReassign] = useState(false);

  // FR-OC-09 — re-open a closed-lost opportunity. Service enforces role
  // (sales_manager+) and 90-day window; this UI captures the rationale via
  // an in-app PromptDialog (replaces the prior window.prompt).
  const [showReopenModal, setShowReopenModal] = useState(false);
  const [reopening, setReopening] = useState(false);
  const submitReopen = async (reason: string) => {
    setReopening(true);
    try {
      const saved = await OpportunitiesApi.reopen(opp.id, reason);
      // Fresh record from the reopen response + a query refetch to sync the
      // cache — no full page reload (CTO-REVIEW-V1 C-7 / M-13).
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

  // Governed Won-correction — mirror of the re-open flow. Hard revert is
  // manager+; a rep may revert their OWN provisional mark. Contract-backed
  // and actuals-recorded wins are refused by the server with an honest
  // message (surfaced via toast).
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
    // Optimistic — flip value locally; rollback on error.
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

  // MVP-2: the buying committee (formerly the "Key Stakeholders" account-
  // contacts list here) now comes from the composed workspace read — with
  // per-deal engagement + persona flags — so this separate contacts fetch is
  // gone. The workspace is the single source for committee/relationship data.

  // Slice H — pull the at-risk list from the leadership dashboard so we
  // can stamp a real "agent" badge on this opp's insight strip when the
  // AT-RISK agent has flagged it. Failure is silent (the strip just
  // skips the agent-attribution; the live-field signals still fire).
  // Only fetched for leadership-viewing roles so IC's don't get the 403 toast.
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

  // C-7 — closing and editing live HERE, on the canonical Deal Workspace.
  // Shared components (also used by the Opportunities peek panel) so there
  // is exactly one close flow and one edit flow (005 §5).
  const [closeDialogOutcome, setCloseDialogOutcome] = useState<CloseOutcome | null>(null);
  // Advancing OUT of a stage whose requirements are not met. Holds the reason
  // it is unmet, so the dialog can say which one — null means "nothing to
  // confirm", and the advance happens straight away.
  // Lets the stage panel's call-to-action open the proposal flows directly.
  const proposalsRef = useRef<DealProposalsHandle>(null);
  const [confirmAdvance, setConfirmAdvance] = useState<
    { stage: string; nextStage: string; blocker: string } | null
  >(null);
  // Finalize a provisional win (book the revenue) — manager-only, opens the
  // shared close dialog in finalize mode. RD §C.2.
  const [finalizeOpen, setFinalizeOpen] = useState(false);
  const canFinalize = !!user && ['sales_manager', 'exec', 'org_admin', 'super_admin'].includes(user.role);
  // CRUD lifecycle — soft-delete (recoverable), admin-only (matches the service
  // gate). Deactivate/reactivate is Accounts-only; a deal is won/lost, not
  // "inactive". Uses the shared ConfirmActionDialog.
  const navigate = useNavigate();
  // The filtered/searched list this deal was opened from, when it was opened
  // from one; otherwise the plain list. Used by the breadcrumb, the Back pill
  // AND the post-delete redirect, so all three agree.
  const backToList = useReturnTo('/opportunities');
  const canDeleteOpp = !!user && ['org_admin', 'super_admin'].includes(user.role);
  const [showDeleteOpp, setShowDeleteOpp] = useState(false);
  const deleteOpp = async () => {
    try {
      await OpportunitiesApi.delete(opp.id);
      toast.success('Opportunity deleted (recoverable)');
      // Back to the view they came from, not a bare list — same reason as the
      // breadcrumb. (The deleted row is gone from it either way: the list
      // refetches on mount and soft-deleted records are dropped from reads.)
      navigate(backToList);
    } catch (err) {
      toast.error(formatApiError(err, 'Delete failed'));
    }
  };
  const [showEditDrawer, setShowEditDrawer] = useState(false);

  const handleAdvanceStage = async () => {
    const idx = stageSteps.indexOf(opp.stage);
    if (idx === -1 || idx >= stageSteps.length - 1) {
      // Past the last open stage the only "advance" is closing the deal —
      // open the governed close dialog (C-7: no more dead-end toast).
      setCloseDialogOutcome('won');
      return;
    }
    const nextBackendStage = stageSteps[idx + 1];
    const prevOpp = opp;
    // Optimistic flip.
    setOpp(o => ({ ...o, stage: nextBackendStage as Opportunity['stage'], daysInStage: 0 }));
    try {
      const saved = await OpportunitiesApi.changeStage(opp.id, nextBackendStage);
      const fresh = toOpportunity(saved as Record<string, unknown>);
      setOpp(fresh);
      // Sync the Living Timeline so the stage-change entry appears at once.
      refetch();
      workspaceState.retry();
      refreshLists();
      toast.success(`Advanced to ${nextBackendStage}`);
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to change stage'));
    }
  };

  // Backward stage move needs a reason (governed, audited) — captured via a
  // PromptDialog. `stageBackTarget` holds the stage the user is moving back to.
  const [stageBackTarget, setStageBackTarget] = useState<string | null>(null);
  const [stageBackBusy, setStageBackBusy] = useState(false);

  // Shared commit path for a stage change (forward = no reason; backward passes
  // the captured reason). Optimistic flip; revert + toast on rejection.
  const commitStageChange = async (stage: string, reason?: string): Promise<boolean> => {
    const prevOpp = opp;
    setOpp(o => ({ ...o, stage: stage as Opportunity['stage'], daysInStage: 0 }));
    try {
      const saved = await OpportunitiesApi.changeStage(opp.id, stage, reason);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      // Refetch the workspace so the stage-change audit entry (with reason)
      // appears in the Living Timeline / Activity right away; refresh the list.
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

  // Click any stage in the Deal Flow stepper to move directly to it (mirrors
  // the Leads lifecycle stepper). Moving to an EARLIER stage is governed — the
  // backend requires a reason — so we prompt for it first; forward moves commit
  // straight away. The backend stage machine still governs validity.
  const handleSetStage = async (stage: string) => {
    if (opp.stage === stage) return;
    const fromIdx = stageSteps.indexOf(opp.stage);
    const toIdx = stageSteps.indexOf(stage);
    if (fromIdx !== -1 && toIdx !== -1 && toIdx < fromIdx) {
      setStageBackTarget(stage); // open the reason prompt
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

  // Deal heat — mirrors the lead flow: optimistic flip, persist via the
  // existing POST /opportunities/{id}/heat, revert on failure.
  const handleSetHeat = async (heat: string) => {
    if ((opp.heat ?? '').toLowerCase() === heat) return;
    const prevOpp = opp;
    setOpp(o => ({ ...o, heat }));
    try {
      const saved = await OpportunitiesApi.changeHeat(opp.id, heat);
      setOpp(toOpportunity(saved as Record<string, unknown>));
      // Refresh the deal query cache too, so navigating away and back to this
      // page shows the new heat instead of the 30s-stale cached record.
      refetch();
      refreshLists();
      toast.success(`Deal heat set to ${heat}`);
    } catch (err) {
      setOpp(prevOpp);
      toast.error(formatApiError(err, 'Failed to update deal heat'));
    }
  };

  // Inline quick-edit for the Probability / Expected Close metric tiles —
  // mirrors the Lead header's Score/Value inline edit so a rep can fill in
  // the two fields the forecast needs right on the tile that flags them
  // missing, instead of detouring through the full Edit drawer.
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
      {/* Breadcrumb + Back pill (Leads style guide §2). */}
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

      {/* Compact Deal Header — same template as the Lead's Compact Lead Header
          (white card, initial avatar, name + account/region subtitle, a pills
          row for stage/owner/tags, an Account+Primary-contact mini-row, and a
          right-side action row) so the two record pages read consistently
          instead of one being a gradient hero and the other a plain card. */}
      <div className="rounded-xl border border-border bg-card p-4 shadow-card">
        {/* items-START, not items-center: the identity block is four lines
            tall (name · account/region · pills · Account/Created), so centring
            the action row parked it halfway down the card, level with the
            pills rather than with anything it relates to. Top alignment puts
            Bookmark→Advance Stage on the same line as the deal name, which is
            the standard record-header arrangement. The Lead header is changed
            to match in the same pass — it had the identical problem. */}
        {/* flex-wrap only below `sm`. Above it the two columns must stay on ONE
            row: with wrapping on, browser zoom past ~90% widened the identity
            block enough to push the whole action row onto its own line, so the
            buttons moved every time someone zoomed. `sm:flex-nowrap` pins the
            arrangement; the identity column carries `min-w-0` so it truncates
            instead, and `shrink-0` keeps the actions at their natural width.
            Wrapping is preserved on genuinely narrow (phone) viewports, where
            side-by-side would squash both columns. */}
        <div className="flex flex-wrap items-start justify-between gap-4 sm:flex-nowrap">
          {/* Identity */}
          <div className="flex min-w-0 items-center gap-3.5">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-primary text-base font-bold text-primary-foreground">
              {opp.name.trim().charAt(0).toUpperCase() || '?'}
            </div>
            <div className="min-w-0">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                {/* The WHOLE name. It was capped at `max-w-[26ch] truncate`,
                    on the page whose entire job is to show this one record —
                    so "Proseware Analytics - Managed Services Renewal" read as
                    "Proseware Analytics - Man…" with a row of empty space
                    beside it. `break-words` lets a very long name wrap to a
                    second line rather than being cut. */}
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
              {/* The ONE account line. There used to be two: an unlabelled
                  subtitle ("Oil-Dri Corporation of America · United States")
                  directly under the name, and this labelled row three lines
                  lower repeating the same account name. The subtitle is gone
                  and its region moved here, so the account is stated once,
                  labelled, beside the other facts about the record. */}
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
                {/* When the deal was raised — the same row as Account and
                    Primary contact, and the same treatment the Lead header
                    uses, so the two record pages read alike. Date on screen,
                    full timestamp on hover; rendered only when the value is
                    real, since every deal HAS a created_at and a "—" here
                    would misrepresent a missing field as an undated deal. */}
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
          {/* Actions — tinted-card buttons (matches Deal Heat / Next Steps on
              this same page), not the gradient hero's glass-on-blue style. */}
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
                {/* NO "Advance Stage" here (org, 2026-08-24). It called the
                    same `handleAdvanceStage` as the Current-stage panel below,
                    so the page offered one operation twice — and the terse
                    header version was the worse of the two: it never named the
                    stage it would move to, and showed none of the entry
                    criteria the panel lists. One canonical affordance
                    (CLAUDE.md rule 12); the panel is it. Its visibility
                    condition is identical to this branch's
                    (`terminal === isClosedWon || isClosedLost`), so no deal
                    state lost the ability to advance. */}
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

      {/* CRUD lifecycle confirm — the shared dialog (no per-page copy). */}
      <ConfirmActionDialog
        open={showDeleteOpp}
        onClose={() => setShowDeleteOpp(false)}
        onConfirm={deleteOpp}
        tone="danger"
        title="Delete opportunity?"
        confirmLabel="Delete"
        message={<><span className="font-medium text-foreground">{opp.name}</span> will be removed from the pipeline and reports. This is a soft delete — recoverable by an admin; nothing is permanently erased.</>}
      />

      {/* ── KEY METRICS + DEAL TEAM STRIP ───────────────────────────
          Sits directly below the header and ABOVE the Deal Flow / Next-Steps
          row, so the reader gets the deal's core numbers (value / probability
          / expected close / days-in-stage) plus its owner AT A GLANCE first.
          Grid uses `sm:grid-cols-5` so the four metric tiles + the compact
          owner tile fit one row on desktop; wraps to 2×3 on smaller screens. */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {(() => {
          const editable = !isClosedWon && !isClosedLost;
          // A live deal sitting at 0% almost always means nobody has set it
          // yet, not a deliberate zero-chance assessment (a rep who truly
          // believed 0% would mark the deal Lost instead of leaving it open)
          // — flag it so the field doesn't get missed. Won/Lost legitimately
          // land on 100%/0%, so the closed states are exempt.
          const probabilityNeedsInput = editable && opp.probability === 0;
          const expectedCloseNeedsInput = editable && !opp.expectedClose;
          const tileClass = 'rounded-xl border-2 border-foreground/15 dark:border-border p-3 shadow-md';
          return (
            <>
              {/* RD §H — a WON deal leads with what it actually BOOKED, not
                  what it was pursued at. Until migration 0071 there was only
                  one number and every revenue surface reused the estimate as
                  the outcome; showing the estimate here on a closed deal would
                  keep that confusion alive on the page a seller looks at most.

                  `wonAmount === undefined` means NOT CAPTURED (every deal won
                  before 0071, and any close where the seller did not state a
                  figure). The tile then shows the estimate and SAYS it is an
                  estimate — an honest absence, never a blank or a zero. */}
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
                        // The estimate is kept, not overwritten — say so, so
                        // the two numbers are never mistaken for a discrepancy.
                        ? `Pursued at ${formatCurrency(opp.value, opp.currency)}`
                        : 'Estimate — no closed amount captured'
                      : undefined
                  }
                  valueClassName="text-xl whitespace-nowrap" className={tileClass} />
              </motion.div>

              {/* Probability — inline-editable in place, same pattern as the
                  Lead header's Score/Value quick-edit: click the value (or
                  the "Needs input" prompt) to swap in an input, Enter/check
                  to save, Escape/X to cancel. */}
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

              {/* Expected Close — same inline pattern, native date input (the
                  tile is too narrow for the drawer's full CalendarPicker). */}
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
        {/* Deal Team — compact owner tile. Full team list still lives
            in the right column further down. */}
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
            {/* Reassign lives HERE, on the block labelled Owner, because that is
                where someone looking to change the owner looks — the reported
                UAT gap was that the deal page showed an owner three times and
                offered no way to change any of them.
                Deliberately NOT a field in the Edit drawer: reassignment is its
                own governed endpoint with its own audit row, which the API
                comment and Leads ("Owner has its own Reassign") both already
                say. Manager+ only, mirroring the server's require_role, so a rep
                never gets a button that is guaranteed to 403. */}
            {canReassign && (
              isClosed ? (
                <Tooltip>
                  <TooltipTrigger asChild>
                    {/* A legitimate `disabled`: state this form cannot change,
                        not a value the user could fill in. Rendered rather than
                        hidden so a missing control never reads as a bug — which
                        is how this whole item was reported. */}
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

      {/* Deal Flow stepper (left) + Next Steps / Deal Heat (right) — one row so
          the seller can advance / log / set heat right beside the pipeline
          (mirrors the Leads Lifecycle + Next-Steps layout). */}
      <div className="grid gap-4 lg:grid-cols-2 lg:items-stretch">
      {/* Deal Flow — a stage stepper (matches the Lead lifecycle stepper for
          consistency). Open deals show progress through the four pipeline
          stages; closed deals append a terminal Won (green ★) or Lost (red ✕)
          so the flow always agrees with the status badge — no more "Stage 0 of
          4" on a Closed-Won deal. */}
      {(() => {
        const isWon = opp.stage === 'closed_won';
        const isLost = opp.stage === 'closed_lost';
        const openIdx = stageSteps.indexOf(opp.stage); // -1 when closed
        const steps: Array<{ key: string; label: string; kind: 'stage' | 'won' | 'lost' }> = [
          ...stageSteps.map((s) => ({ key: s, label: stageLabels[s], kind: 'stage' as const })),
          ...(isWon ? [{ key: 'closed_won', label: 'Won', kind: 'won' as const }] : []),
          ...(isLost ? [{ key: 'closed_lost', label: 'Lost', kind: 'lost' as const }] : []),
        ];
        // Current index: open → the live stage; closed → the terminal step.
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
                // Lost is honest: we don't know how far it got, so the pipeline
                // stages stay neutral and only the Lost cap is red.
                const done = !isLost && i < curIdx;
                const active = i === curIdx;
                // Forward, one stage at a time — matches the Lead Lifecycle
                // stepper (no skip-ahead: Qualifying straight to Closing would
                // skip the work Developing/Proposing exist to force). A past
                // stage stays clickable to correct a mis-advance, gated by the
                // existing audit-reason prompt in handleSetStage. Terminal
                // Won/Lost caps and the active stage itself are never clickable.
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
            {/* Deal Heat — set your read on the deal, right beside the pipeline. */}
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

      {/* Next Steps — mirrors the Leads Next-Steps card but doubles as an
          in-context guide: current stage, the primary CTA, what the stage
          means, what happens once the action is done, and the success
          criteria to clear before moving on. Content is keyed off opp.stage
          (STAGE_GUIDANCE above) so it updates automatically for every stage —
          no separate card per stage. */}
      <div className="flex h-full flex-col justify-center rounded-xl border border-border border-l-2 border-l-primary/40 bg-card p-5 shadow-card">
        {(() => {
          const openIdx = stageSteps.indexOf(opp.stage);
          const nextStage = openIdx >= 0 && openIdx < stageSteps.length - 1 ? stageSteps[openIdx + 1] : null;
          const nextLabel = nextStage ? stageLabels[nextStage] : null;
          const terminal = isClosedWon || isClosedLost;
          const guidance = STAGE_GUIDANCE[opp.stage];
          // Manual evidence for the closed_won readiness rung (a signed
          // "contract"-category document uploaded to this deal, with no CLM
          // sync) — a nudge toward Mark Won, never an auto-close (that stays
          // a deliberate human action through the governed evidence gate).
          const wsData = workspaceState.status === 'ok' || workspaceState.status === 'partial' ? workspaceState.data : null;
          const closedWonRung = wsData?.readiness?.closed_won;
          const contractOnFile = !terminal && !!closedWonRung?.ready
            && closedWonRung.reasons?.[0]?.toLowerCase().includes('document');

          // WHAT TO DO NOW: the first readiness rung this deal has not met.
          // Read straight off the backend's readiness — the panel decides
          // nothing, it just puts a verb on the rung and says why, so a rep in
          // Proposing is told "Send the proposal" rather than only what
          // advancing would mean (2026-08-31).
          const blockingAction = (() => {
            if (terminal || !wsData?.readiness) return null;
            // ONLY the rung that gates THIS stage's exit. Scanning the whole
            // ladder told a deal in Qualifying to mark itself won.
            const key = STAGE_EXIT_RUNG[opp.stage];
            if (key) {
              const rung = wsData.readiness[key];
              if (rung && !rung.ready) {
                const a = RUNG_ACTIONS[key];
                return {
                  label: a.label,
                  hint: a.hint,
                  // The backend's own blocker sentence — never reworded here.
                  why: rung.blockers?.[0] ?? 'This step is not done yet.',
                  run: () => {
                    // OPEN the thing, do not merely scroll near it. Scrolling
                    // did nothing at all before a first proposal existed (the
                    // scroll target is the list, which does not render until
                    // one does) and left the user to find the button even when
                    // it worked. Each flow is still owned by the component
                    // that implements it — this only asks (rule 12).
                    if (key === 'closed_won') { setCloseDialogOutcome('won'); return; }
                    if (key === 'contract_request') { setShowLogActivity(true); return; }
                    // Bring the card into view as well, so the dialog closes
                    // onto the section it belongs to rather than back to the
                    // top of the page.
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
                    {/* PRIMARY = the thing to do now. It used to be "Advance to
                        <next>" unconditionally, which is the one action a deal
                        that is not ready cannot take — the panel told a rep
                        what advancing would MEAN while the actual work (send
                        the proposal) had no button at all (2026-08-31). */}
                    {/* The blocking action, when there is one. It leads because
                        it is the thing that can actually be done now — the panel
                        used to lead with Advance unconditionally, which is the
                        one action a deal that is not ready cannot take
                        (2026-08-31). */}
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
                    {/* ONE advance control (the `advanceStage` tombstone from
                        2026-08-24 — two of them was the defect). It is not
                        duplicated for the two cases: the SAME button changes
                        emphasis, primary when the stage is ready and secondary
                        when something else comes first.

                        Never disabled: stage rules refuse an invalid move
                        server-side, the readiness strip is guidance rather than
                        a lock, and a rep who knows the proposal went out by
                        other means must not be stopped by a greyed button. */}
                    <button
                      onClick={() => {
                        // Requirements unmet -> confirm first. Met -> straight
                        // through: friction on a deal that IS ready is friction
                        // for its own sake.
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
                    /* These are what the stage REQUIRES, not what is done.
                       They were rendered with a tick each — a hardcoded list
                       per stage, so a deal with no proposal sent still showed
                       "Proposal delivered to the customer" ticked (found
                       2026-08-31). Real per-criterion state lives in the
                       readiness rungs, and those already render as their own
                       card; claiming it twice, once falsely, is worse than
                       stating plainly that these are the requirements. */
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
      </div>{/* end Deal Flow | Next-Steps row */}

      {/* Advancing past unmet requirements. The shared ConfirmActionDialog
          (rule 12), not a bespoke modal — same component every destructive or
          consequential verb in the product routes through.

          It CONFIRMS, it does not refuse: the readiness strip is guidance
          rather than a lock, the stage rules still refuse a genuinely invalid
          move server-side, and a rep who knows the proposal went out by other
          means needs a way through. What it removes is doing it by accident. */}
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

      {/* Provisional-win banner — a rep-marked win is NOT booked revenue until a
          sales manager finalizes it (executed contract or approved exception),
          or a CLM-executed contract does it automatically. Makes the governance
          visible instead of implicit. */}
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

      {/* Tabbed grand view (matches Account/Lead) — header + KPIs stay above;
          the rest is grouped so the page opens calm instead of a long scroll:
          Overview = next-best-action · readiness · health/goals/partners;
          Intelligence = the Deal Coach; Activity = the working column + people. */}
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

      {/* Deal Coach (MISSION-004) opens on demand in the shared AI drawer
          (platform-wide pattern), triggered from the Health score card's
          "AI coach" CTA below rather than a button of its own — hideTrigger
          + the ref keep this the ONE drawer instance (no parallel copy). */}
      <AiInsightsDrawer
        ref={coachDrawerRef}
        hideTrigger
        title="Deal Coach"
        description="The agent's assessment of this deal — deterministic signals & risks, narrated by the LLM."
      >
        <DealCoachCard opportunityId={opp.id} onReassessed={() => workspaceState.retry()} />
      </AiInsightsDrawer>

      {dealTab === 'overview' && (<>
      {/* Next best action | Health score — side by side, same equal-height
          pairing pattern as Deal Flow | Next Steps above. Swapped with the
          readiness strip at the org's request (2026-08-31): the score is the
          one-glance verdict and belongs beside the recommendation it explains,
          while "what this deal still needs" is a four-item checklist that reads
          better across the full width. */}
      <div className="grid gap-4 lg:grid-cols-2 lg:items-stretch">
        {/* ── NEXT BEST ACTION (MVP-2) ──────────────────────────────
            The single composed recommendation from the living workspace —
            action + why + source pill (deal_coach / readiness / cadence).
            One brain: it relays the Coach's top-priority risk action or the
            earliest blocked rung, never a parallel recommendation engine. */}
        <WorkspaceNextBestActionCallout state={workspaceState} />

        {/* ── HEALTH SCORE (MVP-2) ──────────────────────────────────
            The deterministic, evidence-carrying score (Opportunity
            Intelligence, not an LLM call), so it costs nothing to show up
            front. Its footer CTA opens the Deal Coach drawer for the deeper
            LLM-narrated read — the on-demand AI, one click further in, never
            stapled above the data (rule 10). */}
        <WorkspaceHealthCard
          state={workspaceState}
          onExpandCoach={() => coachDrawerRef.current?.open()}
        />
      </div>

      {/* ── READINESS LADDER (MVP-2) ──────────────────────────────────
          Full-width: the four rungs (proposal → negotiation → contract request
          → closed won), each ready/blocked with the first reason/blocker.
          Deterministic backend readiness; closed-won is CLM-owned. */}
      <WorkspaceReadinessStrip state={workspaceState} />

      {/* ── TOP HERO ROW ────────────────────────────────────────────
          Attached Goals + Deal Partners + Proposals so the reader sees the
          deal's story-at-a-glance before scrolling into details. */}
      <div className="grid gap-6 lg:grid-cols-3">
        {/* Attached Goals + Partners — reused as-is from their own
            components so the cards continue to auto-fit their host. */}
        <DealGoalsCard opportunityId={opp.id} accountId={opp.accountId ?? null} />
        <DealPartnersCard opportunityId={opp.id} />
        {/* Y-C — the proposal lifecycle finally has a UI: draft (AI
            narrative) → L1-approved send → reply → accept (CLM request). */}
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

      {/* History + Documents, side by side — the same pairing the Lead record
          uses, so the two pages read alike (one design, all entities).
          BOTH live on Overview, not behind the Activity tab: Documents was
          moved here for discoverability long ago, and the History card joined
          it on 2026-08-26 at the org's request. It is here ONLY — one card,
          one place (rule 12); a second copy on the Activity tab would drift
          and would double the audit fetches for one record.
          `lg:items-stretch` + `fill` keep the two cards the same height when
          the History card's two segments hold different amounts of content.

          The Changes segment overlaps the Timeline on three fields (amount,
          currency, close date), which the Timeline narrates as milestones.
          Deliberate: the two are different products of the same events (a
          sentence vs. exact before/after), in different segments. They are NOT
          deduped — the payloads share no ids, so dedupe would be a timestamp
          heuristic silently dropping rows on a revenue record. */}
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

        {/* Documents — first-class StaffMind documents for this opportunity. */}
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
        {/* Left Column */}
        <div className="space-y-6 lg:col-span-2">
          {/* Key Metrics moved up to the top row (right below the
              stage-flow bar) so users see Deal Value / Probability /
              Expected Close / Days in Stage + Owner as the first
              thing after the header. */}

          {/* Slice H — AI insight strip. Surfaces real backend signals
              (at-risk agent flag, stale daysInStage, close-date math,
              empty-notes nudge) plus transparently-labeled client
              heuristics (low-probability × high-TCV, lonely big deal).
              Each card carries a source pill — agent / live field /
              heuristic — so the user can tell agent-emitted signals
              apart from derivations. */}
          <AIInsightStrip opp={opp} atRiskHeat={atRiskHeat} />

          {/* AGT-04 — Pre-meeting Call Prep brief. Click the button to ask
              the LLM for a structured brief: who's involved, where the
              deal stands, open items, talk-track, risks. Output is markdown
              (rendered as preformatted text below). One agent call ≈ 5-15s. */}
          <CallPrepPanel opportunityId={opp.id} />

          {/* Next steps — deal-scoped tasks. The Scribe auto-creates these
              from meeting commitments; the rep works them here (complete /
              reschedule) and adds new next-steps on the fly. Refetches the
              workspace so the Living Timeline stays in sync. */}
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

          {/* Deal Notes — wired to PATCH /opportunities/{id}/details (C-7:
              the old textarea had no state binding and wrote nothing; fake
              controls are forbidden). Notes are a single field server-side,
              so the editor edits the full text rather than pretending to
              append. Closed deals are read-only (audit integrity — same
              rule as the Edit drawer). */}
          <DealNotesCard
            opp={opp}
            editable={!isClosedWon && !isClosedLost}
            onSaved={(fresh) => setOpp(fresh)}
          />
        </div>

        {/* Right Column — reduced to Owner/Team + Next Action.
            Health Score, Attached Goals, and Deal Partners moved to
            the top hero row (rendered above, right after the stage
            progress bar). */}
        <div className="space-y-6">
          {/* Team Members — supporting team only (Owner lives in
              the compact Deal Team tile in the top metrics strip).
              Hidden when the deal has no additional team members
              since the header already tells us who owns it. */}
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

          {/* Buying Committee (MVP-2) — the account's contacts annotated
              with per-deal engagement + persona flags, silent stakeholders,
              and the honest "champion/blocker/economic-buyer not tracked yet"
              note. Consumes the workspace read (supersedes the old account-
              contacts "Key Stakeholders" list). */}
          <WorkspaceBuyingCommitteeCard state={workspaceState} />

          {/* Relationship Intelligence (MVP-2) — the composed relationship
              signals (single-threaded, executive gap, silent stakeholder),
              each with evidence + a concrete action. */}
          <WorkspaceRelationshipIntelligenceCard state={workspaceState} />

        </div>
      </div>
      )}

      {/* FR-T-09 — Down-Size dialog. Currency is auto-derived from the
          opportunity; backend (apply_down_size) pushes a delta-adjustment
          to Delivery PMO so BoB + run-rate retrofit automatically. */}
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

      {/* Log Activity — shared modal, anchored to this deal. Bumps the
          inline timeline's refreshKey on success so the new entry shows
          immediately without a page refresh. */}
      <LogActivityModal
        open={showLogActivity}
        onClose={() => setShowLogActivity(false)}
        onLogged={() => {
          // The Living Timeline is composed from the workspace read — refetch
          // it so the just-logged activity appears immediately.
          workspaceState.retry();
        }}
        opportunityId={opp.id}
        anchorLabel={opp.name}
      />

      {/* FR-OC-09 — Re-open closed-lost rationale capture */}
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

      {/* Backward stage move — reason required (governed, audit trail). */}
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

      {/* Governed Won-correction rationale capture — mirror of re-open. */}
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

      {/* C-7 — the ONE close flow (shared with the Opportunities peek panel).
          Provisional-only from the UI; reason/notes captured for audit. */}
      <CloseDealDialog
        open={closeDialogOutcome !== null || finalizeOpen}
        outcome={finalizeOpen ? 'won' : (closeDialogOutcome ?? 'won')}
        intent={finalizeOpen ? 'finalize' : 'close'}
        opportunity={opp}
        onClose={() => { setCloseDialogOutcome(null); setFinalizeOpen(false); }}
        onClosed={(fresh) => { setOpp(fresh); refetch(); }}
      />

      {/* C-7 — the ONE edit flow (shared with the Opportunities peek panel). */}
      <EditDealDrawer
        open={showEditDrawer}
        opportunity={opp}
        onClose={() => setShowEditDrawer(false)}
        onSaved={(fresh) => { setOpp(fresh); refetch(); }}
      />

      {/* Owner reassignment — the SHARED modal (also used by Leads), never a
          second copy. Refresh follows the same pattern as every other mutation
          on this page: take the fresh record from the response, then refetch to
          sync the query cache. */}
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

// ─── Deal Notes card (C-7) ──────────────────────────────────────────────────
// Real notes editing on the canonical workspace. One field server-side
// (opportunities.notes via PATCH /details) — the editor loads the current
// text and saves the full value; omitting other keys leaves them untouched.

const DealNotesCard = ({
  opp,
  editable,
  onSaved,
}: {
  opp: Opportunity;
  editable: boolean;
  onSaved: (fresh: Opportunity) => void;
}) => {
  // null = read mode; string = edit mode with the in-progress draft.
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Leaving edit mode when the deal changes prevents stale drafts.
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

// ─── Deal Coach card (MISSION-004) ─────────────────────────────────────────
// Renders the latest Deal Coach assessment for this opportunity. The GET
// computes a fresh assessment when none exists (slow — LLM narration), so
// both the initial fetch and Reassess show the honest "Coach is thinking…"
// state. Fetch failure shows the error + a retry — never a fake healthy
// state. The card is agent-sourced: the pill carries the assessment id so
// every AI-labeled element traces to a real decision/assessment record.


// Sort: coaching.priority first (1 = most urgent), high severity before
// medium on ties so the reader always meets the worst problem first.
const sortRisks = (risks: CoachRisk[]): CoachRisk[] =>
  [...risks].sort((a, b) =>
    (a.coaching.priority - b.coaching.priority)
    || (a.severity === b.severity ? 0 : a.severity === 'high' ? -1 : 1));

// A risk `code` maps to one structural problem, so it should appear at most
// once. Defensive de-dupe (OPP-1): if the same code ever arrives twice it was
// rendered as two identical rows (key was `${code}-${idx}`). Keep the first
// occurrence — after sortRisks that's the highest-priority instance. No-op
// when the assessment already has distinct codes.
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
  const [loading, setLoading] = useState(true);        // initial GET (may compute fresh)
  const [reassessing, setReassessing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Per-risk expander for the coaching detail (impact + expected outcome).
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
      // The workspace (Health score, readiness, next best action) consumes this
      // SAME assessment via coach.latest(). Tell the parent to refetch it so the
      // Health card's "Coach risk" can't lag behind a fresh reassessment.
      onReassessed?.();
      toast.success('Deal Coach reassessed this deal from fresh evidence.');
    } catch (err) {
      // Keep the previous assessment visible (it's still real); surface the
      // failure honestly instead of pretending the refresh happened.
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
      {/* Header — title + agent source pill + assessed-at + Reassess */}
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

      {/* Initial load — the GET may be computing a fresh assessment. */}
      {loading && (
        <p className="inline-flex items-center gap-1.5 text-xs italic text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Coach is thinking… reading the deal's activities, meetings, and commitments.
        </p>
      )}

      {/* Fetch failure — error + retry. Never a fake healthy state. */}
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
          {/* The director's read — LLM narration over deterministic
              conclusions. Rendered via the safe subset Markdown component
              (no HTML injection path). */}
          {assessment.narrative && (
            <Markdown
              text={assessment.narrative}
              className="text-sm leading-relaxed text-foreground/90"
            />
          )}

          {risks.length === 0 ? (
            // Honest positive — the API returned an assessment with zero
            // risks (this branch never renders on fetch failure).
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
                    {/* Evidence lines — these carry the actual numbers. */}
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
                    {/* Collapsed coaching detail — impact + expected outcome. */}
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

          {/* Provenance footer — risk score + evidence backing so the card
              is auditable at a glance. */}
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

// ─── AGT-04 Call Prep panel ────────────────────────────────────────────────
// Self-contained card with a "Generate brief" button that calls POST
// /agents/call-prep with the opportunity_id. The agent returns a single
// `brief_markdown` field (no JSON parsing required); rendered below the
// button as preformatted text so headings + bullets carry through.

const CallPrepPanel = ({ opportunityId }: { opportunityId: string }) => {
  const [loading, setLoading] = useState(false);
  const [brief, setBrief] = useState<string | null>(null);
  const [briefAt, setBriefAt] = useState<string | null>(null);
  const [loadingCached, setLoadingCached] = useState(false);
  // Collapse-by-default. The brief can run to several screens of markdown;
  // showing only ~4 lines initially keeps the deal page navigable, and the
  // user expands when they actually want to read the brief.
  const [expanded, setExpanded] = useState(false);
  // On every deal change, fetch the most-recent AGT-04 decision for the
  // opportunity so the saved brief auto-loads — no re-run cost. If no
  // prior run exists, the empty state shows the Generate-brief CTA.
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
        // No prior run → empty state remains.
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
            {/* Collapsed: clamp to ~4 lines (≈ 5rem at text-xs/leading-relaxed)
                with a fade-to-bg gradient at the bottom so it's visually
                obvious there's more content. Expanded: full text. */}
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

// ─── MVP-2 Opportunity Workspace surfaces ───────────────────────────────────
// Each consumes the ONE composed backend read (GET /opportunities/{id}/workspace)
// via the shared 4-state RemoteBoundary. NO client-side health/risk math lives
// here — these render backend conclusions and carry their evidence. The
// workspace IS the AI source, so every AI-labeled element traces to it.

// 'single_threaded' → 'Single threaded'.
const humanizeCode = (code: string): string => {
  const words = code.replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

type WorkspaceState = RemoteState<OpportunityWorkspaceRecord>;

// "How is this scored?" — the scoring MODEL, so a user understands the number,
// not just this deal's factors. Values come from the backend rubric (same
// constants the score sums), never hard-coded here, so it can't drift.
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

// Explained Health card — the deal's "small report on the score and
// highlighted points" (score + band + the factor list, each factor carrying
// its points and evidence, so the number is never bare — 005 §). Full-width
// on the Overview tab now, with a footer CTA into the Deal Coach drawer for
// the deeper LLM-narrated read (`onExpandCoach`, wired by the parent's ref —
// this card never fetches or renders the coach's assessment itself).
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
          {/* Stacked, not side-by-side: this card sits in a half-width column
              now (2026-08-31), where a 12rem score block beside the factors
              left the evidence about 20 characters wide. */}
          <div className="flex flex-col gap-4">
            <div className="shrink-0">
              {/* Score, band and bar on one line — stacked they used three
                  rows of a card that is now half as wide. */}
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
            {/* The factors — the explanation, i.e. the "highlighted points".
                Each carries points + evidence. */}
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

// Next Best Action callout — action + why + source pill.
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

// The four things that must become TRUE before a deal can close, in order.
// Each label names the CONDITION, not the destination — "Negotiation" told a
// reader nothing, whereas "Proposal sent" is self-explanatory and matches the
// rule behind it (backend keys are unchanged; this is presentation only).
/**
 * The concrete thing to DO when a rung is not yet met.
 *
 * RELAYS the readiness data — it does not decide anything. The rungs, their
 * ready/blocked state and their blockers all come from the backend; this only
 * puts a verb and a destination on the first unmet one, so the stage panel can
 * answer "what do I do now" instead of only "what would advancing mean".
 *
 * Deliberately NOT a second recommendation engine (rule 12): the Deal Coach's
 * risk-driven advice stays in the Next Best Action card, which answers a
 * different question — this one is purely "what does this stage still require".
 */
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
            {/* Say plainly what the strip IS, and that it advises rather than
                refuses — the stage rules do the refusing. */}
            <p className="mt-1 text-xs text-muted-foreground">
              Four things that must be true before it can close. They tick off as the work happens —
              this is guidance, not a lock.
            </p>
          </div>
          {/* Four across once there is room for it: this card is full-width
              again (2026-08-31), and four rungs in a row read as the sequence
              they are. Two-up on narrower viewports. Layout follows the
              container it is actually rendered in, not the viewport. */}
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
                      {/* NOT "blocked" — nothing here prevents anything. The
                          stage machine enforces; this strip only advises. */}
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

/** Plain-language engagement badge for a committee member.
 *
 *  The badge used to print the raw domain token — users saw "cold" and could
 *  not tell what it meant. Worse, it flattened two very different situations
 *  into one word: never contacted on this deal at all, versus contacted and
 *  going stale. The first is the alarming one, so it now says so.
 *
 *  Exported for test; the day count stays in the row subtitle rather than
 *  being repeated here.
 */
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

// Buying Committee — members with engagement + persona flags, silent
// stakeholders, and the honest not-tracked note.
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
            {/* Engagement summary + persona presence. */}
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

            {/* Members list. */}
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

            {/* Silent stakeholders — mapped but gone quiet. */}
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

            {/* Honest absence — personas the schema cannot persist yet. */}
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

// Relationship Intelligence — composed relationship signals, each with
// evidence + a concrete action.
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

// ─── MVP-2 Living Timeline ──────────────────────────────────────────────────
// The ONE composed timeline from the workspace read (activities, proposals, AI
// actions/approvals/contract events, risk assessments), merged chronologically.
// Each event carries a clickable ref + a source label. Replaces the
// activities-only ActivityTimeline so there is exactly one timeline on the deal.

const TIMELINE_KIND_META: Record<string, { icon: typeof Activity; tone: string }> = {
  meeting:        { icon: Users,        tone: 'text-primary' },
  email:          { icon: MessageSquarePlus, tone: 'text-info' },
  call:           { icon: MessageSquarePlus, tone: 'text-info' },
  proposal:       { icon: FileText,     tone: 'text-warning' },
  ai_action:      { icon: Sparkles,     tone: 'text-primary' },
  risk_assessment:{ icon: Shield,       tone: 'text-destructive' },
  milestone:      { icon: Trophy,       tone: 'text-success' },
};

// Route a timeline event's ref to an in-app destination where one exists.
// Refs without a first-class page (activity/quote/audit) render as a plain
// (non-link) row — honest: no dead links to pages that don't exist.
const timelineRefLink = (ev: WorkspaceTimelineEvent): string | null => {
  if (ev.ref.type === 'action_intent') return '/approvals';
  if (ev.ref.type === 'deal_assessment') return '#'; // Coach card lives on this page
  return null;
};

/** Events shown before "Show more". Everything merges into this one stream —
 *  activities, proposal versions, AI actions, approvals, contract events and
 *  risk assessments — so on a busy deal it grew without bound and pushed the
 *  rest of the workspace off the screen. Three answers "what just happened";
 *  the full history is one click away and never truncated silently. */
const TIMELINE_PREVIEW_COUNT = 3;

// Exported for test: rendering the whole DealDetail page to assert on the
// timeline's collapse would drag in a dozen endpoint mocks.
export const WorkspaceTimeline = ({ state }: { state: WorkspaceState }) => {
  // Hook lives here, NOT inside the RemoteBoundary render callback.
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
          {/* Count is explicit both ways: a bare "Show more" hides HOW much is
              hidden, which is the difference between a collapsed list and a
              silently truncated one. */}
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
