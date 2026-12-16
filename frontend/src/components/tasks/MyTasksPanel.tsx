/**
 * My Tasks / Next Steps — the daily follow-through loop.
 *
 * The Scribe auto-creates tasks from meeting commitments and reps add their
 * own next-steps; this is where they WORK them: see what's overdue / due
 * today / coming up, tick them done, push a due date, reopen a mistake, and
 * add a next step on the fly. Manual on top of autonomy.
 *
 * Two modes:
 *   - default: the signed-in user's open tasks across all their deals.
 *   - deal-scoped (opportunityId set): just this deal's tasks, and new tasks
 *     are pre-attached to it (used inside the Deal Workspace).
 *
 * Pure CRUD against /action-items — no mock, production-real.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { CheckCircle2, Plus, RotateCcw, CalendarClock } from 'lucide-react';
import { Activities as ActivitiesApi } from '@/lib/api/endpoints';
import { unwrapList } from '@/lib/api/adapters';
import { localTodayISO } from '@/lib/format';
import { useAuth } from '@/contexts/AuthContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  AccountPicker, AnyContactPicker, LeadPicker, OpportunityPicker, StaffingLeadPicker, StaffingOpportunityPicker,
} from '@/components/pickers';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { LoadingState, EmptyState } from '@/components/enterprise';

type Task = {
  id: string;
  description: string;
  due_date: string | null;
  opportunity_id: string | null;
  lead_id: string | null;
  /** Talent Solutions (0118) links, and what the task hangs off in words. */
  requirement_id: string | null;
  account_id: string | null;
  contact_id: string | null;
  anchor_kind: string | null;
  anchor_label: string | null;
  status: string;
};

const toTask = (r: Record<string, unknown>): Task => ({
  id: String(r.id ?? ''),
  description: String(r.description ?? ''),
  due_date: (r.due_date as string) ?? null,
  opportunity_id: (r.opportunity_id as string) ?? null,
  lead_id: (r.lead_id as string) ?? null,
  requirement_id: (r.requirement_id as string) ?? null,
  account_id: (r.account_id as string) ?? null,
  contact_id: (r.contact_id as string) ?? null,
  anchor_kind: (r.anchor_kind as string) ?? null,
  anchor_label: (r.anchor_label as string) ?? null,
  status: String(r.status ?? 'open'),
});

/** Talent Solutions: what a task can be attached to (2026-12-11, 0118). */
type StaffingAnchor = 'lead' | 'requirement' | 'account' | 'contact';
const STAFFING_ANCHORS: { key: StaffingAnchor; label: string; field: string }[] = [
  { key: 'lead', label: 'Lead', field: 'lead_id' },
  { key: 'requirement', label: 'Opportunity', field: 'requirement_id' },
  { key: 'account', label: 'Account', field: 'account_id' },
  { key: 'contact', label: 'Contact', field: 'contact_id' },
];
/** Where a Staffing task's record opens. */
const staffingTaskHref = (t: Task): string | null => {
  if (t.requirement_id) return `/requirements?requirement_id=${t.requirement_id}`;
  if (t.lead_id) return `/leads?lead_id=${t.lead_id}`;
  if (t.account_id) return `/accounts?account_id=${t.account_id}`;
  if (t.contact_id) return `/contacts?contact_id=${t.contact_id}`;
  return null;
};
const ANCHOR_WORD: Record<string, string> = {
  requirement: 'Opportunity', lead: 'Lead', account: 'Account', contact: 'Contact', opportunity: 'Deal',
};

type Bucket = 'overdue' | 'today' | 'upcoming' | 'none';
const bucketOf = (due: string | null): Bucket => {
  if (!due) return 'none';
  // "Overdue / Due today / Upcoming" is measured against the USER's calendar
  // day in their timezone — NOT the UTC day (toISOString) — so a task due today
  // isn't shown overdue at 11pm just because it's already tomorrow in UTC.
  const t = localTodayISO();
  if (due < t) return 'overdue';
  if (due === t) return 'today';
  return 'upcoming';
};

const BUCKET_META: Record<Bucket, { label: string; tone: string }> = {
  overdue: { label: 'Overdue', tone: 'text-destructive' },
  today: { label: 'Due today', tone: 'text-warning' },
  upcoming: { label: 'Upcoming', tone: 'text-info' },
  none: { label: 'No due date', tone: 'text-muted-foreground' },
};

export type MyTasksPanelProps = {
  /** Deal-scoped mode: show + create tasks for this opportunity only. */
  opportunityId?: string;
  /** Called after any change, so a parent can refresh related views. */
  onChanged?: () => void;
  /** Offer "Add next step". Off for Talent Solutions (2026-12-11): its
   *  deal / lead pickers read Services records that Staffing cannot reach.
   *  Completing, rescheduling and reopening stay. */
  allowCreate?: boolean;
  /** Talent Solutions mode (2026-12-11): a new task attaches to a lead,
   *  opportunity, account or contact - each picker listing Staffing records
   *  only - and each task names what it is attached to. */
  staffing?: boolean;
};

export const MyTasksPanel = ({ opportunityId, onChanged, allowCreate = true, staffing = false }: MyTasksPanelProps) => {
  const { user } = useAuth();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCompleted, setShowCompleted] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  // Add-form state
  const [adding, setAdding] = useState(false);
  const [newDesc, setNewDesc] = useState('');
  const [newDue, setNewDue] = useState('');
  const guard = useFieldGuard<'desc' | 'anchor'>();
  const [newDeal, setNewDeal] = useState(opportunityId ?? '');
  // Un-scoped mode only: a next step can anchor to a deal OR an in-flight
  // lead (the API accepts either; leads were previously unreachable here).
  const [anchorType, setAnchorType] = useState<'deal' | 'lead'>('deal');
  const [newLead, setNewLead] = useState('');
  // Talent Solutions: which kind of record, and the picked one.
  const [sAnchor, setSAnchor] = useState<StaffingAnchor>('lead');
  const [sAnchorId, setSAnchorId] = useState('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const params: Record<string, unknown> = {
        status: showCompleted ? 'completed' : 'open',
        limit: 200,
      };
      if (opportunityId) params.opportunity_id = opportunityId;
      else if (user?.id) params.owner_user_id = user.id;
      const resp = await ActivitiesApi.actionItems(params);
      setTasks(unwrapList<Task>(resp, toTask));
    } catch {
      toast.error('Could not load tasks.');
    } finally {
      setLoading(false);
    }
  }, [opportunityId, user?.id, showCompleted]);

  useEffect(() => {
    void load();
  }, [load]);

  const complete = async (t: Task) => {
    setBusy(t.id);
    try {
      await ActivitiesApi.completeActionItem(t.id);
      setTasks((prev) => prev.filter((x) => x.id !== t.id));
      onChanged?.();
    } catch {
      toast.error('Could not complete the task.');
    } finally {
      setBusy(null);
    }
  };

  const reopen = async (t: Task) => {
    setBusy(t.id);
    try {
      await ActivitiesApi.reopenActionItem(t.id);
      setTasks((prev) => prev.filter((x) => x.id !== t.id));
      onChanged?.();
    } catch {
      toast.error('Could not reopen the task.');
    } finally {
      setBusy(null);
    }
  };

  const reschedule = async (t: Task, due: string) => {
    setBusy(t.id);
    try {
      await ActivitiesApi.rescheduleActionItem(t.id, due || null);
      setTasks((prev) =>
        prev.map((x) => (x.id === t.id ? { ...x, due_date: due || null } : x)),
      );
      onChanged?.();
    } catch {
      toast.error('Could not reschedule the task.');
    } finally {
      setBusy(null);
    }
  };

  const addTask = async () => {
    if (!newDesc.trim()) {
      guard.block('desc', 'Describe the next step first.');
      return;
    }
    if (staffing) {
      const kind = STAFFING_ANCHORS.find((a) => a.key === sAnchor)!;
      if (!sAnchorId) {
        guard.block('anchor', `Pick the ${kind.label.toLowerCase()} to attach this task to.`);
        return;
      }
      guard.clear();
      setSaving(true);
      try {
        await ActivitiesApi.createActionItem({
          description: newDesc.trim(),
          owner_user_id: user?.id,
          owner_role: 'us',
          due_date: newDue || null,
          [kind.field]: sAnchorId,
        });
        toast.success('Next step added.');
        setNewDesc(''); setNewDue(''); setSAnchorId('');
        setAdding(false);
        if (!showCompleted) void load();
        onChanged?.();
      } catch (err) {
        toast.error(err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Failed to add task') : 'Failed to add task');
      } finally {
        setSaving(false);
      }
      return;
    }
    // Deal-scoped mode always anchors to the deal; otherwise honor the toggle.
    const anchorToLead = !opportunityId && anchorType === 'lead';
    const dealId = opportunityId ?? newDeal;
    if (anchorToLead) {
      if (!newLead) {
        guard.block('anchor', 'Pick a lead to attach this task to.');
        return;
      }
    } else if (!dealId) {
      guard.block('anchor', 'Pick a deal to attach this task to.');
      return;
    }
    guard.clear();
    setSaving(true);
    try {
      await ActivitiesApi.createActionItem({
        description: newDesc.trim(),
        owner_user_id: user?.id,
        owner_role: 'us',
        due_date: newDue || null,
        ...(anchorToLead ? { lead_id: newLead } : { opportunity_id: dealId }),
      });
      toast.success('Next step added.');
      setNewDesc('');
      setNewDue('');
      if (!opportunityId) { setNewDeal(''); setNewLead(''); }
      setAdding(false);
      if (!showCompleted) void load();
      onChanged?.();
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Failed to add task')
          : 'Failed to add task';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  const grouped = useMemo(() => {
    const g: Record<Bucket, Task[]> = { overdue: [], today: [], upcoming: [], none: [] };
    for (const t of tasks) g[bucketOf(t.due_date)].push(t);
    for (const b of Object.keys(g) as Bucket[]) {
      g[b].sort((a, z) => (a.due_date ?? '').localeCompare(z.due_date ?? ''));
    }
    return g;
  }, [tasks]);

  const order: Bucket[] = ['overdue', 'today', 'upcoming', 'none'];
  const openCount = tasks.length;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <h3 className="text-sm font-semibold">
            {opportunityId ? 'Next steps' : 'My tasks'}
            {!showCompleted && openCount > 0 && (
              <span className="ml-2 text-xs font-normal text-muted-foreground">
                {openCount} open
              </span>
            )}
          </h3>
          <button
            onClick={() => setShowCompleted((s) => !s)}
            className="text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            {showCompleted ? '← Back to open' : 'View completed'}
          </button>
        </div>
        {!showCompleted && allowCreate && (
          <Button size="sm" variant="outline" onClick={() => setAdding((a) => !a)}>
            <Plus className="mr-1.5 h-4 w-4" /> Add next step
          </Button>
        )}
      </div>

      {adding && allowCreate && !showCompleted && (
        <div className="space-y-2 rounded-lg border border-border bg-muted/30 p-3">
          <Input
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
            placeholder="What needs to happen next?"
            autoFocus
            {...guard.mark('desc')}
            className={cn(guard.bad('desc'))}
          />
          <FieldError guard={guard} field="desc" />
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-xs text-muted-foreground">Due</label>
            <Input
              type="date"
              value={newDue}
              onChange={(e) => setNewDue(e.target.value)}
              className="w-40"
            />
            {staffing && (
              <>
                {/* Talent Solutions: a lead, opportunity, account or contact. */}
                <div className="flex overflow-hidden rounded-md border border-input" data-testid="task-anchor-kind">
                  {STAFFING_ANCHORS.map((a) => (
                    <button
                      key={a.key}
                      type="button"
                      onClick={() => { setSAnchor(a.key); setSAnchorId(''); }}
                      className={`px-2.5 py-1.5 text-xs font-medium ${
                        sAnchor === a.key
                          ? 'bg-accent text-foreground'
                          : 'bg-background text-muted-foreground hover:text-foreground'
                      }`}
                      aria-pressed={sAnchor === a.key}
                    >
                      {a.label}
                    </button>
                  ))}
                </div>
                <div className="min-w-[220px] flex-1">
                  <div {...guard.markGroup('anchor')} className={cn(guard.badGroup('anchor'))}>
                    {sAnchor === 'lead' && <StaffingLeadPicker value={sAnchorId} onChange={(id) => setSAnchorId(id)} />}
                    {sAnchor === 'requirement' && <StaffingOpportunityPicker value={sAnchorId} onChange={(id) => setSAnchorId(id)} />}
                    {sAnchor === 'account' && <AccountPicker value={sAnchorId} onChange={(id) => setSAnchorId(id)} />}
                    {sAnchor === 'contact' && <AnyContactPicker value={sAnchorId} onChange={(id) => setSAnchorId(id)} />}
                  </div>
                  <FieldError guard={guard} field="anchor" />
                </div>
              </>
            )}
            {!opportunityId && !staffing && (
              <>
                {/* Anchor toggle — a next step attaches to a deal OR a lead. */}
                <div className="flex overflow-hidden rounded-md border border-input">
                  {(['deal', 'lead'] as const).map((t) => (
                    <button
                      key={t}
                      type="button"
                      onClick={() => setAnchorType(t)}
                      className={`px-2.5 py-1.5 text-xs font-medium capitalize ${
                        anchorType === t
                          ? 'bg-accent text-foreground'
                          : 'bg-background text-muted-foreground hover:text-foreground'
                      }`}
                      aria-pressed={anchorType === t}
                    >
                      {t}
                    </button>
                  ))}
                </div>
                <div className="min-w-[220px] flex-1">
                  <div {...guard.markGroup('anchor')} className={cn(guard.badGroup('anchor'))}>
                    {anchorType === 'deal' ? (
                      <OpportunityPicker value={newDeal} onChange={(id) => setNewDeal(id)} />
                    ) : (
                      <LeadPicker value={newLead} onChange={(id) => setNewLead(id)} />
                    )}
                  </div>
                  <FieldError guard={guard} field="anchor" />
                </div>
              </>
            )}
            <div className="ml-auto flex gap-2">
              <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>
                Cancel
              </Button>
              <Button size="sm" onClick={addTask} disabled={saving}>
                {saving ? 'Adding…' : 'Add'}
              </Button>
            </div>
          </div>
        </div>
      )}

      {loading ? (
        <LoadingState rows={3} />
      ) : tasks.length === 0 ? (
        <EmptyState
          title={showCompleted ? 'No completed tasks' : 'No open tasks'}
          message={
            showCompleted
              ? 'Completed tasks will show here.'
              : "You're all caught up. Add a next step or log a meeting to capture commitments."
          }
        />
      ) : (
        <div className="space-y-5">
          {order.map((b) =>
            grouped[b].length === 0 ? null : (
              <div key={b} className="space-y-1.5">
                <p className={`text-xs font-semibold uppercase tracking-wide ${BUCKET_META[b].tone}`}>
                  {BUCKET_META[b].label}{' '}
                  <span className="text-muted-foreground">({grouped[b].length})</span>
                </p>
                {grouped[b].map((t) => (
                  <div
                    key={t.id}
                    className="flex items-center gap-3 rounded-lg border border-border bg-card px-3 py-2"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm">{t.description}</p>
                      {/* Only when it actually goes somewhere: on the Deal
                          Workspace this panel is scoped to ONE deal, so every
                          task's deal is the page the user is already on — the
                          link navigated to the same URL and visibly did
                          nothing, which reads as broken. */}
                      {staffing && t.anchor_label && (
                        staffingTaskHref(t) ? (
                          <Link to={staffingTaskHref(t)!} className="text-xs text-primary hover:underline"
                            data-testid="task-anchor">
                            {ANCHOR_WORD[t.anchor_kind ?? ''] ?? 'Record'} · {t.anchor_label}
                          </Link>
                        ) : (
                          <span className="text-xs text-muted-foreground" data-testid="task-anchor">
                            {ANCHOR_WORD[t.anchor_kind ?? ''] ?? 'Record'} · {t.anchor_label}
                          </span>
                        )
                      )}
                      {!staffing && t.opportunity_id && t.opportunity_id !== opportunityId && (
                        <Link
                          to={`/deals/${t.opportunity_id}`}
                          className="text-xs text-primary hover:underline"
                        >
                          View deal →
                        </Link>
                      )}
                    </div>
                    {!showCompleted && (
                      <div className="flex shrink-0 items-center gap-1.5">
                        <CalendarClock className="h-3.5 w-3.5 text-muted-foreground" />
                        <input
                          type="date"
                          value={t.due_date ?? ''}
                          onChange={(e) => reschedule(t, e.target.value)}
                          disabled={busy === t.id}
                          className="rounded-md border border-input bg-background px-2 py-1 text-xs outline-none focus:ring-2 focus:ring-ring"
                          title="Reschedule"
                        />
                      </div>
                    )}
                    {/* Explicit, labelled action — the previous control was a
                        bare hollow circle whose meaning lived in a tooltip, and
                        users didn't find it. Same [✓ Done] button the Today
                        commitment cards use (one pattern, every surface). */}
                    {!showCompleted ? (
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => complete(t)}
                        disabled={busy === t.id}
                        className="shrink-0 text-success"
                      >
                        <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" /> Done
                      </Button>
                    ) : (
                      <>
                        <span className="flex shrink-0 items-center gap-1 text-xs text-success">
                          <CheckCircle2 className="h-3.5 w-3.5" /> Done
                        </span>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => reopen(t)}
                          disabled={busy === t.id}
                          className="shrink-0 text-muted-foreground"
                        >
                          <RotateCcw className="mr-1.5 h-3.5 w-3.5" /> Reopen
                        </Button>
                      </>
                    )}
                  </div>
                ))}
              </div>
            ),
          )}
        </div>
      )}
    </div>
  );
};

export default MyTasksPanel;
