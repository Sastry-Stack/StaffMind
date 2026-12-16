import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { motion } from 'framer-motion';
import { Target, Plus, X, Loader2, Sparkles, Pencil } from 'lucide-react';
import { Opportunities as OpportunitiesApi, Goals as GoalsApi, type RemoteRecord } from '@/lib/api/endpoints';
import { GoalProgressBar, toGoalRollup, type GoalRollup } from '@/components/shared/GoalProgressBar';
import { GoalQuickCreateModal, toGoalLike, type GoalLike } from '@/components/shared/GoalQuickCreateModal';

/**
 * DealGoalsCard — Slice F.
 *
 * Renders the GoalAspiration rows tagged on this opportunity and lets
 * the user tag/untag goals inline. Two API calls drive the surface:
 *   GET /opportunities/:id/goals  → list of goal IDs on this deal
 *   GET /goals                    → org-wide goal catalogue (we
 *                                   cross-reference to render names +
 *                                   target_tcv / fiscal_year)
 *
 * The "Add a goal" dropdown filters the catalogue down to goals NOT
 * already tagged, so the user can't double-tag (the backend also
 * 409s on duplicates as a safety net). It's also scoped to the deal's OWN
 * account (`accountId`) — a goal is an account-level aspiration ("grow
 * Acme to $2M ARR"), so offering every other account's goals here let you
 * tag a deal against a completely unrelated account's target.
 */

type Props = {
  opportunityId: string;
  accountId: string | null;
};

export const DealGoalsCard = ({ opportunityId, accountId }: Props) => {
  const [tagged, setTagged] = useState<string[]>([]);
  const [catalogue, setCatalogue] = useState<GoalLike[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyGoalId, setBusyGoalId] = useState<string | null>(null);
  const [showPicker, setShowPicker] = useState(false);
  const [pickValue, setPickValue] = useState<string>('');
  const [editingGoal, setEditingGoal] = useState<GoalLike | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [ids, goalsResp] = await Promise.all([
        OpportunitiesApi.listOppGoals(opportunityId),
        // Scoped to this deal's own account — see the file-header note above.
        GoalsApi.list(accountId ? { account_id: accountId, page_size: 200 } : { page_size: 200 }),
      ]);
      setTagged(ids ?? []);
      const items = (goalsResp as { items?: RemoteRecord[] }).items ?? [];
      setCatalogue(items.map(toGoalLike));
    } catch {
      // Quiet failure on first load — the empty state already tells
      // the user nothing is tagged. A toast would be misleading
      // (the user didn't try to do anything).
    } finally {
      setLoading(false);
    }
  }, [opportunityId, accountId]);

  useEffect(() => {
    load();
  }, [load]);

  const taggedGoals = catalogue.filter((g) => tagged.includes(g.id));
  const available = catalogue.filter((g) => !tagged.includes(g.id));

  // Per-goal rollup (target vs won vs gap) — only for goals actually tagged
  // here, not the whole picker catalogue. GET /goals/{id}/rollup; the gap
  // is computed ONCE server-side via the Formula Library (rule 5) — this
  // is display-only, never re-derived.
  const [goalRollups, setGoalRollups] = useState<Record<string, GoalRollup>>({});
  const [rollupsLoading, setRollupsLoading] = useState(false);
  useEffect(() => {
    if (taggedGoals.length === 0) return;
    setRollupsLoading(true);
    Promise.all(
      taggedGoals.map((g) => GoalsApi.rollup(g.id).then((r) => [g.id, toGoalRollup(r as Record<string, unknown>)] as const)),
    )
      .then((pairs) => setGoalRollups(Object.fromEntries(pairs)))
      .catch(() => {})
      .finally(() => setRollupsLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taggedGoals.map((g) => g.id).join(',')]);

  const handleTag = async () => {
    if (!pickValue) return;
    setBusyGoalId(pickValue);
    // Optimistic — add the ID locally so the chip renders immediately.
    setTagged((prev) => [...prev, pickValue]);
    setShowPicker(false);
    const goalId = pickValue;
    setPickValue('');
    try {
      await OpportunitiesApi.tagGoal(opportunityId, goalId);
      toast.success('Goal tagged on this deal');
    } catch (err) {
      setTagged((prev) => prev.filter((id) => id !== goalId));
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to tag goal')
        : 'Failed to tag goal';
      toast.error(msg);
    } finally {
      setBusyGoalId(null);
    }
  };

  const handleUntag = async (goalId: string) => {
    setBusyGoalId(goalId);
    const prev = tagged;
    setTagged((p) => p.filter((id) => id !== goalId));
    try {
      await OpportunitiesApi.untagGoal(opportunityId, goalId);
      toast.success('Goal removed');
    } catch (err) {
      setTagged(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to untag goal')
        : 'Failed to untag goal';
      toast.error(msg);
    } finally {
      setBusyGoalId(null);
    }
  };

  return (
    <>
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.075 }}
      className="rounded-xl border border-border bg-card p-5 shadow-card"
    >
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Target className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold">Attached Goals</h3>
          {tagged.length > 0 && (
            <span className="rounded-full bg-primary/10 px-1.5 text-xs font-semibold text-primary tabular-nums">
              {tagged.length}
            </span>
          )}
        </div>
        {!showPicker && available.length > 0 && (
          <button
            onClick={() => setShowPicker(true)}
            className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent"
          >
            <Plus className="h-3 w-3" /> Tag goal
          </button>
        )}
      </div>

      {/* Empty + loading states */}
      {loading ? (
        <div className="py-4 text-center text-xs text-muted-foreground">Loading…</div>
      ) : taggedGoals.length === 0 && !showPicker ? (
        <div className="rounded-lg border border-dashed border-border bg-muted/20 p-3 text-center">
          <Sparkles className="mx-auto mb-1 h-4 w-4 text-muted-foreground" />
          <p className="text-xs text-muted-foreground">
            No goals tagged. {available.length > 0
              ? 'Attach a goal to roll this deal into the goal-rollup view.'
              : accountId
                ? <>No goals set for this account yet — add one from the <Link to={`/accounts?account_id=${accountId}`} className="font-medium text-primary hover:underline">account's page</Link>.</>
                : 'No goals set for this account yet.'}
          </p>
        </div>
      ) : (
        <div className="space-y-2">
          {taggedGoals.map((g) => (
            <div
              key={g.id}
              className="group flex items-start justify-between gap-2 rounded-lg border border-border bg-muted/20 p-2.5 transition-colors hover:border-primary/30"
            >
              <div className="min-w-0 flex-1">
                <p className="truncate text-xs font-medium">{g.name}</p>
                <p className="text-xs text-muted-foreground">{g.fiscal_year ? `FY${g.fiscal_year}` : ''}</p>
                <GoalProgressBar
                  rollup={goalRollups[g.id] ?? null}
                  loading={rollupsLoading && !goalRollups[g.id]}
                  currency={g.target_currency}
                />
              </div>
              <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover:opacity-100">
                <button
                  onClick={() => setEditingGoal(g)}
                  className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                  title="Edit goal"
                >
                  <Pencil className="h-3 w-3" />
                </button>
                <button
                  onClick={() => handleUntag(g.id)}
                  disabled={busyGoalId === g.id}
                  className="rounded p-1 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:opacity-50"
                  title="Remove goal"
                >
                  {busyGoalId === g.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <X className="h-3 w-3" />}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Picker — appears when the user clicks "Tag goal" */}
      {showPicker && (
        <div className="mt-3 rounded-lg border border-primary/20 bg-card dark:bg-primary/5 p-2.5 space-y-2">
          <select
            value={pickValue}
            onChange={(e) => setPickValue(e.target.value)}
            className="w-full rounded-md border border-input bg-background px-2 py-1.5 text-xs outline-none focus:ring-2 focus:ring-primary/20"
            autoFocus
          >
            <option value="">Pick a goal…</option>
            {available.map((g) => (
              <option key={g.id} value={g.id}>
                {g.name}{g.fiscal_year ? ` · FY${g.fiscal_year}` : ''}
              </option>
            ))}
          </select>
          <div className="flex items-center gap-2">
            <button
              onClick={handleTag}
              disabled={!pickValue || busyGoalId !== null}
              className="flex-1 rounded-md bg-primary px-2 py-1 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            >
              {busyGoalId ? <Loader2 className="mx-auto h-3 w-3 animate-spin" /> : 'Tag'}
            </button>
            <button
              onClick={() => { setShowPicker(false); setPickValue(''); }}
              className="rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </motion.div>
    {editingGoal && (
      <GoalQuickCreateModal
        open
        goal={editingGoal}
        onClose={() => setEditingGoal(null)}
        accountId={accountId ?? ''}
        onUpdated={() => load()}
      />
    )}
    </>
  );
};

export default DealGoalsCard;
