import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { motion } from 'framer-motion';
import {
  CheckCircle2, XCircle, Clock, AlertTriangle, ChevronRight,
  Search, FileText, Shield, Sparkles, Mail, Building, TrendingDown,
  Inbox, Briefcase, Loader2, Pencil, Lock, Info,
  Eye,
  type LucideIcon,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { formatDate, formatDateTime } from '@/lib/format';
import { Input } from '@/components/ui/input';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { formatApiError } from '@/lib/api/formatError';
import { RemoteBoundary, EmptyStateCard } from '@/lib/api/RemoteBoundary';
import { PageHeader } from '@/components/enterprise';
import { Markdown } from '@/lib/markdown';
import {
  isIntent, isFollowUpEmailIntent, isReviewerEditableIntent, isCustomerSendIntent,
} from '@/lib/approvals';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';

//: Where a reviewer must go to change a proposal's money. The engine
//: accepts only {subject, body_markdown}; the amount lives on the Quote
//: record with its own version chain, so this is the real route.
const QUOTE_EDIT_HINT =
  'To change the money, edit the draft quote on the deal and have a new proposal drafted.';
import { CitationChip } from '@/components/shared/CitationChip';
import {
  Decisions, ApprovalRequests, Opportunities, Contacts, Accounts, Leads, Quotes,
  type ApprovalRequestRecord, type RemoteRecord, type DocumentEntityType,
} from '@/lib/api/endpoints';
import { openBlobResponse, unpackBlobError } from '@/lib/api/download';
import { unwrapList } from '@/lib/api/adapters';
import { SupportingDocuments } from '@/components/shared/SupportingDocuments';

// ─── Approval row shape (decoupled from the legacy mock contract) ─────────
//
// Mirrors the backend DecisionRead (src/routers/agents.py) — the previous
// adapter tried to map this onto a discount/contract/credit metaphor that
// didn't exist server-side, so every field fell back to '—' or 'Agent'.
// This rebuild surfaces what's actually there: agent_id, rationale,
// hitl_status, confidence, linked entity, and the raw structured output
// so the detail dialog can render real evidence.
interface ApprovalRequest {
  id: string;
  agentId: string;
  agentLabel: string;
  /** Single-line title, e.g. "Stuck-deal nudge — OPP-50005" */
  title: string;
  /** Multi-line free text from the agent — the rationale field. */
  rationale: string;
  /** "Agent · AGT-07" or "Triggered by <user>" — surfaced under the title. */
  triggeredBy: string;
  /** Entity kind (Opportunity / Lead / Account / User) for the badge. */
  entityKind: string;
  /** Short entity reference (OPP-50005 / lead UUID-tail / etc) when known. */
  entityLabel: string | null;
  status: 'pending' | 'approved' | 'rejected' | 'escalated';
  /** SLA-based urgency (CTO-REVIEW-V1 H-3): past due = critical, due within
   *  24h = high, else normal. NEVER derived from model confidence — the
   *  stop-reason "confidence" is uncalibrated (F-15) and 004 §8 forbids
   *  displaying or triaging on it. */
  priority: 'normal' | 'high' | 'critical';
  createdAt: string;
  /** Raw agent JSON output — rendered in the detail dialog as evidence. */
  output: Record<string, unknown>;
  /** Set when this decision's work is carried by an Action-Engine intent that
   *  is still awaiting approval. The decision row is then PROVENANCE only:
   *  approving it here would flip a flag and send nothing, so the card points
   *  at Business Approvals instead (where approve actually executes and the
   *  draft can be edited first). */
  delegatedApprovalId: string | null;
}

// Display catalog — maps each agent_id to a short label + icon family.
// Kept inline so the approvals UI can use lucide components (consistent
// sizing/colour with the rest of the page) rather than emoji.
const AGENT_LABELS: Record<string, { label: string; icon: typeof Sparkles }> = {
  'AGT-01': { label: 'Account enrichment',       icon: Building },
  'AGT-02': { label: 'Teams intent capture',     icon: Mail },
  'AGT-03': { label: 'Lead scoring (MQL)',       icon: Shield },
  'AGT-04': { label: 'Pre-meeting brief',        icon: FileText },
  'AGT-05': { label: 'Transcript summary',       icon: FileText },
  'AGT-06': { label: 'Action-item routing',      icon: Briefcase },
  'AGT-07': { label: 'Stuck-deal nudge',         icon: AlertTriangle },
  'AGT-08': { label: 'Win/loss synthesis',       icon: TrendingDown },
  'AGT-09': { label: 'TCV range suggestion',     icon: Sparkles },
  'AGT-10': { label: 'Pipeline Q&A',             icon: Sparkles },
  'AGT-11': { label: 'CLM narrative',            icon: FileText },
  'AGT-12': { label: 'Morning nudge',            icon: Sparkles },
  'AGT-13': { label: 'Customer sentiment',       icon: AlertTriangle },
  'AGT-14': { label: 'Quota-risk brief',         icon: AlertTriangle },
  'AGT-15': { label: 'Closed-lost themes',       icon: TrendingDown },
  'AGT-16': { label: 'Transcript tagging',       icon: Sparkles },
};
const FALLBACK_AGENT = { label: 'Agent decision', icon: Sparkles };

const ENTITY_LABEL: Record<string, string> = {
  opportunity:   'Opportunity',
  opportunities: 'Opportunity',
  lead:          'Lead',
  leads:         'Lead',
  account:       'Account',
  accounts:      'Account',
  contact:       'Contact',
  contacts:      'Contact',
  user:          'User',
  users:         'User',
  organizations: 'Org',
};

const statusConfig: Record<string, { label: string; color: string; bg: string; darkBg: string }> = {
  pending: { label: 'Pending', color: 'text-warning', bg: 'bg-warning/10', darkBg: 'dark:bg-warning/10' },
  approved: { label: 'Approved', color: 'text-success', bg: 'bg-success/10', darkBg: 'dark:bg-success/10' },
  rejected: { label: 'Rejected', color: 'text-destructive', bg: 'bg-destructive/10', darkBg: 'dark:bg-destructive/10' },
  escalated: { label: 'Escalated', color: 'text-info', bg: 'bg-info/10', darkBg: 'dark:bg-info/10' },
};
const priorityColors: Record<string, string> = {
  normal: 'bg-muted text-muted-foreground',
  high: 'bg-orange-500/10 text-orange-500',
  critical: 'bg-destructive/10 text-destructive',
};

/** Pull the most user-recognisable label out of an agent's output dict.
 *  Each agent emits a different shape so we try a small priority list of
 *  known fields. Returns null when we can't find anything useful — caller
 *  falls back to a short UUID. */
const deriveEntityLabel = (output: Record<string, unknown>): string | null => {
  const tryField = (k: string): string | null => {
    const v = output[k];
    return typeof v === 'string' && v.trim().length > 0 ? v.trim() : null;
  };
  return (
    tryField('opportunity_short_id') ??
    tryField('opportunity_name') ??
    tryField('account_name') ??
    tryField('lead_subject') ??
    tryField('salesperson') ??
    tryField('recommended_owner') ??
    null
  );
};

// H-3 — queue urgency comes from the review SLA, never from stop-reason
// "confidence" (uncalibrated, F-15; 004 §8 forbids triaging on it).
// AgentDecision rows carry no sla_due_at, so the implied SLA mirrors the
// approval-request convention (approval_request_service.py: 5 business
// days ≈ 7 calendar days from submission).
const DECISION_SLA_MS = 7 * 24 * 60 * 60 * 1000;
// `.rationale` at the top level is the LLM ADAPTER's own generic completion
// note (claude_adapter.py: `f"Claude {model} stop_reason={stop}."`) — Iron
// Rule 5 requires every call to carry SOME rationale in shape, even a
// fallback one, but it is never the agent's actual domain reasoning. That
// lives inside the structured `output.rationale` (e.g. AGT-03's paragraph
// about THIS lead) when the agent returns one. Prefer it; fall back to the
// generic note only for agents whose output has no rationale field at all.
const displayRationale = (r: ApprovalRequest): string => {
  const out = r.output;
  const structured = out && typeof out === 'object'
    ? (out as Record<string, unknown>).rationale
    : null;
  return typeof structured === 'string' && structured ? structured : r.rationale;
};

// Lower rank = more urgent = sorts first.
const PRIORITY_RANK: Record<ApprovalRequest['priority'], number> = {
  critical: 0,
  high: 1,
  normal: 2,
};

const derivePriority = (createdAt: string, hitlStatus: string): ApprovalRequest['priority'] => {
  if (hitlStatus !== 'pending') return 'normal';
  const created = Date.parse(createdAt);
  if (!Number.isFinite(created)) return 'normal';
  const dueAt = created + DECISION_SLA_MS;
  const now = Date.now();
  if (now >= dueAt) return 'critical';                       // past SLA
  if (dueAt - now <= 24 * 60 * 60 * 1000) return 'high';     // due within 24h
  return 'normal';
};

const toApproval = (r: Record<string, unknown>): ApprovalRequest => {
  const hitlStatus = String(r.hitl_status ?? r.status ?? 'pending').toLowerCase();
  const validStatus: ApprovalRequest['status'] =
    (['pending', 'approved', 'rejected', 'escalated'] as const).includes(hitlStatus as 'pending')
      ? (hitlStatus as ApprovalRequest['status'])
      : 'pending';

  const agentId = String(r.agent_id ?? '—');
  const agentMeta = AGENT_LABELS[agentId] ?? FALLBACK_AGENT;
  const output = (r.output && typeof r.output === 'object'
    ? (r.output as Record<string, unknown>)
    : {});
  const entityKindRaw = typeof r.linked_entity_type === 'string' ? r.linked_entity_type : '';
  const entityKind = ENTITY_LABEL[entityKindRaw] ?? (entityKindRaw || '—');
  const entityLabel = deriveEntityLabel(output);
  // NOTE: the backend still returns `confidence` — it is deliberately not
  // mapped or displayed (H-3 / 004 §8: uncalibrated confidence is never
  // shown and never drives triage).
  const rationale = typeof r.rationale === 'string' ? r.rationale : '';
  const triggeredBy = typeof r.triggered_by === 'string' ? r.triggered_by : 'system';
  const triggeredByLabel = triggeredBy === 'system' || !triggeredBy
    ? `Auto-fired by ${agentMeta.label}`
    : `Triggered by ${triggeredBy}`;
  const titleSuffix = entityLabel ?? (entityKindRaw
    ? `${ENTITY_LABEL[entityKindRaw] ?? entityKindRaw}`
    : null);
  const createdAt = String(r.created_at ?? '');
  return {
    id: String(r.id ?? ''),
    agentId,
    agentLabel: agentMeta.label,
    title: titleSuffix ? `${agentMeta.label} — ${titleSuffix}` : agentMeta.label,
    rationale,
    triggeredBy: triggeredByLabel,
    entityKind,
    entityLabel,
    status: validStatus,
    priority: derivePriority(createdAt, hitlStatus),
    createdAt,
    output,
    delegatedApprovalId: typeof r.delegated_approval_request_id === 'string'
      ? r.delegated_approval_request_id
      : null,
  };
};

const iconForAgent = (agentId: string) =>
  (AGENT_LABELS[agentId] ?? FALLBACK_AGENT).icon;

const Approvals = () => {
  const state = useRemoteData(
    ['decisions', 'pending'],
    () => Decisions.list().then((r) => unwrapList(r, toApproval)),
    // Zero AI decisions must still render the page: the Business Approvals
    // tab has its own data source, and Today deep-links here with
    // ?open=<approval_id> (M-13) — an empty-state wall would dead-end both.
    // Each tab renders its own honest empty state instead.
    { isEmpty: () => false },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No approvals pending"
      emptyMessage="No agent decisions are waiting on a human reviewer right now. Decisions land here when agents need approval for actions."
    >
      {(rows) => <ApprovalsInner remoteRequests={rows} />}
    </RemoteBoundary>
  );
};

const ApprovalsInner = ({ remoteRequests }: { remoteRequests: ApprovalRequest[] }) => {
  // URL-driven active tab so the sidebar can deep-link to either panel.
  // `?tab=business` lands on Business Approvals; default is AI Decisions.
  // `all` is preserved as a legacy alias for `ai` from earlier shareable links.
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get('tab');
  const validTabs = new Set(['ai', 'business', 'pending', 'history']);
  const initialTab = tabParam === 'all'
    ? 'ai'
    : (tabParam && validTabs.has(tabParam) ? tabParam : 'ai');
  const handleTabChange = (next: string) => {
    const params = new URLSearchParams(searchParams);
    if (next === 'ai') params.delete('tab'); else params.set('tab', next);
    setSearchParams(params, { replace: true });
  };

  // Business-approval counters surfaced in the stats cards alongside AI
  // Decisions counts. Refreshed on mount and after every business action so
  // the headline numbers move when an approver hits Approve / Reject.
  const [businessStats, setBusinessStats] = useState({ pending: 0, approved: 0, rejected: 0, escalated: 0 });
  const reloadBusinessStats = async () => {
    try {
      const all = await ApprovalRequests.list({ limit: 500 });
      const now = Date.now();
      setBusinessStats({
        pending:  all.filter((r) => r.status === 'pending').length,
        approved: all.filter((r) => r.status === 'approved' || r.status === 'executed').length,
        rejected: all.filter((r) => r.status === 'rejected').length,
        // Real escalation signal: a still-pending request past its SLA is what
        // the beat worker escalates on (no separate status is stored). Count the
        // real overdue set rather than showing a hardcoded 0.
        escalated: all.filter((r) => r.status === 'pending' && r.sla_due_at && new Date(r.sla_due_at).getTime() < now).length,
      });
    } catch {
      // Non-fatal — stats just stay at their last known value.
    }
  };
  useEffect(() => { void reloadBusinessStats(); }, []);

  const [search, setSearch] = useState('');
  const [selectedRequest, setSelectedRequest] = useState<ApprovalRequest | null>(null);
  const [comment, setComment] = useState('');
  const [allRequests, setAllRequests] = useState<ApprovalRequest[]>(remoteRequests);
  // Tracks ids that have an in-flight Approve / Reject mutation so the
  // inline buttons can disable + spin while the POST is pending.
  const [pendingIds, setPendingIds] = useState<Set<string>>(new Set());
  // Detail-dialog collapse state. Both sections start collapsed so the
  // Approve / Reject buttons stay visible without scrolling — opening
  // either expands inline within the dialog's middle scroll area.
  const [rationaleExpanded, setRationaleExpanded] = useState(false);
  // Top stat-card filter. 'all' = no filter; otherwise narrows the list
  // (and the "All Requests" / "My Pending" tabs) to that single status.
  // Clicking the active card a second time clears the filter.
  type StatusKey = ApprovalRequest['status'];
  const [statusFilter, setStatusFilter] = useState<StatusKey | 'all'>('all');

  useEffect(() => {
    setAllRequests(remoteRequests);
  }, [remoteRequests]);

  // M-13 — deep link from Today: /approvals?open=<id> auto-opens the
  // matching approval instead of dead-ending at the list. AI-decision ids
  // open the detail dialog; engine/business approval-request ids land on
  // the Business tab with the card highlighted + scrolled into view. The
  // param is consumed once, then stripped, so closing doesn't re-open.
  const [businessHighlightId, setBusinessHighlightId] = useState<string | null>(null);
  const openParam = searchParams.get('open');
  useEffect(() => {
    if (!openParam) return;
    const params = new URLSearchParams(searchParams);
    params.delete('open');
    const match = allRequests.find((r) => r.id === openParam);
    if (match) {
      setSelectedRequest(match);
    } else {
      // Not an AI decision — it's an engine/business approval request
      // (the shape Today's approval cards carry, today_service.py).
      setBusinessHighlightId(openParam);
      params.set('tab', 'business');
    }
    setSearchParams(params, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openParam, allRequests]);

  // Reset collapse state whenever the user opens a different request, so
  // a previously-expanded rationale doesn't carry over to the next one.
  useEffect(() => {
    setRationaleExpanded(false);
  }, [selectedRequest?.id]);

  const filtered = allRequests
    .filter((r) => {
      // Status-card filter takes precedence — clicking a card narrows the
      // whole page to that single status, regardless of which tab is active.
      if (statusFilter !== 'all' && r.status !== statusFilter) return false;
      const q = search.trim().toLowerCase();
      if (!q) return true;
      return (
        r.title.toLowerCase().includes(q) ||
        displayRationale(r).toLowerCase().includes(q) ||
        r.agentLabel.toLowerCase().includes(q) ||
        r.agentId.toLowerCase().includes(q) ||
        (r.entityLabel ?? '').toLowerCase().includes(q)
      );
    })
    // Urgency-first triage (feeds both the AI Decisions tab and My Pending):
    // with 20 pending decisions, chronological order tells you nothing about
    // which one to look at first. Pending items always lead as a block —
    // critical (past SLA) > high (due <24h) > normal, longest-waiting first
    // within a tier. Decided rows follow, most-recently-decided first
    // (unchanged from the prior order) — a resolved item isn't a triage
    // question anymore.
    .sort((a, b) => {
      const aPending = a.status === 'pending' ? 0 : 1;
      const bPending = b.status === 'pending' ? 0 : 1;
      if (aPending !== bPending) return aPending - bPending;
      if (a.status === 'pending') {
        const rank = PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority];
        if (rank !== 0) return rank;
        return Date.parse(a.createdAt) - Date.parse(b.createdAt);
      }
      return Date.parse(b.createdAt) - Date.parse(a.createdAt);
    });

  // Headline stats sum AI Decisions + Business Approvals so the cards
  // reflect every approval touch — clicking Approve on a Business request
  // bumps the Approved count immediately on next refresh.
  const stats = {
    pending:  allRequests.filter(r => r.status === 'pending').length  + businessStats.pending,
    approved: allRequests.filter(r => r.status === 'approved').length + businessStats.approved,
    rejected: allRequests.filter(r => r.status === 'rejected').length + businessStats.rejected,
    escalated: allRequests.filter(r => r.status === 'escalated').length + businessStats.escalated,
  };

  /** Shared mutation for both the inline buttons and the dialog footer.
   *  Optimistic update + rollback on failure. `note` is only passed on
   *  reject (we use override when the user wrote a comment, dismiss when
   *  they didn't). */
  const mutateRequest = async (
    req: ApprovalRequest,
    action: 'approve' | 'reject',
    note?: string,
  ) => {
    const prev = allRequests;
    const newStatus = action === 'approve' ? 'approved' : 'rejected';
    setAllRequests((p) => p.map((r) => (r.id === req.id ? { ...r, status: newStatus } : r)));
    setPendingIds((s) => { const next = new Set(s); next.add(req.id); return next; });
    try {
      if (action === 'approve') {
        await Decisions.accept(req.id);
        toast.success('Decision approved');
      } else if (note && note.trim().length > 0) {
        await Decisions.override(req.id, note.trim());
        toast.success('Decision rejected with note');
      } else {
        await Decisions.dismiss(req.id);
        toast.success('Decision dismissed');
      }
    } catch (err) {
      setAllRequests(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message)
        : 'Failed to update decision';
      toast.error(msg);
    } finally {
      setPendingIds((s) => { const next = new Set(s); next.delete(req.id); return next; });
    }
  };

  const handleAction = async (action: 'approve' | 'reject') => {
    if (!selectedRequest) return;
    await mutateRequest(selectedRequest, action, comment);
    setSelectedRequest((cur) => (cur ? { ...cur, status: action === 'approve' ? 'approved' : 'rejected' } : cur));
    setComment('');
  };

  return (
    <div className="space-y-6">
      {/* H-2: the dead "Configure Rules" button (no onClick, no backend) was
          deleted — fake controls are forbidden in governance UI. Rule
          configuration ships with the /approval-rules backend. */}
      <PageHeader
        title="Approvals"
        description="Multi-step approval workflows for discounts, contracts & exceptions"
        className="mb-0"
      />

      {/* Stat cards — now actionable. Each card is a filter chip: click
          it to narrow the list to that single status, click the active
          card again (or "Clear filter" below) to reset. The active card
          gets a ring + slight lift so the filter state is obvious. */}
      <div className="space-y-2">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          {(Object.entries(stats) as [StatusKey, number][]).map(([key, val]) => {
            const cfg = statusConfig[key];
            const isActive = statusFilter === key;
            return (
              <motion.div key={key} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
                <button
                  type="button"
                  onClick={() => setStatusFilter((cur) => (cur === key ? 'all' : key))}
                  aria-pressed={isActive}
                  title={isActive
                    ? `Clear ${cfg.label} filter`
                    : `Show only ${cfg.label.toLowerCase()} decisions`}
                  className={`w-full rounded-xl border bg-card p-4 text-center transition-all hover:-translate-y-0.5 hover:shadow-card focus:outline-none focus:ring-2 focus:ring-primary/50 ${cfg.bg} ${cfg.darkBg} ${
                    isActive
                      ? 'border-primary ring-2 ring-primary/40 shadow-glow'
                      : 'border-transparent'
                  }`}
                >
                  <p className={`text-2xl font-bold ${cfg.color}`}>{val}</p>
                  <p className="text-xs text-muted-foreground capitalize">{cfg.label}</p>
                  {isActive && (
                    <p className="mt-1 text-xs font-medium text-primary">
                      Filter active · click to clear
                    </p>
                  )}
                </button>
              </motion.div>
            );
          })}
        </div>
        {statusFilter !== 'all' && (
          <div className="flex items-center justify-end">
            <button
              type="button"
              onClick={() => setStatusFilter('all')}
              className="text-xs font-medium text-primary hover:underline"
            >
              Clear filter — show all statuses
            </button>
          </div>
        )}
      </div>

      <Tabs value={initialTab} onValueChange={handleTabChange}>
        <div className="flex items-center justify-between gap-4">
          <TabsList>
            <TabsTrigger value="ai">AI Decisions</TabsTrigger>
            <TabsTrigger value="business">Business Approvals</TabsTrigger>
            <TabsTrigger value="pending">My Pending ({stats.pending})</TabsTrigger>
            <TabsTrigger value="history">History</TabsTrigger>
          </TabsList>
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input placeholder="Search requests..." className="pl-9 w-64" value={search} onChange={e => setSearch(e.target.value)} />
          </div>
        </div>

        <TabsContent value="ai" className="space-y-3 mt-4">
          {filtered.length === 0 ? (
            search.trim()
              ? <EmptyStateCard
                  title="No requests match your search"
                  message="Try clearing the search box to see every decision in the queue."
                />
              : <EmptyStateCard
                  title="No AI decisions waiting"
                  message="Agent-proposed work that needs a human decision will appear here."
                />
          ) : (
            filtered.map((req, i) => {
              const Icon = iconForAgent(req.agentId);
              const cfg = statusConfig[req.status];
              return (
                <motion.div key={req.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i, 10) * 0.04 }}>
                  <Card className="cursor-pointer hover:border-primary/30 transition-colors" onClick={() => setSelectedRequest(req)}>
                    <CardContent className="p-4 flex items-center gap-4">
                      <div className={`h-10 w-10 shrink-0 rounded-lg ${cfg.bg} flex items-center justify-center`}>
                        <Icon className={`h-5 w-5 ${cfg.color}`} />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <p className="font-medium truncate">{req.title}</p>
                          <Badge variant="outline" className={priorityColors[req.priority]}>{req.priority}</Badge>
                          <Badge variant="outline" className="bg-muted/40 text-xs font-normal">
                            {req.agentId}
                          </Badge>
                        </div>
                        {displayRationale(req) && (
                          <p className="line-clamp-2 text-xs text-muted-foreground mt-0.5">
                            {displayRationale(req).replace(/\*\*/g, '')}
                          </p>
                        )}
                        <p className="text-xs text-muted-foreground/80 mt-1">
                          {req.entityKind}
                          {req.entityLabel ? ` · ${req.entityLabel}` : ''}
                          {req.createdAt ? ` · ${formatDateTime(req.createdAt)}` : ''}
                        </p>
                        {req.delegatedApprovalId && (
                          /* One item, ONE decision surface: the real (executing)
                             decision lives on the approval request. Deciding it
                             here would flip a flag and send nothing. */
                          <Link
                            to={`/approvals?tab=business&open=${req.delegatedApprovalId}`}
                            onClick={(e) => e.stopPropagation()}
                            className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
                          >
                            Decide in Business Approvals
                            <ChevronRight className="h-3 w-3" />
                          </Link>
                        )}
                      </div>
                      <Badge className={`${cfg.bg} ${cfg.color} shrink-0 border-0`}>{cfg.label}</Badge>
                      <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                    </CardContent>
                  </Card>
                </motion.div>
              );
            })
          )}
        </TabsContent>

        <TabsContent value="business" className="mt-4">
          <BusinessApprovals onStatsChanged={reloadBusinessStats} highlightId={businessHighlightId} />
        </TabsContent>

        <TabsContent value="pending" className="mt-4">
          <div className="space-y-3">
            {(() => {
              const rows = filtered.filter((r) => r.status === 'pending');
              if (rows.length === 0) {
                return (
                  <EmptyStateCard
                    title="Pending queue is clear"
                    message="No agent decisions are waiting on a reviewer right now."
                  />
                );
              }
              // H-2 (005 §6 anti-rubber-stamp): NO inline one-click Approve
              // or Reject on list cards. Both decisions require opening the
              // detail dialog, which renders the rationale + proposed
              // output evidence before offering the buttons.
              return rows.map((req) => {
                const Icon = iconForAgent(req.agentId);
                return (
                  <Card
                    key={req.id}
                    className="cursor-pointer hover:border-primary/30 transition-colors"
                    onClick={() => setSelectedRequest(req)}
                  >
                    <CardContent className="p-4 flex items-center gap-4">
                      <div className="h-10 w-10 shrink-0 rounded-lg bg-warning/10 flex items-center justify-center">
                        <Icon className="h-5 w-5 text-warning" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <p className="font-medium truncate">{req.title}</p>
                          <Badge variant="outline" className={priorityColors[req.priority]}>{req.priority}</Badge>
                        </div>
                        {req.rationale && (
                          <p className="line-clamp-1 text-xs text-muted-foreground mt-0.5">
                            {req.rationale.replace(/\*\*/g, '')}
                          </p>
                        )}
                        <p className="text-xs text-muted-foreground/80">
                          {req.entityKind}{req.entityLabel ? ` · ${req.entityLabel}` : ''}
                        </p>
                      </div>
                      <span className="shrink-0 text-xs text-muted-foreground">Review to decide</span>
                      <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                    </CardContent>
                  </Card>
                );
              });
            })()}
          </div>
        </TabsContent>

        <TabsContent value="history" className="mt-4">
          <div className="space-y-3">
            {(() => {
              const historyRows = allRequests.filter(
                (r) => r.status === 'approved' || r.status === 'rejected',
              );
              if (historyRows.length === 0) {
                return (
                  <EmptyStateCard
                    title="No completed approvals yet"
                    message="Approved or rejected decisions will appear here as the team works through pending requests."
                  />
                );
              }
              return historyRows.map((req) => {
                const cfg = statusConfig[req.status];
                return (
                  <Card key={req.id} className="opacity-80 cursor-pointer hover:opacity-100 transition-opacity" onClick={() => setSelectedRequest(req)}>
                    <CardContent className="p-4 flex items-center gap-4">
                      <div className={`h-10 w-10 shrink-0 rounded-lg ${cfg.bg} flex items-center justify-center`}>
                        {req.status === 'approved'
                          ? <CheckCircle2 className={`h-5 w-5 ${cfg.color}`} />
                          : <XCircle className={`h-5 w-5 ${cfg.color}`} />}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="font-medium truncate">{req.title}</p>
                        <p className="text-xs text-muted-foreground">
                          {req.entityKind}{req.entityLabel ? ` · ${req.entityLabel}` : ''} · {req.triggeredBy}
                          {req.createdAt ? ` · ${formatDateTime(req.createdAt)}` : ''}
                        </p>
                      </div>
                      <Badge className={`${cfg.bg} ${cfg.color} shrink-0 border-0`}>{cfg.label}</Badge>
                    </CardContent>
                  </Card>
                );
              });
            })()}
          </div>
        </TabsContent>

      </Tabs>

      {/* Detail dialog — pinned-footer layout. The dialog is a flex column
          capped at 85vh; header + footer stay fixed, only the middle
          content area scrolls. That way the Approve / Reject buttons are
          always visible without the user having to scroll past long
          rationales or JSON output blobs. Rationale + Proposed output
          both collapse by default (~5rem) with a Show more / Show less
          toggle so the initial view fits in the dialog without the
          inner area needing to scroll either. */}
      <Dialog open={!!selectedRequest} onOpenChange={(o) => { if (!o) { setSelectedRequest(null); setComment(''); } }}>
        <DialogContent className="max-w-xl max-h-[85vh] p-0 flex flex-col gap-0">
          {selectedRequest && (
            <>
              <DialogHeader className="px-6 pt-6 pb-3 border-b border-border">
                <DialogTitle className="flex items-start gap-3 pr-6">
                  {(() => {
                    const Icon = iconForAgent(selectedRequest.agentId);
                    const cfg = statusConfig[selectedRequest.status];
                    return (
                      <div className={`h-9 w-9 shrink-0 rounded-lg ${cfg.bg} flex items-center justify-center`}>
                        <Icon className={`h-5 w-5 ${cfg.color}`} />
                      </div>
                    );
                  })()}
                  <div className="flex-1 min-w-0">
                    <div className="text-base">{selectedRequest.title}</div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      <Badge variant="outline" className="text-xs font-normal">
                        {selectedRequest.agentId}
                      </Badge>
                      <Badge variant="outline" className={`text-xs ${priorityColors[selectedRequest.priority]}`}>
                        {selectedRequest.priority}
                      </Badge>
                      <Badge className={`text-xs ${statusConfig[selectedRequest.status].bg} ${statusConfig[selectedRequest.status].color} border-0`}>
                        {statusConfig[selectedRequest.status].label}
                      </Badge>
                    </div>
                  </div>
                </DialogTitle>
              </DialogHeader>

              {/* Scrollable middle area — flex-1 + min-h-0 so it shrinks
                  properly within the capped dialog height. */}
              <div className="flex-1 min-h-0 overflow-y-auto px-6 py-4 space-y-4">
                <div className="grid grid-cols-2 gap-3 text-sm">
                  <div>
                    <p className="text-muted-foreground text-xs">Linked entity</p>
                    <p className="font-medium break-words">
                      {selectedRequest.entityKind}
                      {selectedRequest.entityLabel ? ` · ${selectedRequest.entityLabel}` : ''}
                    </p>
                  </div>
                  {/* H-3: no confidence cell — the stop-reason number is
                      uncalibrated (F-15) and 004 §8 forbids displaying it.
                      Reviewers judge the rationale + proposed output below. */}
                  <div>
                    {/* .triggeredBy is already a full self-describing sentence
                        ("Triggered by marketing_lead" / "Auto-fired by AGT-03")
                        — a static "Triggered by" caption above it doubled the
                        phrase. "Source" reads correctly for both shapes. */}
                    <p className="text-muted-foreground text-xs">Source</p>
                    <p className="font-medium break-words">{selectedRequest.triggeredBy}</p>
                  </div>
                  <div>
                    <p className="text-muted-foreground text-xs">Created</p>
                    <p className="font-medium">
                      {selectedRequest.createdAt ? formatDateTime(selectedRequest.createdAt) : '—'}
                    </p>
                  </div>
                </div>

                {displayRationale(selectedRequest) && (
                  <div>
                    <p className="text-sm font-medium mb-1">Agent rationale</p>
                    <div className="relative">
                      <div
                        className={`rounded-md border border-border bg-muted/30 p-3 text-xs leading-relaxed whitespace-pre-wrap break-words text-foreground/90 transition-[max-height] ${
                          rationaleExpanded ? 'max-h-none' : 'max-h-[5rem] overflow-hidden'
                        }`}
                      >
                        {displayRationale(selectedRequest)}
                      </div>
                      {!rationaleExpanded && (
                        <div className="pointer-events-none absolute inset-x-0 bottom-0 h-6 rounded-b-md bg-gradient-to-t from-muted/40 to-transparent" />
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => setRationaleExpanded((v) => !v)}
                      className="mt-1 text-xs font-medium text-primary hover:underline"
                    >
                      {rationaleExpanded ? 'Show less' : 'Show more'}
                    </button>
                  </div>
                )}

                {selectedRequest.status === 'pending' && (
                  <div>
                    <label className="text-sm font-medium block mb-1">
                      Reviewer note (optional)
                    </label>
                    <Textarea
                      placeholder="Add a reason if rejecting, or context for the audit trail…"
                      value={comment}
                      onChange={(e) => setComment(e.target.value)}
                      rows={2}
                    />
                    <p className="text-xs text-muted-foreground mt-1">
                      Approve → applies the agent's output. Reject without a note → dismiss.
                      Reject with a note → override (the note is captured in the audit log).
                    </p>
                  </div>
                )}
              </div>

              {/* Pinned footer — sits outside the scroll area so Approve /
                  Reject stay visible regardless of content length. */}
              <DialogFooter className="gap-2 px-6 py-4 border-t border-border bg-background/95">
                {selectedRequest.delegatedApprovalId ? (
                  /* This decision's work executes through its approval request.
                     Approving here would flip a flag and send nothing — so the
                     footer routes to the surface where approve actually runs
                     (and the draft can be edited first). */
                  <>
                    <p className="mr-auto text-xs text-muted-foreground">
                      This action is decided under Business Approvals, where
                      approving actually runs it.
                    </p>
                    <Button variant="outline" onClick={() => setSelectedRequest(null)}>Close</Button>
                    <Button
                      className="bg-primary text-primary-foreground hover:bg-primary/90"
                      onClick={() => {
                        const id = selectedRequest.delegatedApprovalId;
                        setSelectedRequest(null);
                        const params = new URLSearchParams(searchParams);
                        params.set('tab', 'business');
                        if (id) params.set('open', id);
                        setSearchParams(params, { replace: true });
                      }}
                    >
                      Review &amp; decide
                    </Button>
                  </>
                ) : selectedRequest.status === 'pending' ? (
                  <>
                    <Button
                      variant="outline"
                      className="text-destructive border-destructive/30 hover:bg-destructive/10"
                      onClick={() => void handleAction('reject')}
                      disabled={pendingIds.has(selectedRequest.id)}
                    >
                      {comment.trim().length > 0 ? 'Reject with note' : 'Dismiss'}
                    </Button>
                    <Button
                      className="bg-primary text-primary-foreground hover:bg-primary/90"
                      onClick={() => void handleAction('approve')}
                      disabled={pendingIds.has(selectedRequest.id)}
                    >
                      {pendingIds.has(selectedRequest.id)
                        ? <><Loader2 className="h-3.5 w-3.5 mr-1 animate-spin inline" /> Saving…</>
                        : 'Approve'}
                    </Button>
                  </>
                ) : (
                  <Button variant="outline" onClick={() => setSelectedRequest(null)}>Close</Button>
                )}
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
};

// ─── BusinessApprovals — FR-AP-* inbox for human-initiated approvals ─────────
//
// Distinct from the AI-Decisions tab (above): this list shows business
// decisions (target reductions, down-sizes, mid-year quota cuts, etc.)
// that need an approver's sign-off before the requester can act.
// Backend: /api/v1/approval-requests/*.

const REQUEST_TYPE_LABELS: Record<string, string> = {
  'target.replan':           'Target replan',
  'opportunity.downsize':    'Opportunity down-size',
  'opportunity.closed_won':  'Closed-won validation',
  'quota.midyear_cut':       'Mid-year quota cut',
  'discount.large':          'Discount > threshold',
};

// ─── Action Engine intents (MISSION-002) ─────────────────────────────────────
// Requests whose request_type starts with "intent." come from the Action
// Execution Engine (src/services/action_engine.py): approving them EXECUTES
// the action server-side; rejecting rejects the intent. They get a richer
// card (005 §6 anatomy: WHAT / WHY / IMPACT / AUTHORITY / UNDO / SLA) instead
// of the generic business-approval row.

// Record-level wrappers over the pure predicates in lib/approvals (kept pure
// so they are testable without rendering this page).
const isIntentRequest = (r: ApprovalRequestRecord) => isIntent(r.request_type);
const isFollowUpEmailRequest = (r: ApprovalRequestRecord) =>
  isFollowUpEmailIntent(r.request_type);
const isReviewerEditableRequest = (r: ApprovalRequestRecord) =>
  isReviewerEditableIntent(r.request_type);
const isCustomerSendRequest = (r: ApprovalRequestRecord) =>
  isCustomerSendIntent(r.request_type);

/** "intent.create_task" → "Create task". */
const intentTypeLabel = (requestType: string): string => {
  const t = requestType.replace(/^intent\./, '').replace(/_/g, ' ').trim();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : requestType;
};

/** Modal-title label — known business types keep their catalog label; intent
 *  types get a humanised one. (Deliberately NOT added to REQUEST_TYPE_LABELS:
 *  that map also feeds the Submit dialog's <select>, and hand-submitting an
 *  "intent.*" request would create an approval row with no real intent
 *  behind it.) */
const displayRequestType = (requestType: string): string =>
  REQUEST_TYPE_LABELS[requestType]
    ?? (requestType.startsWith('intent.') ? intentTypeLabel(requestType) : requestType);

/** "transcript:3f2a9c1d-…" → "transcript:3f2a9c1d…" evidence-chip text. */
/** One-line preview of a payload value for the generic intent card. */
/** Headings for the proposal document's standard sections, mirroring
 *  DOCUMENT_SECTIONS in src/agents/skill_proposal.py. */
const DOC_SECTION_LABELS: Record<string, string> = {
  executive_summary: 'Executive summary',
  scope_approach: 'Scope & approach',
  commercials: 'Commercials',
  validity_next_steps: 'Validity & next steps',
};

const payloadValuePreview = (v: unknown): string => {
  // Booleans read as a decision, not as a literal: "Attach document — true" is
  // machine output where "Yes" is an answer.
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  // An absent value printed `JSON.stringify(null)` -> the literal word "null"
  // on the reviewer's card (seen 2026-08-30 on a proposal drafted before the
  // document existed). An em dash says "nothing here" without pretending the
  // field is a string.
  if (v === null || v === undefined) return '—';
  // A section dict is TEXT the reviewer has to actually read. Left to
  // JSON.stringify it arrives as `{"executive_summary":"This proposal sets…` —
  // the same dev-output-on-screen problem as a raw intent code.
  if (v && typeof v === 'object' && !Array.isArray(v)) {
    const parts = Object.entries(v as Record<string, unknown>)
      .filter(([, text]) => typeof text === 'string' && text.trim())
      .map(([key, text]) => `${DOC_SECTION_LABELS[key] ?? payloadFieldLabel(key)}: ${text}`);
    if (parts.length) return parts.join('\n\n');
  }
  const s = typeof v === 'string' ? v : JSON.stringify(v);
  if (typeof s !== 'string') return String(v);
  return s.length > 120 ? `${s.slice(0, 117)}…` : s;
};

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const isUuid = (v: unknown): v is string => typeof v === 'string' && UUID_RE.test(v);
/** A raw UUID means nothing to a reviewer — show a short reference token
 *  (full value on hover) instead of a wall of hex. */
const shortId = (s: string): string => `${s.slice(0, 8)}…${s.slice(-4)}`;

/** snake_case payload keys → human field labels. Known keys get a curated
 *  label; anything else is title-cased with trailing "id"/"markdown" dropped
 *  (e.g. "close_date" → "Close date", "to_contact_id" → "To (contact)"). */
/** Which StaffMind record an approval's evidence should attach to.
 *
 *  An approval is not a document parent — documents hang off records. The
 *  request carries `linked_entity_type` (backend writes it plural, e.g.
 *  "opportunities"), so normalize it to a DocumentEntityType and return null
 *  when the request links to something documents cannot hang off (a quote, a
 *  task) rather than guessing an anchor. */
const APPROVAL_DOC_ANCHOR: Record<string, DocumentEntityType> = {
  opportunities: 'opportunity', opportunity: 'opportunity',
  leads: 'lead', lead: 'lead',
  accounts: 'account', account: 'account',
  contacts: 'contact', contact: 'contact',
};

function approvalDocAnchor(
  r: Record<string, unknown>,
): { type: DocumentEntityType; id: string } | null {
  const raw = typeof r.linked_entity_type === 'string' ? r.linked_entity_type : '';
  const id = typeof r.linked_entity_id === 'string' ? r.linked_entity_id : '';
  const type = APPROVAL_DOC_ANCHOR[raw.toLowerCase()];
  return type && id ? { type, id } : null;
}

const PAYLOAD_FIELD_LABELS: Record<string, string> = {
  subject: 'Subject',
  body_markdown: 'Message',
  to_contact_id: 'To (contact)',
  contact_id: 'Contact',
  opportunity_id: 'Opportunity',
  account_id: 'Account',
  lead_id: 'Lead',
  quote_id: 'Quote',
  document_sections: 'Proposal document',
  attach_document: 'Attach document',
  meeting_id: 'Meeting',
  task_id: 'Task',
  citations: 'Evidence',
};
const payloadFieldLabel = (k: string): string =>
  PAYLOAD_FIELD_LABELS[k]
    ?? k
        .replace(/_/g, ' ')
        .replace(/\bmarkdown\b/i, '')
        .replace(/\bid\b/i, '')
        .trim()
        .replace(/^\w/, (c) => c.toUpperCase());

// ── Resolve id payload fields to real names ──────────────────────────────
// A reviewer needs to know WHICH opportunity/contact/account an agent action
// touches — a UUID tells them nothing. These four fields have a single-get
// endpoint, so the card looks the record up (react-query cached, so a repeated
// id fetches once across all cards) and shows its name, falling back to the
// compact id token while loading or if the lookup fails / is forbidden.
// quote_id has no single-get endpoint, so it stays a token.
type RefKind = 'opportunity' | 'contact' | 'account' | 'lead';

const FIELD_REF_KIND: Record<string, RefKind> = {
  opportunity_id: 'opportunity',
  contact_id: 'contact',
  to_contact_id: 'contact',
  account_id: 'account',
  lead_id: 'lead',
};

const refFetcher: Record<RefKind, (id: string) => Promise<RemoteRecord>> = {
  opportunity: (id) => Opportunities.get(id),
  contact: (id) => Contacts.get(id),
  account: (id) => Accounts.get(id),
  lead: (id) => Leads.get(id),
};

/** Pick the human name out of a fetched record, across the real-backend and
 *  demo field shapes (opps: name; accounts: name; contacts: full/first+last). */
const refDisplayName = (r: RemoteRecord): string => {
  const s = (v: unknown) => (typeof v === 'string' ? v.trim() : '');
  const full = s(r.full_name) || `${s(r.first_name)} ${s(r.last_name)}`.trim();
  return (
    s(r.name) || s(r.opportunity_name) || s(r.account_name) ||
    full || s(r.contact_name) || ''
  );
};

const ResolvedRefValue = ({ kind, id }: { kind: RefKind; id: string }) => {
  const { data, isError } = useQuery({
    queryKey: ['approval-ref', kind, id],
    queryFn: () => refFetcher[kind](id),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const name = data ? refDisplayName(data) : '';
  if (name) {
    // Only the opportunity has a record page (/deals/:id); make it a link so a
    // reviewer can jump to the deal and read its status. Contacts/accounts/
    // leads are list-only, so they render as plain resolved names.
    if (kind === 'opportunity') {
      return (
        <Link
          to={`/deals/${id}`}
          title="Open this opportunity"
          className="min-w-0 flex-1 break-words font-medium text-primary hover:underline"
        >
          {name}
        </Link>
      );
    }
    return (
      <span className="min-w-0 flex-1 break-words text-foreground/90" title={id}>
        {name}
      </span>
    );
  }
  // Loading, forbidden, or unresolved → honest compact id token (never a guess).
  return (
    <span
      className="min-w-0 flex-1 break-words font-mono text-muted-foreground/70"
      title={isError ? `Could not resolve — ${id}` : id}
    >
      {shortId(id)}
    </span>
  );
};

/** Quotes have no single-get endpoint and no quote-number column — the only
 *  human identity is the per-opportunity version (+ amount/status). Resolve it
 *  via the opportunity's quote list (carried in the same payload) and show
 *  e.g. "v2 · USD 10,000 · sent" instead of the DB UUID. */
const ResolvedQuoteValue = ({ quoteId, opportunityId }: { quoteId: string; opportunityId: unknown }) => {
  const oppId = isUuid(opportunityId) ? opportunityId : undefined;
  const { data } = useQuery({
    queryKey: ['approval-quote', oppId, quoteId],
    queryFn: () => Quotes.listForOpportunity(oppId as string),
    enabled: !!oppId,
    staleTime: 5 * 60_000,
    retry: false,
  });
  const items = Array.isArray((data as { items?: RemoteRecord[] } | undefined)?.items)
    ? (data as { items: RemoteRecord[] }).items
    : [];
  const quote = items.find((q) => q.id === quoteId);
  if (quote) {
    const s = (v: unknown) => (typeof v === 'string' ? v.trim() : '');
    const version = typeof quote.version === 'number' ? `v${quote.version}` : '';
    const money = s(quote.currency) && (typeof quote.amount === 'string' || typeof quote.amount === 'number')
      ? `${s(quote.currency)} ${String(quote.amount)}`
      : '';
    const label = [version, money, s(quote.status)].filter(Boolean).join(' · ');
    if (label) {
      return (
        <span className="min-w-0 flex-1 break-words text-foreground/90" title={quoteId}>
          {label}
        </span>
      );
    }
  }
  return (
    <span className="min-w-0 flex-1 break-words font-mono text-muted-foreground/70" title={quoteId}>
      {shortId(quoteId)}
    </span>
  );
};

const BusinessApprovals = ({
  onStatsChanged, highlightId,
}: {
  onStatsChanged?: () => void;
  /** M-13 — approval-request id from a Today deep link (?open=…); the
   *  matching card scrolls into view and gets a highlight ring. */
  highlightId?: string | null;
}) => {
  const [requests, setRequests] = useState<ApprovalRequestRecord[]>([]);
  const [loading, setLoading]   = useState(true);
  const [filter, setFilter]     = useState<'all' | 'pending' | 'decided'>('pending');
  const [showSubmit, setShowSubmit] = useState(false);

  // Scroll the deep-linked card into view once the list has loaded.
  useEffect(() => {
    if (!highlightId || loading) return;
    const el = document.getElementById(`approval-request-${highlightId}`);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [highlightId, loading, requests]);

  // In-app decision modal — replaces the three native window.prompt /
  // confirm dialogs that used to leak the "localhost:8701 says" banner.
  // One `decisionModal` state covers all three actions (approve / reject /
  // cancel); the modal swaps copy + validation based on `kind`.
  type DecisionKind = 'approve' | 'reject' | 'cancel';
  // Second-click arming for the final, irreversible action. Reset on every
  // open and close: an armed dialog reopening would commit on one click.
  const [armed, setArmed] = useState(false);
  const [decisionModal, setDecisionModal] = useState<
    {
      kind: DecisionKind;
      request: ApprovalRequestRecord;
      /** Reviewer's staged draft edits (approve-with-edit); undefined = send as drafted. */
      edits?: { subject: string; body_markdown: string };
    } | null
  >(null);
  const [decisionNote, setDecisionNote] = useState('');
  const decisionGuard = useFieldGuard<'note'>();
  const [decisionSaving, setDecisionSaving] = useState(false);
  // Per-request inline errors (request id → message). Populated when an
  // approve/reject POST fails — e.g. the engine's 409 "only the deal owner
  // or a sales manager" guard, or "org email is not connected" on a
  // follow-up send. Rendered inside the intent card so failures are never
  // silent and never look like success.
  const [actionErrors, setActionErrors] = useState<Record<string, string>>({});

  const closeDecisionModal = () => {
    setDecisionModal(null);
    setDecisionNote('');
    // Disarm on close: a dialog reopened while still armed would commit an
    // irreversible send on a single click.
    setArmed(false);
  };

  // Monotonic token: rapid filter toggles used to let the SLOWER response
  // resolve last and render the wrong list under the selected tab.
  const reloadSeq = useRef(0);
  const reload = async () => {
    const seq = ++reloadSeq.current;
    setLoading(true);
    try {
      const status = filter === 'pending' ? 'pending' : undefined;
      const list = await ApprovalRequests.list({ status, limit: 100 });
      if (seq !== reloadSeq.current) return; // a newer reload superseded us
      let filtered = filter === 'decided'
        ? list.filter((r) => r.status !== 'pending')
        : list;
      // Urgency-first triage: with a handful of pending requests, order
      // barely matters — with 20+, it's the whole game. Past-SLA items
      // lead (they're already blocking work), then whatever is closest to
      // breaching next. Decided/history rows keep the backend's
      // chronological order — a log isn't a queue to triage.
      if (filter === 'pending') {
        filtered = [...filtered].sort((a, b) => {
          const aOverdue = !!a.sla_due_at && new Date(a.sla_due_at) < new Date();
          const bOverdue = !!b.sla_due_at && new Date(b.sla_due_at) < new Date();
          if (aOverdue !== bOverdue) return aOverdue ? -1 : 1;
          const aDue = a.sla_due_at ? new Date(a.sla_due_at).getTime() : Infinity;
          const bDue = b.sla_due_at ? new Date(b.sla_due_at).getTime() : Infinity;
          return aDue - bDue;
        });
      }
      setRequests(filtered);
    } catch (err) {
      if (seq !== reloadSeq.current) return;
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to load approvals')
        : 'Failed to load approvals';
      toast.error(msg);
    } finally {
      if (seq === reloadSeq.current) setLoading(false);
    }
  };
  useEffect(() => { void reload(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [filter]);

  // Row buttons open the in-app modal; the modal's "Confirm" runs the
  // actual API call. Modal state is local so each row click resets the note.
  /** Open the rendered proposal PDF. One implementation, shared by every card
   *  (rule 12) — and the same authenticated-fetch route the deal page uses,
   *  because the API takes a Bearer token and a bare link would 401. */
  const previewProposalDocument = async (quoteId: string) => {
    try {
      const resp = await Quotes.document(quoteId);
      if (!openBlobResponse(resp)) {
        toast.error('Your browser blocked the preview window — allow popups for this site.');
      }
    } catch (err) {
      toast.error(formatApiError(await unpackBlobError(err), 'Could not render the document'));
    }
  };

  const openApprove = (
    r: ApprovalRequestRecord,
    edits?: { subject: string; body_markdown: string },
  ) => { setArmed(false); setDecisionNote(''); setDecisionModal({ kind: 'approve', request: r, edits }); };
  const openReject  = (r: ApprovalRequestRecord) => { setArmed(false); setDecisionNote(''); setDecisionModal({ kind: 'reject',  request: r }); };
  const openCancel  = (r: ApprovalRequestRecord) => { setArmed(false); setDecisionNote(''); setDecisionModal({ kind: 'cancel',  request: r }); };

  const confirmDecision = async () => {
    if (!decisionModal) return;
    const { kind, request, edits } = decisionModal;
    // Both real decisions carry a rationale (2026-08-12, at the org's request
    // — approvals included). Kept in lock-step with ApprovalDecisionDialog,
    // which Today uses: the same decision must not be governed more loosely on
    // one screen than the other. `cancel` is exempt — withdrawing your own
    // request is not a judgement anyone else has to act on.
    if (kind !== 'cancel' && !decisionNote.trim()) {
      decisionGuard.block(
        'note',
        kind === 'reject'
          ? 'A reason is required — the requester needs to know what to change.'
          : 'A note is required — record the basis for approving this.',
      );
      return;
    }
    decisionGuard.clear();
    setDecisionSaving(true);
    try {
      if (kind === 'approve') {
        await ApprovalRequests.approve(
          request.id, decisionNote.trim() || undefined, edits,
        );
        // Approving an engine intent EXECUTES it server-side (the POST only
        // succeeds after execution) — say so instead of a bare "Approved".
        toast.success(
          isFollowUpEmailRequest(request)
            ? (edits ? 'Your edited email was sent' : 'Approved — follow-up email sent')
          : isCustomerSendRequest(request)
            ? (edits ? 'Your edited proposal was sent' : 'Approved — proposal sent')
          : isIntentRequest(request)      ? 'Approved — action executed'
          : 'Approved',
        );
      } else if (kind === 'reject') {
        await ApprovalRequests.reject(request.id, decisionNote.trim());
        toast.success('Rejected');
      } else {
        await ApprovalRequests.cancel(request.id);
        toast.success('Cancelled');
      }
      setActionErrors((m) => {
        if (!(request.id in m)) return m;
        const rest = { ...m };
        delete rest[request.id];
        return rest;
      });
      closeDecisionModal();
      await reload();
      onStatsChanged?.();
    } catch (err) {
      // formatApiError digs the real backend message out of the error
      // envelope — a raw 409 AxiosError.message is just "Request failed
      // with status code 409", which helps nobody.
      const msg = formatApiError(err, 'Action failed');
      setActionErrors((m) => ({ ...m, [request.id]: msg }));
      toast.error(msg);
      // Close the modal so the inline error on the card is visible; the
      // request stays pending so the user can retry once fixed.
      closeDecisionModal();
      await reload();
    } finally {
      setDecisionSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-1">
          {(['pending', 'decided', 'all'] as const).map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={`rounded-full px-3 py-1 text-xs ${filter === f ? 'bg-primary text-primary-foreground' : 'border border-input bg-background hover:bg-accent'}`}
            >
              {f === 'pending' ? 'Pending' : f === 'decided' ? 'Decided' : 'All'}
            </button>
          ))}
        </div>
        <button
          onClick={() => setShowSubmit(true)}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
        >
          + Submit request
        </button>
      </div>

      {loading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : requests.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border p-12 text-center text-sm text-muted-foreground">
          No business approvals in this view.
        </div>
      ) : (
        <div className="divide-y divide-border rounded-xl border border-border bg-card shadow-card">
          {requests.map((r) => {
            // Action Engine intents get the full 005 §6 card — approving one
            // executes the action, so the reviewer must see exactly WHAT
            // runs, WHY, the IMPACT, whose AUTHORITY it needs, the UNDO
            // story and the SLA before touching the button.
            const highlighted = highlightId === r.id;
            if (isIntentRequest(r)) {
              return (
                <div
                  key={r.id}
                  id={`approval-request-${r.id}`}
                  className={highlighted ? 'rounded-lg ring-2 ring-primary/50' : undefined}
                >
                  <IntentApprovalCard
                    request={r}
                    error={actionErrors[r.id]}
                    onApprove={(edits) => openApprove(r, edits)}
                    onReject={() => openReject(r)}
                    onPreviewDocument={previewProposalDocument}
                  />
                </div>
              );
            }
            const overdue = r.status === 'pending' && new Date(r.sla_due_at) < new Date();
            return (
              <div
                key={r.id}
                id={`approval-request-${r.id}`}
                className={`flex flex-wrap items-start justify-between gap-3 px-5 py-4 ${highlighted ? 'rounded-lg ring-2 ring-primary/50' : ''}`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-foreground">
                      {REQUEST_TYPE_LABELS[r.request_type] ?? r.request_type}
                    </span>
                    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                      r.status === 'pending' ? 'bg-warning/10 text-warning' :
                      r.status === 'approved' ? 'bg-success/10 text-success' :
                      r.status === 'rejected' ? 'bg-destructive/10 text-destructive' :
                      r.status === 'executed' ? 'bg-primary/10 text-primary' :
                      'bg-muted text-muted-foreground'
                    }`}>{r.status}</span>
                    {overdue && (
                      <span className="rounded-full bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive">
                        SLA breached
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-sm text-foreground">{r.rationale}</p>
                  <div className="mt-1 flex flex-wrap gap-3 text-xs text-muted-foreground">
                    <span>Requested {formatDateTime(r.requested_at)}</span>
                    <span>SLA {formatDateTime(r.sla_due_at)}</span>
                    <span>Requires {r.approver_role_required}+</span>
                    {r.decided_at && <span>Decided {formatDateTime(r.decided_at)}</span>}
                  </div>
                  {Object.keys(r.payload).length > 0 && (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">
                        Payload
                      </summary>
                      <pre className="mt-1 max-h-32 overflow-auto rounded bg-muted/40 p-2 text-xs">
                        {JSON.stringify(r.payload, null, 2)}
                      </pre>
                    </details>
                  )}
                  {r.decision_note && (
                    <p className="mt-2 rounded border border-border bg-muted/30 px-2 py-1 text-xs">
                      <span className="font-medium">Note:</span> {r.decision_note}
                    </p>
                  )}
                </div>
                {r.status === 'pending' && (
                  <div className="flex shrink-0 items-center gap-2">
                    <button
                      onClick={() => openApprove(r)}
                      className="rounded-md border border-primary/40 bg-primary/5 px-3 py-1.5 text-xs text-primary hover:bg-primary/10"
                    >
                      Approve
                    </button>
                    <button
                      onClick={() => openReject(r)}
                      className="rounded-md border border-destructive/40 bg-destructive/5 px-3 py-1.5 text-xs text-destructive hover:bg-destructive/10"
                    >
                      Reject
                    </button>
                    <button
                      onClick={() => openCancel(r)}
                      className="rounded-md border border-input bg-background px-3 py-1.5 text-xs hover:bg-accent"
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {showSubmit && <SubmitApprovalDialog onClose={() => setShowSubmit(false)} onSubmitted={() => { setShowSubmit(false); void reload(); onStatsChanged?.(); }} />}

      {/* Decision modal — replaces window.prompt / confirm. One dialog for
          all three actions so the styling stays consistent. */}
      <Dialog open={!!decisionModal} onOpenChange={(o) => { if (!o) closeDecisionModal(); }}>
        {/* Wider + scrollable: the optional evidence section expands to a
            dropzone and file rows that do not fit max-w-md. */}
        <DialogContent className="sm:max-w-2xl max-h-[85vh] overflow-y-auto min-w-0">
          {decisionModal && (
            <>
              <DialogHeader>
                <DialogTitle className="flex items-center gap-2">
                  {decisionModal.kind === 'approve' && (
                    <span className="rounded-full bg-success/10 px-2 py-0.5 text-xs font-medium text-success">Approve</span>
                  )}
                  {decisionModal.kind === 'reject' && (
                    <span className="rounded-full bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive">Reject</span>
                  )}
                  {decisionModal.kind === 'cancel' && (
                    <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-foreground">Cancel request</span>
                  )}
                  {displayRequestType(decisionModal.request.request_type)}
                </DialogTitle>
              </DialogHeader>

              <p className="text-sm text-muted-foreground">
                {decisionModal.kind === 'approve'
                  ? (isCustomerSendRequest(decisionModal.request)
                      ? (decisionModal.edits
                          ? 'Your edited version is what will be sent to the customer contact — immediately, and it cannot be recalled. The edit is recorded in the audit trail.'
                          : isFollowUpEmailRequest(decisionModal.request)
                            ? 'Approving sends this email to the customer contact immediately. It cannot be recalled once sent. Add an optional note for the audit trail.'
                            : 'Approving sends this proposal to the customer contact immediately. It cannot be recalled once sent. Add an optional note for the audit trail.')
                      : isIntentRequest(decisionModal.request)
                      ? 'Approving executes this action immediately via the Action Execution Engine. Add an optional note for the audit trail.'
                      : 'This will mark the request as approved and notify the requester. Add an optional note for the audit trail.')
                  : decisionModal.kind === 'reject'
                  ? (isIntentRequest(decisionModal.request)
                      ? 'This will reject the intent — nothing is sent or executed. A rationale is required so the requester knows why.'
                      : 'This will reject the request. A rationale is required so the requester knows why.')
                  : 'This will cancel the pending request. The original gated action remains denied.'}
              </p>

              {/* WHAT IS BEING SENT, first and in full (2026-08-30).
                  The modal used to open on the rationale and a note box: the
                  reviewer was asked to justify a decision about content the
                  dialog never showed them. For an irreversible customer send
                  that is the wrong order. */}
              {isCustomerSendRequest(decisionModal.request) && (() => {
                const dp = decisionModal.request.payload;
                const secs = dp.document_sections
                  && typeof dp.document_sections === 'object'
                  && !Array.isArray(dp.document_sections)
                  ? (dp.document_sections as Record<string, string>)
                  : null;
                const staged = decisionModal.edits;
                return (
                  <div className="rounded-md border border-border" data-testid="decision-preview">
                    <p className="border-b border-border bg-muted/40 px-3 py-1.5 text-xs font-medium">
                      This is what will be sent to {typeof dp.to_contact_name === 'string'
                        ? dp.to_contact_name : 'the customer contact'}
                      {staged && <span className="ml-1 font-medium text-foreground">· your edits included</span>}
                    </p>
                    <div className="max-h-72 overflow-y-auto p-3">
                      <p className="text-xs text-muted-foreground">Subject</p>
                      <p className="mb-2 text-sm font-semibold break-words">
                        {staged?.subject ?? (typeof dp.subject === 'string' ? dp.subject : '(no subject)')}
                      </p>
                      <p className="text-xs text-muted-foreground">Message</p>
                      <div className="whitespace-pre-wrap break-words text-xs leading-relaxed text-foreground/90">
                        {staged?.body_markdown ?? (typeof dp.body_markdown === 'string' ? dp.body_markdown : '')}
                      </div>
                      {secs && (
                        <>
                          <p className="mt-3 text-xs text-muted-foreground">
                            Attached document
                            {dp.attach_document === false && ' — NOT attached to this send'}
                          </p>
                          <div className="mt-1 rounded-md bg-muted/30 p-2">
                            {Object.entries(secs)
                              .filter(([, v]) => typeof v === 'string' && v.trim())
                              .map(([k, v]) => (
                                <div key={k} className="mb-2 last:mb-0">
                                  <p className="text-xs font-semibold">
                                    {DOC_SECTION_LABELS[k] ?? payloadFieldLabel(k)}
                                  </p>
                                  <p className="whitespace-pre-wrap text-xs text-foreground/90">{String(v)}</p>
                                </div>
                              ))}
                          </div>
                        </>
                      )}
                    </div>
                  </div>
                );
              })()}

              {/* The rationale, only when it ADDS something. For a customer
                  send the preview above already shows the message, the value
                  and the recipient, and the paragraph below states the
                  consequence — a third block repeating why approvals exist is
                  the filler the org asked to be rid of (2026-08-30). It stays
                  for agent-initiated intents, where the rationale is the
                  agent's own reason for proposing the action. */}
              {!isCustomerSendRequest(decisionModal.request) && decisionModal.request.rationale && (
                <div className="rounded-md border border-border bg-muted/30 p-3 text-xs">
                  <p className="font-medium text-foreground">Why this was proposed</p>
                  <p className="mt-1 text-muted-foreground">{decisionModal.request.rationale}</p>
                </div>
              )}

              {decisionModal.kind !== 'cancel' && (
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">
                    {decisionModal.kind === 'approve' ? 'Approval note *' : 'Rejection reason *'}
                  </label>
                  <textarea
                    autoFocus
                    value={decisionNote}
                    onChange={(e) => setDecisionNote(e.target.value)}
                    rows={3}
                    {...decisionGuard.mark('note')}
                    placeholder={
                      decisionModal.kind === 'approve'
                        ? 'Required — e.g. Pricing signed off in the 30 Jun QBR'
                        : 'Required — explain why this is being rejected'
                    }
                    className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                  />
                </div>
              )}

              {/* Optional supporting evidence for the DECISION — the QBR
                  deck, the signed exception, the email that justifies it.
                  Attaches to the linked record, so it survives on the deal or
                  lead rather than living only in an audit note. Never gates
                  Approve/Reject. */}
              {approvalDocAnchor(decisionModal.request) && (
                <SupportingDocuments
                  entityType={approvalDocAnchor(decisionModal.request)!.type}
                  entityId={approvalDocAnchor(decisionModal.request)!.id}
                  label="Attach supporting evidence"
                  hint="Saved to the linked record's Documents — the artefact behind this decision."
                />
              )}

              <DialogFooter className="gap-2">
                <Button variant="outline" onClick={closeDecisionModal} disabled={decisionSaving}>
                  Close
                </Button>
                {/* TWO CLICKS for anything irreversible (2026-08-30). The
                    first arms; the second commits, and says plainly what it
                    does. The note requirement already slowed a rubber stamp
                    down — this makes the last action deliberate rather than
                    the thing your cursor happened to be over. */}
                <Button
                  variant={decisionModal.kind === 'reject' ? 'destructive' : 'default'}
                  onClick={() => (armed ? confirmDecision() : setArmed(true))}
                  data-testid={armed ? 'decision-confirm' : 'decision-arm'}
                  // Only the in-flight state disables this. A missing note is
                  // refused by `confirmDecision`'s guard instead, which names
                  // the field and focuses it — a greyed-out button with a "*"
                  // beside a textarea leaves the reviewer to work it out.
                  disabled={decisionSaving}
                >
                  {decisionSaving
                    ? 'Saving…'
                    : armed
                      ? (decisionModal.kind === 'approve'
                          ? (isCustomerSendRequest(decisionModal.request)
                              ? 'Yes — send it now' : 'Yes — execute it')
                          : decisionModal.kind === 'reject' ? 'Yes — reject it'
                          : 'Yes — cancel it')
                      : decisionModal.kind === 'approve'
                        ? (isCustomerSendRequest(decisionModal.request) ? 'Approve & send'
                          : isIntentRequest(decisionModal.request) ? 'Approve & execute'
                          : 'Approve')
                      : decisionModal.kind === 'reject'  ? 'Reject'
                      : 'Cancel request'}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
};

// ─── IntentApprovalCard — Action Engine intents (005 §6 card anatomy) ────────
//
// Rich renderer for "intent.*" approval requests. Approving one EXECUTES the
// action server-side (POST /approval-requests/{id}/approve → ActionEngine.
// execute_approved), so the card spells out WHAT / WHY / IMPACT / AUTHORITY /
// UNDO / SLA before offering the buttons — no rubber-stamping a blob of JSON.
// "intent.send_follow_up_email" (Scribe's post-meeting draft) gets the full
// customer-visible treatment; other intent types get a modest generic card
// with payload summary rows. The body is rendered as plain preformatted text
// (whitespace-pre-wrap) — never dangerouslySetInnerHTML.

/**
 * A direct action on a collapsed approval row.
 *
 * Icon-only and always visible, so the common decisions can be taken without
 * expanding the item (org request 2026-08-30). `title` + `aria-label` carry the
 * word, because an icon alone is a guess for anyone who has not learnt it and
 * nothing at all for a screen reader.
 */
const IconAction = ({ icon: Icon, label, onClick, tone = 'default', testId }: {
  icon: LucideIcon;
  label: string;
  onClick: () => void;
  tone?: 'default' | 'primary' | 'danger';
  testId?: string;
}) => (
  <button
    type="button"
    title={label}
    aria-label={label}
    data-testid={testId}
    onClick={(e) => { e.stopPropagation(); onClick(); }}
    /* One accent: red for the destructive action, neutral for the rest. Four
       differently-coloured buttons in a row is decoration, and it makes the one
       that matters harder to find, not easier. */
    /* Colour ONLY on the two decisions, where it is the meaning: green =
       approve, red = reject. Everything else stays neutral so those two are the
       thing the eye lands on. */
    className={`inline-flex h-8 w-8 items-center justify-center rounded-md border transition-colors ${
      tone === 'danger'
        ? 'border-destructive/40 text-destructive hover:bg-destructive/10'
        : tone === 'primary'
          ? 'border-success/40 text-success hover:bg-success/10'
          : 'border-border text-muted-foreground hover:bg-accent hover:text-foreground'
    }`}
  >
    <Icon className="h-4 w-4" />
  </button>
);

/** One labelled fact in the card's strip: a caption over a short value. */
const Fact = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="min-w-0">
    <p className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{label}</p>
    <p className="truncate text-xs text-foreground/90" title={typeof children === 'string' ? children : undefined}>
      {children}
    </p>
  </div>
);

/** "in 22h" / "3h overdue" — a reviewer triages on how long they have, not on
 *  a timestamp they have to subtract from now. The absolute time stays on the
 *  Requested line below, so nothing is lost. */
const relativeDue = (iso: string): string => {
  const ms = new Date(iso).getTime() - Date.now();
  const abs = Math.abs(ms);
  const h = Math.round(abs / 3_600_000);
  const unit = h >= 48 ? `${Math.round(h / 24)}d` : `${h}h`;
  return ms >= 0 ? `in ${unit}` : `${unit} overdue`;
};

const CardSection = ({ label, children }: { label: string; children: ReactNode }) => (
  <div>
    <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{label}</p>
    <div className="mt-1">{children}</div>
  </div>
);

const requestStatusPill = (status: ApprovalRequestRecord['status']): string =>
  status === 'pending'  ? 'bg-warning/10 text-warning' :
  status === 'approved' ? 'bg-success/10 text-success' :
  status === 'rejected' ? 'bg-destructive/10 text-destructive' :
  status === 'executed' ? 'bg-primary/10 text-primary' :
  'bg-muted text-muted-foreground';

const IntentApprovalCard = ({
  request: r, error, onApprove, onReject, onPreviewDocument,
}: {
  request: ApprovalRequestRecord;
  /** Inline failure message from the last approve/reject attempt (e.g. the
   *  engine's 409 authority guard, or "org email is not connected"). */
  error?: string;
  /** `edits` is undefined when the reviewer sent the draft as-drafted. */
  onApprove: (edits?: { subject: string; body_markdown: string }) => void;
  onPreviewDocument?: (quoteId: string) => Promise<void> | void;
  onReject: () => void;
}) => {
  const followUp = isFollowUpEmailRequest(r);
  // Which half of a customer send is on screen. Opens on the EMAIL: it is what
  // the customer reads first.
  const [sendTab, setSendTab] = useState<'email' | 'document'>('email');
  // Customer-visible send (email OR proposal): both go to the contact on
  // approval, both are irrecoverable, both are the reviewer's words to own.
  const customerSend = isCustomerSendRequest(r);
  const overdue = r.status === 'pending' && new Date(r.sla_due_at) < new Date();
  const p = r.payload;
  const subject = typeof p.subject === 'string' ? p.subject : '';
  const body = typeof p.body_markdown === 'string' ? p.body_markdown : '';
  const citations = Array.isArray(p.citations)
    ? (p.citations as unknown[]).filter((c): c is string => typeof c === 'string')
    : [];
  const HeaderIcon = followUp ? Mail : Sparkles;
  // ALWAYS collapsed on arrival (org request 2026-08-30). A queue where the
  // pending items self-expand is the wall of text this was meant to fix — and
  // the row's own actions mean opening is a choice, not a prerequisite.
  const [open, setOpen] = useState(false);

  // ── Approve-with-edit state (005 §6) ──────────────────────────────────
  // Nobody sends an AI draft verbatim: the reviewer tunes the wording (or
  // rewrites it) and THAT is what goes out. Edits stay local until approve,
  // so closing edit mode never mutates anything server-side.
  const [editing, setEditing] = useState(false);
  const [draftSubject, setDraftSubject] = useState(subject);
  const [draftBody, setDraftBody] = useState(body);
  const edited = draftSubject !== subject || draftBody !== body;
  // Generic card: payload rows minus engine plumbing (intent_id).
  //
  // WYSIWYS — the rows must show what will ACTUALLY send, so the two editable
  // fields render the STAGED draft, not the agent's original. Reading the raw
  // payload here meant that after "Done editing" a reviewer who had just
  // reworded the proposal saw their text replaced by the original again, and
  // reasonably concluded the edit had not saved. It had — it was staged and
  // would have sent — but the card contradicted itself. Declared after the
  // draft state because it now depends on it.
  const payloadRows = Object.entries({
    ...p,
    ...(typeof p.subject === 'string' ? { subject: draftSubject } : {}),
    ...(typeof p.body_markdown === 'string' ? { body_markdown: draftBody } : {}),
  })
    .filter(([k]) => k !== 'intent_id')
    // For a customer send the preview above already renders the subject, the
    // message and the document in full — repeating them as truncated rows was
    // the same content twice, the second time worse. The remaining ids are
    // resolved into the header and the fact strip.
    .filter(([k]) => !(customerSend && [
      'subject', 'body_markdown', 'document_sections', 'document_text',
      'attach_document', 'amount', 'currency', 'to_contact_name',
      'opportunity_id', 'to_contact_id',
    ].includes(k)))
    // An empty row is noise on a card a reviewer has to read quickly. This is
    // where `document_sections: null` was reaching the screen for proposals
    // drafted before the document existed -- the send still renders the PDF
    // from the narrative, so there is nothing for the reviewer to act on.
    .filter(([, v]) => !(v === null || v === undefined || v === ''));
  // Gate on the ENGINE's editable-intent whitelist, not on "is it a follow-up
  // email" — send_proposal carries the same {subject, body_markdown} pair.
  const canEdit = isReviewerEditableRequest(r) && r.status === 'pending';
  // The $-effect 005 §6 asks IMPACT to carry. `amount`/`currency` ride on the
  // payload for a proposal send; absent for other intents, in which case the
  // fact is simply left out rather than guessed at.
  const amountLabel = (() => {
    const amt = p.amount ?? p.tcv_amount;
    const ccy = typeof p.currency === 'string' ? p.currency : null;
    if (amt === null || amt === undefined || !ccy) return null;
    const n = Number(amt);
    return Number.isFinite(n) ? `${ccy} ${n.toLocaleString()}` : null;
  })();
  // Only a proposal has a document to preview.
  const quoteId = typeof p.quote_id === 'string' && isUuid(p.quote_id) ? p.quote_id : null;
  const recipientLabel = typeof p.to_contact_name === 'string' && p.to_contact_name
    ? p.to_contact_name
    : 'the deal contact';
  // The proposal document, when the intent carries one. Absent on a follow-up
  // email and on proposals drafted before the document existed — in both cases
  // there is simply no second tab.
  const docSections =
    p.document_sections && typeof p.document_sections === 'object'
      && !Array.isArray(p.document_sections)
      && Object.values(p.document_sections as Record<string, unknown>)
        .some((v) => typeof v === 'string' && v.trim())
      ? (p.document_sections as Record<string, string>)
      : null;
  // The document as flat text. Only the AI path produces sections, so a
  // proposal the rep wrote or edited by hand has none — and this card showed
  // no document at all for it (found 2026-08-30). Either form counts.
  const docText = typeof p.document_text === 'string' && p.document_text.trim()
    ? p.document_text : null;
  const hasDocument = Boolean(docSections || docText);
  const stagedEdits = () =>
    edited && draftSubject.trim() && draftBody.trim()
      ? { subject: draftSubject.trim(), body_markdown: draftBody.trim() }
      : undefined;

  return (
    /* The whole card tints on hover, so an item reads as one clickable thing.
       The toggle target is still the header's left side — the tint is the
       affordance, not the hit area. */
    <div className="px-5 py-4 transition-colors hover:bg-muted/40">
      {/* COLLAPSIBLE (org request 2026-08-30). A queue of expanded cards means
          scrolling past six blocks of detail to reach the next item, and the
          decisions a reviewer takes most often — look at it, approve it,
          reject it — needed the item opened first. The row now carries them
          directly; expanding is for reading the full evidence. */}
      {/* `items-center`, not `items-start`: the row is two lines (title +
          summary) and the chevron was pinned to the top of them, so it read as
          misaligned against every other row element.

          TWO LEVELS of hover, because they say different things. The CARD
          tints to say "you are on this item". The HEADER tints harder to say
          "and THIS part is the collapse control" — without it the whole card
          lit up uniformly and nothing indicated which region actually toggles.

          The band bleeds to the card's padding edges (`-mx-5 -mt-4` undoing
          `px-5 py-4`, then re-applying it inside) so it reads as a header
          strip across the item rather than a box floating within it — which is
          how it looked when the tint was inset. */}
      <div
        className={`-mx-5 -mt-4 flex cursor-pointer items-center gap-3 px-5 pt-4 transition-colors hover:bg-muted ${
          // COLLAPSED the band IS the whole card, so it must bleed downward too
          // — with only `-mt-4` the card's bottom padding stayed untinted and
          // the highlight ended in a seam above the divider.
          // EXPANDED it stops above the body, which is the point: the band is
          // the collapse control, the body is not.
          open ? 'rounded-t-xl pb-2' : '-mb-4 rounded-xl pb-4'
        }`}
      >
        {/* The whole left side toggles, not just the 16px glyph — a disclosure
            you have to hit precisely is one people stop using. The chevron stays
            a real <button> so the control is still focusable and keyboard-
            operable; the surrounding area is a click convenience on top of it,
            which is why it carries no role of its own. */}
        <div
          onClick={() => setOpen((v) => !v)}
          data-testid="approval-rowtoggle"
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-3"
        >
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); setOpen((v) => !v); }}
            aria-expanded={open}
            data-testid="approval-disclosure"
            title={open ? 'Collapse' : 'Expand'}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <ChevronRight className={`h-4 w-4 shrink-0 transition-transform ${open ? 'rotate-90' : ''}`} />
          </button>
          {/* A border, not just a fill: the hover band is also `bg-muted`, so a
              fill-only badge dissolved into it and the icon appeared to float. */}
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border bg-background">
            <HeaderIcon className="h-4 w-4 text-muted-foreground" />
          </div>
          <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-foreground">
              {followUp
                ? 'Follow-up email — drafted by Scribe'
                : intentTypeLabel(r.request_type)}
            </span>
            {/* WHICH record this is about, in the header rather than four rows
                down. A reviewer with six approvals open could not tell them
                apart: every proposal read "Send proposal — agent action". */}
            {typeof p.opportunity_id === 'string' && isUuid(p.opportunity_id) && (
              /* Stops the click reaching the row toggle: this is a link to the
                 deal, and following it should not also collapse the item. */
              <span
                onClick={(e) => e.stopPropagation()}
                className="flex min-w-0 items-center gap-1 text-sm text-muted-foreground"
              >
                <span aria-hidden>·</span>
                <ResolvedRefValue kind="opportunity" id={p.opportunity_id} />
              </span>
            )}
            {/* The "agent" pill claims a governed AI action. It is honest for a
                Scribe-drafted follow-up, which an agent proposed on its own.
                It was NOT honest on a proposal: a person opened the dialog,
                chose the amount and clicked Send -- and since 2026-08-30 they
                may have typed every word of it. Overstating that is the "no
                fake AI" rule pointed at our own labels. */}
            {followUp && (
              <span
                className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs font-medium uppercase tracking-wide text-muted-foreground"
                title="Source: a governed AI agent action — proposed, approved, and audited, not a rule-of-thumb estimate"
              >
                agent
              </span>
            )}
            <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${requestStatusPill(r.status)}`}>
              {r.status}
            </span>
            {overdue && (
              <span className="rounded-full bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive">
                SLA breached
              </span>
            )}
          </div>
          {/* The one-line summary a reviewer triages on, visible while
              collapsed: who it reaches, what it is worth, how long they have. */}
          {!open && (
            <p className="mt-0.5 truncate text-xs text-muted-foreground" data-testid="approval-summary">
              {customerSend && <>To {recipientLabel}</>}
              {amountLabel && <> · {amountLabel}</>}
              {typeof p.attach_document === 'boolean' && (
                <> · {p.attach_document ? 'PDF attached' : 'no attachment'}</>
              )}
              {r.status === 'pending' && <> · due {relativeDue(r.sla_due_at)}</>}
            </p>
          )}
          </div>
        </div>

        {/* DIRECT ACTIONS, on the row itself. A reviewer working a queue takes
            the same three decisions over and over; making each one cost an
            expand first is the friction that produces rubber-stamping, not the
            friction that prevents it. The deliberation lives where it belongs —
            the decision dialog shows what will be sent, requires a note, and
            needs a second click. */}
        {r.status === 'pending' && !editing && (
          <div className="flex shrink-0 items-center gap-1.5">
            {quoteId && (
              <IconAction
                icon={Eye}
                label="Preview the document (PDF)"
                testId="approval-preview-pdf"
                onClick={() => void onPreviewDocument?.(quoteId)}
              />
            )}
            {canEdit && (
              <IconAction
                icon={Pencil}
                label={edited ? 'Continue editing' : 'Edit before sending'}
                testId="approval-edit"
                onClick={() => { setOpen(true); setEditing(true); }}
              />
            )}
            <IconAction
              icon={CheckCircle2}
              tone="primary"
              label={customerSend
                ? (edited ? 'Approve & send edits' : 'Approve & send')
                : 'Approve & execute'}
              testId="approval-approve"
              onClick={() => onApprove(stagedEdits())}
            />
            <IconAction
              icon={XCircle}
              tone="danger"
              label="Reject"
              testId="approval-reject"
              onClick={onReject}
            />
          </div>
        )}
      </div>

      {open && (
       <div className="mt-3 space-y-3">
      {customerSend && (
        /* Stated plainly rather than shouted. An amber block with bold
           uppercase on every single proposal is a banner nobody reads by the
           third one -- and it competed with the actual warning, which is that
           the send cannot be recalled. */
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          Customer-visible — this reaches the contact on approval and cannot be
          recalled.
        </p>
      )}

      <CardSection label="What">
        {/* The edit form takes precedence for ANY reviewer-editable intent, so
            a proposal gets the same amend-before-send affordance as a follow-up
            email. Below it each type keeps its own read view — a proposal still
            shows its Quote / Opportunity payload rows, which the email preview
            has no place for. */}
        {editing && canEdit ? (
            /* Approve-with-edit (005 §6). The reviewer rewrites the WORDS;
               the recipient/deal/citations stay agent-set and server-locked.
               Nobody sends a draft they couldn't fix first. */
            <div className="space-y-3">
              <div>
                {/* Label carries foreground weight: muted-xs beside a 12-row
                    textarea read as decoration and the field was missed. */}
                <label
                  htmlFor={`subj-${r.id}`}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-foreground"
                >
                  <Pencil className="h-3 w-3 text-muted-foreground" />
                  Subject
                </label>
                <Input
                  id={`subj-${r.id}`}
                  value={draftSubject}
                  onChange={(e) => setDraftSubject(e.target.value)}
                  className="mt-1 h-9 bg-card text-sm"
                  placeholder={followUp ? 'Email subject' : 'Proposal subject'}
                />
              </div>
              {/* The read-only value gets NO input chrome, deliberately.
                  A greyed box did not read as disabled: --background is 97%
                  lightness and --muted is 95%, so on a white card an input and
                  a "muted" box are the same colour to the eye. Fill cannot
                  carry this distinction in this theme, so the GRAMMAR does —
                  bordered box = you may type here, plain text = you may not. */}
              {typeof p.quote_id === 'string' && (
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                  <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                    <Lock className="h-3 w-3" />
                    Amount · from the linked quote
                  </span>
                  <span className="text-sm font-semibold text-foreground">
                    <ResolvedQuoteValue quoteId={p.quote_id} opportunityId={p.opportunity_id} />
                  </span>
                  <span className="text-xs italic text-muted-foreground">read-only</span>
                  {/* The "how do I change it then?" answer lives ON the field it
                      applies to, rather than as a standing banner under the
                      form. Focusable so it is reachable by keyboard, and the
                      same text is the accessible name for screen readers. */}
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <button
                        type="button"
                        aria-label={QUOTE_EDIT_HINT}
                        className="inline-flex items-center rounded-full text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <Info className="h-3.5 w-3.5" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="top" className="max-w-xs text-xs">
                      {QUOTE_EDIT_HINT}
                    </TooltipContent>
                  </Tooltip>
                </div>
              )}
              <div>
                <label
                  htmlFor={`body-${r.id}`}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold text-foreground"
                >
                  <Pencil className="h-3 w-3 text-muted-foreground" />
                  Message <span className="font-normal text-muted-foreground">· markdown supported</span>
                </label>
                <Textarea
                  id={`body-${r.id}`}
                  value={draftBody}
                  onChange={(e) => setDraftBody(e.target.value)}
                  rows={8}
                  className="mt-1 max-h-[24rem] resize-y bg-card text-xs leading-relaxed"
                  placeholder={followUp
                    ? 'Write the email the customer should receive'
                    : 'Write the proposal the customer should receive'}
                />
              </div>
              <p className="text-xs text-muted-foreground">
                Sending to <span className="font-medium text-foreground">{recipientLabel}</span> —
                the recipient and the linked deal can't be changed here.
              </p>
              {/* The engine accepts ONLY subject + body_markdown. A proposal's
                  money lives on the Quote record (its own version chain in
                  QuoteService), so retyping an amount in these words changes
                  the prose and NOT the commercial record — and would send the
                  customer a number that contradicts the quote. Say so at the
                  point of the mistake. */}
            </div>
        ) : customerSend ? (
          <>
            {/* WYSIWYS — the preview always shows what will actually send,
                i.e. the staged edit once the reviewer has made one.
                Gated on customerSend, not followUp (2026-08-30): a PROPOSAL is
                a customer send too, and it was falling through to the generic
                payload rows, where the message was cut at 120 characters and
                the document arrived as a JSON blob. */}
            {hasDocument && (
              <div className="mb-2 flex gap-1 rounded-lg border border-border bg-muted/30 p-1">
                {([['email', 'Covering email'], ['document', 'Document']] as const)
                  .map(([t, label]) => (
                    <button
                      key={t}
                      type="button"
                      role="tab"
                      aria-selected={sendTab === t}
                      data-testid={`approval-tab-${t}`}
                      onClick={() => setSendTab(t)}
                      className={`flex-1 rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                        sendTab === t
                          ? 'bg-background text-primary shadow-sm ring-1 ring-primary/40'
                          : 'text-muted-foreground hover:bg-background/60'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
              </div>
            )}
            {hasDocument && sendTab === 'document' ? (
              <div
                data-testid="approval-document"
                className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-md border border-border bg-muted/30 p-3 text-xs leading-relaxed break-words text-foreground/90"
              >
                {docSections
                  ? Object.entries(docSections)
                      .filter(([, v]) => typeof v === 'string' && v.trim())
                      .map(([k, v]) => (
                        <div key={k} className="mb-2 last:mb-0">
                          <p className="font-semibold text-foreground">
                            {DOC_SECTION_LABELS[k] ?? payloadFieldLabel(k)}
                          </p>
                          <p className="whitespace-pre-wrap">{String(v)}</p>
                        </div>
                      ))
                  : docText}
              </div>
            ) : (
              <>
                <p className="text-sm font-semibold break-words">
                  {draftSubject || '(no subject)'}
                </p>
                <div className="mt-1.5 max-h-64 overflow-y-auto rounded-md border border-border bg-muted/30 p-3 text-xs leading-relaxed break-words text-foreground/90">
                  {draftBody ? <Markdown text={draftBody} /> : '(empty draft body)'}
                </div>
              </>
            )}
            {edited && (
              <p className="mt-1.5 text-xs font-medium text-foreground">
                Your edits are staged — “Approve &amp; send edits” sends this version.
              </p>
            )}
          </>
        ) : payloadRows.length > 0 ? (
          <div className="divide-y divide-border/60 rounded-md border border-border bg-muted/30">
            {payloadRows.map(([k, v]) => {
              const refKind = isUuid(v) ? FIELD_REF_KIND[k] : undefined;
              return (
                <div key={k} className="flex items-start gap-3 px-3 py-1.5 text-xs">
                  <span className="w-36 shrink-0 break-words font-medium text-muted-foreground">
                    {payloadFieldLabel(k)}
                  </span>
                  {refKind ? (
                    <ResolvedRefValue kind={refKind} id={v as string} />
                  ) : isUuid(v) && k === 'quote_id' ? (
                    <ResolvedQuoteValue quoteId={v} opportunityId={p.opportunity_id} />
                  ) : isUuid(v) ? (
                    <span
                      className="min-w-0 flex-1 break-words font-mono text-muted-foreground/70"
                      title={v}
                    >
                      {shortId(v)}
                    </span>
                  ) : (
                    <span className="min-w-0 flex-1 break-words font-mono text-foreground/90">
                      {payloadValuePreview(v)}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">No payload details.</p>
        )}
      </CardSection>

      <CardSection label="Why">
        {/* 005 §6 asks WHY for "initiator + evidence citations" — WHO wanted
            this and what backs it. It was rendering a policy sentence that is
            the same on every approval; the reviewer learns nothing from the
            hundredth reading. One clamped line, then the citations, which are
            the part that actually differs between two approvals. */}
        {r.rationale ? (
          <p className="line-clamp-2 whitespace-pre-wrap break-words text-xs leading-relaxed text-foreground/90"
             title={r.rationale}>
            {r.rationale}
          </p>
        ) : (
          <p className="text-xs text-muted-foreground">No rationale provided.</p>
        )}
        {citations.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {citations.map((c) => (
              <CitationChip key={c} cite={c} />
            ))}
          </div>
        )}
      </CardSection>

      {/* IMPACT / AUTHORITY / UNDO / SLA as a FACT STRIP, not four paragraphs.
          005 §6 requires all four, and it asks each for a specific fact —
          IMPACT is "what executes, who sees it, $-effect, blast-radius",
          AUTHORITY is "a policy line", UNDO is "window + how". What was here
          was four sentences of boilerplate, identical on every proposal: long
          to read and carrying nothing a reviewer could decide on. The labels
          stay (the spec is the spec); what changes is that each now says the
          thing about THIS approval. */}
      <div
        data-testid="approval-facts"
        className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-md border border-border bg-muted/20 px-3 py-2 sm:grid-cols-4"
      >
        <Fact label="Impact">
          {customerSend ? (
            <>
              Reaches <span className="font-medium text-foreground">{recipientLabel}</span>
              {amountLabel && <> · <span className="font-medium text-foreground">{amountLabel}</span></>}
              {typeof p.attach_document === 'boolean' && (
                <> · {p.attach_document ? 'PDF attached' : 'no attachment'}</>
              )}
            </>
          ) : 'Executes on approval'}
        </Fact>
        <Fact label="Authority">
          {customerSend ? 'L1 — customer-visible floor' : `${r.approver_role_required}+`}
        </Fact>
        <Fact label="Undo">
          {customerSend
            ? <span className="font-medium text-destructive">Not recallable</span>
            : 'Audited; undo by action type'}
        </Fact>
        <Fact label="Due">
          <span className={overdue ? 'font-medium text-destructive' : undefined}>
            {relativeDue(r.sla_due_at)}
          </span>
        </Fact>
      </div>

      <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
        <span title={r.requested_at}>Requested {formatDateTime(r.requested_at)}</span>
        {r.decided_at && <span>Decided {formatDateTime(r.decided_at)}</span>}
        {r.executed_at && <span>Executed {formatDateTime(r.executed_at)}</span>}
      </div>

      {r.decision_note && (
        <p className="rounded border border-border bg-muted/30 px-2 py-1 text-xs">
          <span className="font-medium">Note:</span> {r.decision_note}
        </p>
      )}

      {/* Inline failure — the approve POST executes the send server-side, so
          any error here means the action did NOT happen. Shown on the card
          (not just a transient toast) and left in place until a retry
          succeeds. */}
      {/* end of the collapsible body */}
      {error && (
        <div role="alert" className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
          <p className="text-xs leading-relaxed text-destructive">{error}</p>
        </div>
      )}

      {/* The rows above already render the staged draft (WYSIWYS), so this
          confirms the edit is held rather than lost. The email preview states
          the same thing inline, hence !followUp. */}
      {edited && !editing && !followUp && (
        <p className="text-xs font-medium text-foreground">
          Your edits are staged and shown above — “Approve &amp; send edits”
          sends this version. Nothing has been sent yet.
        </p>
      )}

      {r.status === 'pending' && editing && (
        <div className="flex flex-wrap items-center gap-2">
          {/* Edit mode only. The approve / reject / preview / edit actions live
              on the row header now, always reachable without expanding. */}
          <button
            onClick={() => setEditing(false)}
            disabled={!draftSubject.trim() || !draftBody.trim()}
            className="rounded-md border border-primary/40 bg-primary/5 px-3 py-1.5 text-xs font-medium text-primary hover:bg-primary/10 disabled:opacity-40"
          >
            Done editing
          </button>
          <button
            onClick={() => { setDraftSubject(subject); setDraftBody(body); setEditing(false); }}
            className="rounded-md border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-accent"
          >
            Discard edits
          </button>
        </div>
      )}
       </div>
      )}
    </div>
  );
};

const SubmitApprovalDialog = ({
  onClose, onSubmitted,
}: { onClose: () => void; onSubmitted: () => void }) => {
  const [requestType, setRequestType] = useState('opportunity.downsize');
  const [rationale, setRationale]     = useState('');
  const requestGuard = useFieldGuard<'rationale' | 'payload'>();
  const [approverRole, setApproverRole] = useState('sales_manager');
  const [payloadJson, setPayloadJson] = useState('{}');
  const [submitting, setSubmitting]   = useState(false);

  const handleSubmit = async () => {
    if (!rationale.trim()) {
      requestGuard.block('rationale', 'Rationale is required.');
      return;
    }
    let payload: Record<string, unknown> = {};
    try {
      payload = JSON.parse(payloadJson || '{}');
    } catch {
      requestGuard.block('payload', 'Payload must be valid JSON.');
      return;
    }
    requestGuard.clear();
    setSubmitting(true);
    try {
      await ApprovalRequests.submit({
        request_type: requestType,
        entity_type: requestType.split('.')[0] + 's',  // crude default
        rationale: rationale.trim(),
        approver_role_required: approverRole,
        payload,
      });
      toast.success('Request submitted');
      onSubmitted();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Submit failed')
        : 'Submit failed';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-w-md gap-0 rounded-2xl sm:rounded-2xl border-border bg-card shadow-2xl">
        <DialogTitle className="text-lg font-bold">Submit approval request</DialogTitle>
        <p className="mt-1 text-xs text-muted-foreground">
          Use this when a gated action requires sign-off from a higher role.
        </p>
        <div className="mt-4 space-y-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Request type</label>
            <select
              value={requestType}
              onChange={(e) => setRequestType(e.target.value)}
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              {Object.entries(REQUEST_TYPE_LABELS).map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Approver role required</label>
            <select
              value={approverRole}
              onChange={(e) => setApproverRole(e.target.value)}
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="sales_manager">Sales Manager</option>
              <option value="exec">Executive</option>
              <option value="org_admin">Org Admin</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Rationale *</label>
            <textarea
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              rows={3}
              {...requestGuard.mark('rationale')}
              className={cn('w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                            requestGuard.bad('rationale'))}
              placeholder="Why is this exception needed?"
            />
            <FieldError guard={requestGuard} field="rationale" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Payload (JSON, optional)</label>
            <textarea
              value={payloadJson}
              onChange={(e) => setPayloadJson(e.target.value)}
              rows={3}
              {...requestGuard.mark('payload')}
              className={cn('w-full rounded-md border border-input bg-background px-3 py-2 font-mono text-xs outline-none focus:ring-2 focus:ring-ring',
                            requestGuard.bad('payload'))}
              placeholder='{"new_tcv": 100000}'
            />
            <FieldError guard={requestGuard} field="payload" />
          </div>
        </div>
        <div className="mt-5 flex items-center justify-end gap-2">
          <button onClick={onClose} className="rounded-md border border-input bg-background px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={handleSubmit} disabled={submitting} className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-40">
            {submitting ? 'Submitting…' : 'Submit'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default Approvals;
