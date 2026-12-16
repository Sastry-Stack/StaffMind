/**
 * Today — the seller's front door (MISSION-005, 005 §4).
 *
 * Quiet and focused, NOT a dashboard: a single ranked queue of the things
 * that genuinely need this person, composed server-side from real work
 * products (engine approvals, Deal Coach worries, Scribe commitments,
 * executed intents, the notification stream). The 10-second rule per card:
 * what → why now → one action. Ranking is deterministic and explainable —
 * every card can show its priority.why and the three components.
 *
 * Honest states: skeleton while loading, error + Retry when down, and a
 * calm empty state when nothing needs the user. Dismiss/snooze is
 * optimistic with rollback (same pattern as NotificationCenter mark-read).
 * Refresh is manual + on window focus — event-driven, no polling loops.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import {
  Sun, RefreshCcw, MoreHorizontal, ChevronDown, ChevronRight, ShieldCheck,
  AlertTriangle, CalendarClock, CheckCircle2, Bell, ArrowRight, Scale,
  TrendingUp, Plus, Inbox, RefreshCw, HeartPulse, ClipboardCheck, BadgeCheck, Newspaper,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { formatApiError } from '@/lib/api/formatError';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Today as TodayApi,
  Activities as ActivitiesApi,
  ApprovalRequests,
  type TodayDismissReason,
  type TodayItem,
  type TodayItemType,
  type TodayQueueResponse,
} from '@/lib/api/endpoints';
import { Button } from '@/components/ui/button';
import { PageHeader, EvidencePill, EmptyState } from '@/components/enterprise';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { EvidenceChips } from '@/components/shared/EvidenceChips';
import { ApprovalDecisionDialog, type DecisionKind } from '@/components/shared/ApprovalDecisionDialog';
import { OPEN_NOTIFICATION_CENTER_EVENT } from '@/components/layout/NotificationCenter';
import { MeetingCaptureModal } from '@/components/meetings/MeetingCaptureModal';
import { StaffMindDock } from '@/components/staffmind/StaffMindDock';
import { TodayRail } from '@/components/today/TodayRail';
import useDocumentTitle from '@/hooks/useDocumentTitle';

// ─── Presentation maps ───────────────────────────────────────────────────────

const typeConfig: Record<TodayItemType, { icon: LucideIcon; label: string; chip: string }> = {
  approval:     { icon: ShieldCheck,   label: 'Approval',     chip: 'bg-primary/10 text-primary' },
  coach_risk:   { icon: AlertTriangle, label: 'Deal risk',    chip: 'bg-warning/10 text-warning' },
  commitment:   { icon: CalendarClock, label: 'Commitment',   chip: 'bg-info/10 text-info' },
  ai_completed: { icon: CheckCircle2,  label: 'AI completed', chip: 'bg-success/10 text-success' },
  what_changed: { icon: Bell,          label: 'What changed', chip: 'bg-muted text-muted-foreground' },
  // MISSION-006 — the Revenue Controller's portfolio insights (leadership).
  revenue_insight: { icon: TrendingUp, label: 'Revenue', chip: 'bg-destructive/10 text-destructive' },
  // L0 recommendation — qualified lead awaiting the human convert decision.
  lead_conversion: { icon: Inbox, label: 'Convert?', chip: 'bg-primary/10 text-primary' },
  // MVP-4 — the owner's own customers needing attention (self-scoped).
  customer_renewal: { icon: RefreshCw,  label: 'Renewal', chip: 'bg-info/10 text-info' },
  customer_health:  { icon: HeartPulse, label: 'Customer health', chip: 'bg-warning/10 text-warning' },
  // Marketing's own gate on the lead — lives on the Lead entity, never the
  // Action Engine, so Today is the only queue that surfaces it.
  mql_review: { icon: ClipboardCheck, label: 'MQL review', chip: 'bg-primary/10 text-primary' },
  // Sales's own gate, once MQL has cleared — same reasoning, different role.
  sql_review: { icon: BadgeCheck, label: 'SQL review', chip: 'bg-success/10 text-success' },
  // Material news on the company of the viewer's own open lead or deal.
  research_news: { icon: Newspaper, label: 'News', chip: 'bg-info/10 text-info' },
};

// Which employee produced the item — AIInsightStrip source-pill treatment,
// held at text-xs (≥12px per 005 §10).
const SOURCE_LABELS: Record<string, string> = {
  action_engine: 'action engine',
  deal_coach: 'deal coach',
  scribe: 'scribe',
  platform: 'platform',
  agt_03: 'AGT-03 MQL scoring',
  researcher: 'Researcher',
};
const sourceLabel = (s: string) => SOURCE_LABELS[s] ?? s.replace(/_/g, ' ');

// Humanize the server's "…in NNNh" phrasing — hours past a couple of days
// read as robotic ("139h"). Convert to days so due dates are legible.
const prettyDuration = (s: string): string =>
  s.replace(/\bin (\d+)h\b/g, (_m, h) => {
    const hours = Number(h);
    if (hours < 24) return `in ${hours}h`;
    const days = Math.round(hours / 24);
    return `in ~${days} day${days === 1 ? '' : 's'}`;
  });

// ─── Per-card action wiring ──────────────────────────────────────────────────
// One primary action per card, mapped from action.kind. review_audit renders
// an inline expander instead of navigating — no audit page exists yet, and we
// don't ship dead ends.

const actionLabel: Record<TodayItem['action']['kind'], string> = {
  open_approval: 'Review approval',
  open_deal: 'Open deal',
  open_task: 'Open tasks',
  review_audit: 'Review audit',
  open_notifications: 'Open updates',
  open_revenue: 'Open Revenue Attainment',
  open_lead: 'Open lead',
  open_customer: 'Open customer',
  open_brief: 'Open the brief',
};

// ─── Evidence chips ──────────────────────────────────────────────────────────


// ─── Dismiss / snooze overflow menu ─────────────────────────────────────────

const DismissMenu = ({
  onDismiss,
}: {
  onDismiss: (reason: TodayDismissReason, snoozeHours?: number) => void;
}) => (
  <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <button
        aria-label="Dismiss or snooze"
        className="shrink-0 rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
      >
        <MoreHorizontal className="h-4 w-4" />
      </button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" className="w-44">
      <DropdownMenuLabel className="text-xs font-medium text-muted-foreground">
        Clear from Today
      </DropdownMenuLabel>
      <DropdownMenuItem onClick={() => onDismiss('done_elsewhere')}>Done elsewhere</DropdownMenuItem>
      <DropdownMenuItem onClick={() => onDismiss('not_relevant')}>Not relevant</DropdownMenuItem>
      <DropdownMenuItem onClick={() => onDismiss('wrong')}>Wrong</DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem onClick={() => onDismiss('snooze', 24)}>Snooze 24h</DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
);

// ─── The card ────────────────────────────────────────────────────────────────

const TodayCard = ({
  item,
  emphasized,
  onDismiss,
  onComplete,
  onDecide,
}: {
  item: TodayItem;
  /** Top-of-queue treatment — the one thing to look at first. */
  emphasized: boolean;
  onDismiss: (item: TodayItem, reason: TodayDismissReason, snoozeHours?: number) => void;
  /** Complete a commitment task inline (open_task cards only). */
  onComplete?: (item: TodayItem) => void;
  onDecide?: (item: TodayItem, decision: 'approve' | 'reject') => void;
}) => {
  const navigate = useNavigate();
  const [showWhy, setShowWhy] = useState(false);
  const [showAudit, setShowAudit] = useState(false);
  const cfg = typeConfig[item.type] ?? typeConfig.what_changed;
  const Icon = cfg.icon;

  const runAction = () => {
    switch (item.action.kind) {
      case 'open_approval':
        // M-13 — deep link straight to the approval card, never a dead-end
        // at the list page (Approvals.tsx consumes ?open=).
        navigate(item.action.approval_id
          ? `/approvals?open=${item.action.approval_id}`
          : '/approvals');
        break;
      case 'open_deal':
        if (item.action.opportunity_id) navigate(`/deals/${item.action.opportunity_id}`);
        break;
      case 'open_task':
        // Tasks live on the Activities surface; no per-task deep link exists yet.
        navigate('/activities');
        break;
      case 'open_lead':
        // Deep-link to the lead's grand page — the human converts there.
        if (item.action.lead_id) navigate(`/leads?lead_id=${item.action.lead_id}`);
        break;
      case 'open_customer':
        // Deep-link to the account's workspace panel (Accounts consumes ?account_id=).
        if (item.action.account_id) navigate(`/accounts?account_id=${item.action.account_id}`);
        break;
      case 'open_brief':
        // The record's brief; opening it marks the news seen, so the card goes.
        if (item.action.brief_kind && item.action.record_id) {
          navigate(`/brief/${item.action.brief_kind}/${item.action.record_id}`);
        }
        break;
      case 'review_audit':
        setShowAudit((v) => !v);
        break;
      case 'open_notifications':
        window.dispatchEvent(new Event(OPEN_NOTIFICATION_CENTER_EVENT));
        break;
      case 'open_revenue':
        navigate('/revenue-attainment');
        break;
    }
  };

  return (
    <div
      className={`rounded-xl border bg-card ${emphasized ? 'border-primary/30 p-5 shadow-md ring-1 ring-primary/10' : 'border-border p-4 shadow-card'} ${
        item.pinned ? 'border-l-2 border-l-amber-500/80' : ''
      }`}
      data-testid="today-card"
    >
      {/* Row 1 — what: type + source + pinned flag, overflow menu */}
      <div className="flex items-start gap-3">
        <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${cfg.chip}`}>
          <Icon className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${cfg.chip}`}>{cfg.label}</span>
            <EvidencePill
              source={item.source_employee === 'platform' ? 'field' : 'agent'}
              label={sourceLabel(item.source_employee)}
            />
            {item.pinned && (
              <span className="text-xs font-medium text-amber-600 dark:text-amber-400">
                needs judgment now
              </span>
            )}
          </div>
          <h3 className={`mt-1.5 leading-snug ${emphasized ? 'text-base font-semibold' : 'text-sm font-semibold'}`}>
            {item.title}
          </h3>
          {/* why now — the one-line justification */}
          <p className="mt-0.5 text-sm text-foreground/80">{prettyDuration(item.why_now)}</p>
          {item.detail && <p className="mt-1 text-sm text-muted-foreground">{item.detail}</p>}
        </div>
        <DismissMenu onDismiss={(reason, hours) => onDismiss(item, reason, hours)} />
      </div>

      {/* Row 2 — evidence + ranking explainer (meta, left-aligned with the
          content column). Actions get their OWN row below so the footer never
          zigzags between inline and wrapped layouts (user-flagged alignment). */}
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2 pl-11">
        <EvidenceChips refs={item.evidence_refs} />
        <button
          onClick={() => setShowWhy((v) => !v)}
          className="inline-flex items-center gap-1 text-xs text-muted-foreground underline-offset-2 transition-colors hover:text-foreground hover:underline"
        >
          <Scale className="h-3.5 w-3.5" /> Why this ranking?
        </button>
      </div>

      {/* Row 3 — actions, always right-aligned on their own line. */}
      <div className="mt-2.5 pl-11">
        <div className="flex flex-wrap items-center justify-end gap-2">
          {/* Action colour = meaning, not decoration: green = go (approve/
              done), red = stop (decline), and the ONE filled blue button is the
              primary "open/act" CTA — consistent on every card (emphasis of the
              top item lives in the card ring, not the button). */}
          {item.action.kind === 'open_task' && item.action.task_id && onComplete && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => onComplete(item)}
              className="text-success"
            >
              <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" /> Done
            </Button>
          )}
          {item.action.kind === 'open_approval' && item.action.approval_id && onDecide && (
            <>
              <Button
                size="sm"
                variant="outline"
                onClick={() => onDecide(item, 'approve')}
                className="text-success"
              >
                <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" /> Approve
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => onDecide(item, 'reject')}
                className="text-destructive"
              >
                Decline
              </Button>
            </>
          )}
          <Button size="sm" variant="default" onClick={runAction}>
            {actionLabel[item.action.kind]} <ArrowRight className="ml-1.5 h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {/* Ranking explainer — priority.why + the three components, verbatim
          from the deterministic backend rules. Nothing on Today is unexplained. */}
      {showWhy && (
        <div className="mt-3 rounded-lg border border-border bg-muted/30 p-3 text-xs text-muted-foreground sm:ml-11">
          <p>{item.priority.why}</p>
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 tabular-nums">
            <span>urgency <strong className="font-semibold text-foreground">{item.priority.components.urgency.toFixed(2)}</strong></span>
            <span>revenue <strong className="font-semibold text-foreground">{item.priority.components.revenue.toFixed(2)}</strong></span>
            <span>evidence <strong className="font-semibold text-foreground">{item.priority.components.evidence.toFixed(2)}</strong></span>
            <span>score <strong className="font-semibold text-foreground">{item.priority.score.toFixed(3)}</strong></span>
          </div>
        </div>
      )}

      {/* Inline audit record for review_audit — honest: no audit page exists
          yet, so the intent id + evidence refs render right here. */}
      {showAudit && item.action.kind === 'review_audit' && (
        <div className="mt-3 rounded-lg border border-border bg-muted/30 p-3 text-xs sm:ml-11">
          <p className="font-semibold text-foreground">Audit record — governed action trail</p>
          <p className="mt-1 break-all font-mono text-muted-foreground">Action ID: {item.action.intent_id ?? '—'}</p>
          {item.evidence_refs.length > 0 && (
            <p className="mt-1 break-all font-mono text-muted-foreground">
              Evidence: {item.evidence_refs.join(', ')}
            </p>
          )}
          <p className="mt-2 text-muted-foreground">
            A full audit view is coming soon — these are the underlying references.{' '}
            <Link to="/ai-assistant" className="text-primary underline-offset-2 hover:underline">Ask StaffMind</Link>{' '}
            can walk the full decision trail.
          </p>
        </div>
      )}
    </div>
  );
};

// Compact row for the collapsed "More" section — same data, less ceremony.
const TodayCompactRow = ({
  item,
  onDismiss,
  onComplete,
  onDecide,
}: {
  item: TodayItem;
  onDismiss: (item: TodayItem, reason: TodayDismissReason, snoozeHours?: number) => void;
  onComplete?: (item: TodayItem) => void;
  onDecide?: (item: TodayItem, decision: 'approve' | 'reject') => void;
}) => {
  const navigate = useNavigate();
  const cfg = typeConfig[item.type] ?? typeConfig.what_changed;
  const Icon = cfg.icon;
  const runAction = () => {
    switch (item.action.kind) {
      // M-13 — deep link straight to the approval card (?open= consumed by Approvals.tsx).
      case 'open_approval': navigate(item.action.approval_id ? `/approvals?open=${item.action.approval_id}` : '/approvals'); break;
      case 'open_deal': if (item.action.opportunity_id) navigate(`/deals/${item.action.opportunity_id}`); break;
      case 'open_task': navigate('/activities'); break;
      case 'open_lead': if (item.action.lead_id) navigate(`/leads?lead_id=${item.action.lead_id}`); break;
      case 'open_customer': if (item.action.account_id) navigate(`/accounts?account_id=${item.action.account_id}`); break;
      case 'open_notifications': window.dispatchEvent(new Event(OPEN_NOTIFICATION_CENTER_EVENT)); break;
      case 'open_revenue': navigate('/revenue-attainment'); break;
      case 'open_brief':
        if (item.action.brief_kind && item.action.record_id) navigate(`/brief/${item.action.brief_kind}/${item.action.record_id}`);
        break;
      case 'review_audit': break; // compact rows have no expander — handled below
    }
  };
  return (
    <div
      className={`flex items-center gap-3 rounded-lg border border-border bg-card px-3 py-2 ${
        item.pinned ? 'border-l-2 border-l-amber-500/80' : ''
      }`}
      data-testid="today-compact-row"
    >
      <div className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md ${cfg.chip}`}>
        <Icon className="h-3.5 w-3.5" />
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-medium">{item.title}</p>
        <p className="truncate text-xs text-muted-foreground">{prettyDuration(item.why_now)}</p>
      </div>
      {item.action.kind === 'review_audit' ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="shrink-0 font-mono text-xs text-muted-foreground">
              intent: {(item.action.intent_id ?? '—').slice(0, 8)}…
            </span>
          </TooltipTrigger>
          <TooltipContent>
            <span className="font-mono text-xs">
              intent: {item.action.intent_id ?? '—'} · evidence: {item.evidence_refs.join(', ') || '—'}
            </span>
          </TooltipContent>
        </Tooltip>
      ) : (
        <div className="flex shrink-0 items-center gap-1">
          {item.action.kind === 'open_task' && item.action.task_id && onComplete && (
            <Button
              size="sm"
              variant="ghost"
              className="text-primary"
              onClick={() => onComplete(item)}
            >
              <CheckCircle2 className="mr-1 h-3.5 w-3.5" /> Done
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={runAction}>
            {actionLabel[item.action.kind]}
          </Button>
        </div>
      )}
      <DismissMenu onDismiss={(reason, hours) => onDismiss(item, reason, hours)} />
    </div>
  );
};

// ─── The page ────────────────────────────────────────────────────────────────

const Today = () => {
  useDocumentTitle('Today');
  const state = useRemoteData<TodayQueueResponse>(
    ['today', 'queue'],
    TodayApi.queue,
    // The envelope always has as_of/dismissed_count; "empty" here means no
    // items, which we render ourselves as the calm nothing-needs-you state.
    { isEmpty: () => false },
  );

  // Manual refresh + refetch on window focus. Event-driven only — no
  // polling intervals. Ref keeps the mount-once listener on the live retry.
  const retryRef = useRef(state.retry);
  retryRef.current = state.retry;
  useEffect(() => {
    const onFocus = () => retryRef.current();
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, []);

  // Optimistic dismiss with rollback (NotificationCenter mark-read pattern):
  // hide locally, POST, un-hide + toast on failure.
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const [moreOpen, setMoreOpen] = useState(false);
  const [showCapture, setShowCapture] = useState(false);
  // The approval card's Approve / Decline open this rather than deciding —
  // the confirm step is what stops a queue from becoming a rubber stamp.
  const [decision, setDecision] = useState<
    { item: TodayItem; kind: 'approve' | 'reject' } | null
  >(null);
  // Type filter — lets the user focus the queue on one kind of work (mirrors
  // the pipeline filter strip). 'all' = the full ranked queue.
  const [typeFilter, setTypeFilter] = useState<'all' | TodayItemType>('all');

  const dismiss = async (item: TodayItem, reason: TodayDismissReason, snoozeHours?: number) => {
    setHidden((prev) => new Set(prev).add(item.fingerprint));
    try {
      await TodayApi.dismiss({
        fingerprint: item.fingerprint,
        reason,
        ...(reason === 'snooze' ? { snooze_hours: snoozeHours ?? 24 } : {}),
      });
      toast.success(reason === 'snooze' ? 'Snoozed for 24 hours' : 'Cleared from Today', {
        description: item.title,
      });
    } catch {
      setHidden((prev) => {
        const next = new Set(prev);
        next.delete(item.fingerprint);
        return next;
      });
      toast.error("Couldn't dismiss — the item is back in your queue");
    }
  };

  // Governance from the queue WITHOUT the page-hop to /approvals (see it →
  // decide it), but never in one click. Approving here executes server-side —
  // for a customer send that means a real email leaves the building — so the
  // card's buttons OPEN the shared decision dialog and the decision is made
  // there, with its reason. Declining used to post the literal string
  // "Declined from Today", which told whoever prepared the work nothing at all.
  const askDecision = (item: TodayItem, kind: 'approve' | 'reject') => {
    if (!item.action.approval_id) return;
    setDecision({ item, kind });
  };

  // Same optimistic pattern as completeTask; approve rides the existing
  // approve→execute chain server-side. Throws on failure so the dialog stays
  // open with the reviewer's typed rationale intact.
  const decideApproval = async (item: TodayItem, kind: 'approve' | 'reject', note: string) => {
    const approvalId = item.action.approval_id;
    if (!approvalId) return;
    setHidden((prev) => new Set(prev).add(item.fingerprint));
    try {
      if (kind === 'approve') {
        // The dialog guarantees a non-blank note now, so this always carries a
        // rationale into the ledger — no `undefined` fallback to fall back to.
        await ApprovalRequests.approve(approvalId, note);
        toast.success('Approved — executing', { description: item.title });
      } else {
        await ApprovalRequests.reject(approvalId, note);
        toast.success('Declined', { description: item.title });
      }
      state.retry();
    } catch (err) {
      setHidden((prev) => {
        const next = new Set(prev);
        next.delete(item.fingerprint);
        return next;
      });
      toast.error(formatApiError(err, "Couldn't decide this approval"));
      throw err;
    }
  };

  // Complete a commitment task inline (open_task cards). Optimistic hide;
  // refetch to resync the queue and any downstream counts.
  const completeTask = async (item: TodayItem) => {
    const taskId = item.action.task_id;
    if (!taskId) return;
    setHidden((prev) => new Set(prev).add(item.fingerprint));
    try {
      await ActivitiesApi.completeActionItem(taskId);
      toast.success('Task completed', { description: item.detail || item.title });
      state.retry();
    } catch {
      setHidden((prev) => {
        const next = new Set(prev);
        next.delete(item.fingerprint);
        return next;
      });
      toast.error("Couldn't complete the task — it's back in your queue");
    }
  };

  const data = state.status === 'ok' || state.status === 'partial' ? state.data : null;
  const { primary, more, hiddenCount } = useMemo(() => {
    if (!data) return { primary: [] as TodayItem[], more: [] as TodayItem[], hiddenCount: 0 };
    const p = data.primary.filter((i) => !hidden.has(i.fingerprint));
    const m = data.more.filter((i) => !hidden.has(i.fingerprint));
    // Locally-hidden items still present in the payload + server-side actives.
    const local = [...data.primary, ...data.more].filter((i) => hidden.has(i.fingerprint)).length;
    return { primary: p, more: m, hiddenCount: data.dismissed_count + local };
  }, [data, hidden]);

  // Type-filter chip definitions + counts over the full visible queue.
  const { typeCounts, primaryF, moreF } = useMemo(() => {
    const all = [...primary, ...more];
    const counts: Record<string, number> = {};
    for (const it of all) counts[it.type] = (counts[it.type] ?? 0) + 1;
    const keep = (i: TodayItem) => typeFilter === 'all' || i.type === typeFilter;
    return { typeCounts: counts, primaryF: primary.filter(keep), moreF: more.filter(keep) };
  }, [primary, more, typeFilter]);

  // Chip order + labels — only render a chip when the queue has that kind.
  const filterChips: Array<{ key: 'all' | TodayItemType; label: string }> = [
    { key: 'all', label: 'All' },
    { key: 'approval', label: 'Approvals' },
    { key: 'coach_risk', label: 'Risks' },
    { key: 'commitment', label: 'Commitments' },
    { key: 'revenue_insight', label: 'Revenue' },
    { key: 'customer_renewal', label: 'Renewals' },
    { key: 'customer_health', label: 'Customers' },
    { key: 'research_news', label: 'News' },
    { key: 'what_changed', label: 'Updates' },
    { key: 'ai_completed', label: 'Done by AI' },
  ];
  const totalVisible = primary.length + more.length;

  return (
    <div className="mx-auto max-w-[1600px] space-y-5 pb-24">
      <PageHeader
        title="Today"
        icon={Sun}
        className="mb-0"
        actions={
          <div className="flex items-center gap-2">
            <Button size="sm" data-tour="today-log-meeting" onClick={() => setShowCapture(true)}>
              <Plus className="mr-1.5 h-4 w-4" /> Log a meeting
            </Button>
            {/* Bind the spinner to `refreshing`, NOT `status === 'loading'`:
                the latter is true only on the first load, so a manual refresh
                of already-loaded data spun nothing and the button read as
                broken. Disabled while in flight (no double-fire) and confirms
                on completion, because a refresh whose data is unchanged is
                otherwise invisible. */}
            <Button
              size="sm"
              variant="ghost"
              data-tour="today-refresh"
              disabled={state.refreshing}
              onClick={async () => {
                await state.retry();
                toast.success('Queue refreshed');
              }}
              aria-label="Refresh queue"
              className="text-muted-foreground"
            >
              <RefreshCcw className={`h-4 w-4 ${state.refreshing ? 'animate-spin' : ''}`} />
            </Button>
          </div>
        }
      />

      {/* Purpose line — page-level (full width) so BOTH columns start their
          content at the same height below it. The workspace controls live in
          the rail header beside "Your workspace" (user-requested). */}
      <p className="text-sm text-muted-foreground">
        Your prioritized queue — the most important thing that needs you is first. Act on a card or dismiss it to clear it.
      </p>

      {/* The cockpit: the ranked queue (primary) is capped to a comfortable
          reading width on the left; the personalized widget board takes the
          rest and REFLOWS 1→2→3+ columns by the actual width available (so wide
          screens fill in, not pad). Stacks to one column — queue first — on
          narrow screens. */}
      <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
        <div className="min-w-0 space-y-4 lg:w-[540px] lg:shrink-0">
      <RemoteBoundary state={state} loadingRows={4}>
        {(queue) => (
          <motion.div
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.25 }}
            className="space-y-4"
          >
            {primary.length === 0 && more.length === 0 ? (
              // Genuinely nothing — calm, honest, and pointing forward.
              <div data-testid="today-empty">
                <EmptyState
                  icon={Sun}
                  title="Nothing needs you right now"
                  message="The organization keeps watching: meetings are captured, deals reassessed, and new work will appear here."
                  action={
                    <Button asChild variant="outline" size="sm">
                      <Link to="/ai-assistant">Ask StaffMind</Link>
                    </Button>
                  }
                />
                {hiddenCount > 0 && (
                  <p className="mt-3 text-center text-xs text-muted-foreground/80">
                    {hiddenCount} dismissed or snoozed item{hiddenCount === 1 ? '' : 's'} hidden.
                    Snoozed items return when the snooze expires.
                  </p>
                )}
              </div>
            ) : (
              <>
                {/* Filter strip — focus the queue on one kind of work (same
                    pattern as the pipeline strips). Only kinds present show.
                    min-h-9 matches the rail's header row so the first card and
                    the first tile start LEVEL (user-flagged alignment). */}
                <div data-tour="today-filters" className="flex min-h-9 flex-wrap content-center items-center gap-1.5">
                  {filterChips
                    .filter((c) => c.key === 'all' || (typeCounts[c.key] ?? 0) > 0)
                    .map((c) => {
                      const count = c.key === 'all' ? totalVisible : (typeCounts[c.key] ?? 0);
                      const active = typeFilter === c.key;
                      return (
                        <button
                          key={c.key}
                          type="button"
                          onClick={() => setTypeFilter(c.key)}
                          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors ${
                            active ? 'border-primary bg-primary/10 text-primary' : 'border-border bg-card text-muted-foreground hover:bg-accent'
                          }`}
                        >
                          {c.label}
                          <span className={`tabular-nums font-semibold ${active ? 'text-primary' : 'text-foreground'}`}>{count}</span>
                        </button>
                      );
                    })}
                </div>

                {primaryF.length === 0 && moreF.length === 0 ? (
                  <p className="rounded-xl border border-dashed border-border bg-card/50 p-6 text-center text-sm text-muted-foreground">
                    No {filterChips.find((c) => c.key === typeFilter)?.label.toLowerCase()} in your queue right now.{' '}
                    <button onClick={() => setTypeFilter('all')} className="text-primary hover:underline">Show all</button>
                  </p>
                ) : (<>
                {/* The queue — one vertical list, top item emphasized */}
                <div data-tour="today-queue" className="space-y-3">
                  {primaryF.map((item, idx) => (
                    <TodayCard
                      key={item.fingerprint}
                      item={item}
                      emphasized={idx === 0}
                      onDismiss={dismiss}
                      onComplete={completeTask}
                      onDecide={askDecision}
                    />
                  ))}
                </div>

                {/* More — collapsed by default; compact rows */}
                {moreF.length > 0 && (
                  <div>
                    <button
                      onClick={() => setMoreOpen((v) => !v)}
                      className="inline-flex items-center gap-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
                      aria-expanded={moreOpen}
                    >
                      {moreOpen
                        ? <ChevronDown className="h-4 w-4" />
                        : <ChevronRight className="h-4 w-4" />}
                      {moreF.length} more item{moreF.length === 1 ? '' : 's'}
                    </button>
                    {moreOpen && (
                      <div className="mt-2 space-y-1.5">
                        {moreF.map((item) => (
                          <TodayCompactRow key={item.fingerprint} item={item} onDismiss={dismiss} onComplete={completeTask} onDecide={askDecision} />
                        ))}
                      </div>
                    )}
                  </div>
                )}
                </>)}

                {/* Dismissed/snoozed are hidden, never deleted — say so. */}
                {(hiddenCount > 0 || queue.dismissed_count > 0) && (
                  <p className="text-xs text-muted-foreground/80">
                    {hiddenCount} dismissed or snoozed item{hiddenCount === 1 ? '' : 's'} hidden.
                    Snoozed items return when the snooze expires.
                  </p>
                )}
              </>
            )}
          </motion.div>
        )}
      </RemoteBoundary>
        </div>

        {/* The personalized widget board — pin/hide/reorder from Customize
            (trigger + timeline sit beside "Your workspace" in the rail). */}
        <aside data-tour="today-rail" className="min-w-0 flex-1">
          <TodayRail />
        </aside>
      </div>

      {/* Ask StaffMind — the omnipresent command bar (Gemini-style), pinned to the
          bottom of the page. Ask, draft, or ACT — every mutation still routes
          through the governed engine (approve → execute → audit). */}
      <div className="sticky bottom-4 z-30">
        <StaffMindDock variant="bottom" />
      </div>

      <MeetingCaptureModal
        open={showCapture}
        onClose={() => setShowCapture(false)}
        onCaptured={() => state.retry()}
      />

      {/* The SHARED decision dialog (rule 12) — same confirm + reason rules the
          Approvals page applies, so deciding from the queue is not a weaker
          form of governance than deciding from the governance screen. */}
      {decision && (
        <ApprovalDecisionDialog
          open
          kind={decision.kind satisfies DecisionKind}
          onClose={() => setDecision(null)}
          onConfirm={(note) => decideApproval(decision.item, decision.kind, note)}
          title={decision.item.title}
          description={
            decision.kind === 'approve'
              ? 'Approving executes this immediately — a customer send leaves the building and cannot be recalled. Record the basis for your decision; it is kept in the audit trail.'
              : 'Declining stops this — nothing is sent or executed. Your reason goes to whoever prepared it, so say what needs to change.'
          }
          confirmLabel={decision.kind === 'approve' ? 'Approve & execute' : 'Decline'}
          noteLabel={decision.kind === 'approve' ? 'Approval note *' : 'Reason for declining *'}
        >
          {/* What the card already showed, restated so the decision is made
              against the facts rather than from memory of the row above. One
              line: three stacked rows read as a section to work through, when
              this is a single short fact you glance at before deciding. */}
          {decision.item.detail && (
            <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 rounded-md border border-border bg-muted/30 px-3 py-2 text-xs">
              <span className="font-medium text-foreground">Deciding:</span>
              <span className="text-muted-foreground">{decision.item.detail}</span>
              {/* The deadline is the one part of this line that changes what
                  you should do about it, so it carries the warning tone rather
                  than sitting in the same grey as the amount. */}
              {decision.item.why_now && (
                <span className="font-medium text-warning">{decision.item.why_now}</span>
              )}
            </p>
          )}
        </ApprovalDecisionDialog>
      )}
    </div>
  );
};

export default Today;
