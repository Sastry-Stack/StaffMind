/**
 * DecideSeatDialog — close ONE seat Won or Lost (0113).
 *
 * Won used to be one click and Lost a free-text confirm. Neither said enough:
 * a won seat is a PLACEMENT, and a placement has dates (the backlog and the
 * account's placements both read them); a lost seat is a lesson, and a lesson
 * nobody can count is not one — "rate" vs "competitor" vs "client hold" is the
 * question a Head of Operations actually asks.
 *
 * Won: start date (prefilled from the role's start, else today) and, for
 * every type but Full-Time, an end date prefilled as start + the role's
 * duration. That prefill is CALENDAR arithmetic, not money. A Full-Time hire
 * is permanent — the server refuses an end date for it — so the field is not
 * rendered at all (rule 11: a field that only makes sense in one branch does
 * not appear in the other). The "what this win adds" line prints a figure the
 * server already computed for the role and does nothing to it.
 *
 * Lost: a reason from the fixed list (required) plus an optional note.
 *
 * Server refusals that name a field (`details.field`) land on that field via
 * the same `guard.block` as the client checks.
 */
import { useEffect, useId, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { FieldError } from '@/components/shared/FieldError';
import {
  Staffing, type StaffingLossReason, type StaffingPosition, type StaffingRequirement, type StaffingRole,
} from '@/lib/api/endpoints';
import { apiErrorField, formatApiError } from '@/lib/api/formatError';
import { localTodayISO } from '@/lib/format';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { INPUT_CLS, LABEL_CLS } from './staffingShared';
import { fmtMoney } from './staffingMoney';
import { positionName, positionNo } from './positionStages';

export const LOSS_REASONS: { value: StaffingLossReason; label: string }[] = [
  { value: 'rate', label: 'Rate' },
  { value: 'competitor', label: 'Competitor' },
  { value: 'client_hold', label: 'Client hold' },
  { value: 'other', label: 'Other' },
];

type Field = 'start' | 'end' | 'loss_reason' | 'note';

const SERVER_FIELD: Record<string, Field> = {
  start_date: 'start', end_date: 'end', loss_reason: 'loss_reason', reason: 'note',
};

/**
 * `iso` + `months`, as a calendar date (yyyy-mm-dd). Day clamped to the end of
 * the target month, so Jan 31 + 1 month is Feb 28/29, not Mar 3. Dates only —
 * nothing here touches money.
 */
export const addMonthsISO = (iso: string, months: number): string => {
  const [y, m, d] = iso.split('-').map(Number);
  if (!y || !m || !d) return '';
  const target = new Date(y, m - 1 + months, 1);
  const last = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate();
  const day = Math.min(d, last);
  const mm = String(target.getMonth() + 1).padStart(2, '0');
  const dd = String(day).padStart(2, '0');
  return `${target.getFullYear()}-${mm}-${dd}`;
};

/** What a win on this role adds — a server figure, displayed as is. */
const winAdds = (role: StaffingRole | null): string => {
  if (!role) return '';
  if (!role.has_rates) return 'No rates on this requirement yet, so this win adds no profit anywhere until the owner adds them.';
  if (role.staffing_type === 'full_time') {
    return role.hiring_fee != null ? `This hire earns a one-time hiring fee of ${fmtMoney(role.hiring_fee)}.` : '';
  }
  if (role.staffing_type === 'sow_package') {
    return role.project_profit != null ? `This requirement's project profit is ${fmtMoney(role.project_profit)}.` : '';
  }
  return role.profit_per_week != null
    ? `This placement adds an estimated ${fmtMoney(role.profit_per_week)} gross profit per week.`
    : '';
};

export const DecideSeatDialog = ({ open, outcome, requirementId, position, role, onClose, onSaved }: {
  open: boolean;
  outcome: 'won' | 'lost';
  requirementId: string;
  position: StaffingPosition | null;
  /** The role the seat belongs to; null for a seat outside any role. */
  role: StaffingRole | null;
  onClose: () => void;
  onSaved: (req: StaffingRequirement) => void;
}) => {
  const uid = useId();
  const fid = (name: string) => `decide-${uid.replace(/[^\w-]/g, '')}-${name}`;
  const permanent = role?.staffing_type === 'full_time';
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [lossReason, setLossReason] = useState<StaffingLossReason | ''>('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<Field>();

  useEffect(() => {
    if (!open) return;
    const s = role?.start_date ?? localTodayISO();
    setStart(s);
    setEnd(!permanent && role?.duration_months ? addMonthsISO(s, role.duration_months) : '');
    setLossReason('');
    setNote('');
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, outcome, position?.id]);

  // Moving the start drags a prefilled end along with it, so the two do not
  // silently disagree with the role's duration.
  const changeStart = (v: string) => {
    if (!permanent && role?.duration_months && start && end === addMonthsISO(start, role.duration_months) && v) {
      setEnd(addMonthsISO(v, role.duration_months));
    }
    setStart(v);
  };

  const submit = async () => {
    if (!position) return;
    let extra: { start_date?: string | null; end_date?: string | null; loss_reason?: StaffingLossReason | null };
    if (outcome === 'won') {
      if (!start) return guard.block('start', 'Enter the date the placement starts.');
      if (!permanent && end && end < start) return guard.block('end', 'The placement cannot end before it starts.');
      extra = permanent ? { start_date: start } : { start_date: start, end_date: end || null };
    } else {
      if (!lossReason) return guard.block('loss_reason', 'Pick why the position was lost.');
      extra = { loss_reason: lossReason };
    }
    guard.clear();
    setBusy(true);
    try {
      const fresh = await Staffing.decidePosition(requirementId, position.id, outcome, note.trim() || undefined, extra);
      toast.success(`${positionName(position, role?.title)} marked ${outcome}`);
      onSaved(fresh);
      onClose();
    } catch (err) {
      const field = SERVER_FIELD[apiErrorField(err) ?? ''];
      const message = formatApiError(err, 'Could not update the position');
      const onScreen = field && (outcome === 'won'
        ? field === 'start' || field === 'note' || (field === 'end' && !permanent)
        : field === 'loss_reason' || field === 'note');
      if (onScreen) guard.block(field, message);
      else toast.error(message);
    } finally {
      setBusy(false);
    }
  };

  const adds = outcome === 'won' ? winAdds(role) : '';
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Mark position {position ? positionNo(position) : ''} as {outcome}{role ? ` — ${role.title}` : ''}</DialogTitle>
          <DialogDescription>
            {outcome === 'won'
              ? permanent
                ? 'A Full-Time hire is permanent, so it has a start date and no end date.'
                : 'When does the placement start and end? The end defaults to the requirement\'s duration.'
              : 'Say why — a countable reason tells the team what to do differently next time.'}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {outcome === 'won' ? (
            <>
              <div className={cn('grid gap-3', !permanent && 'grid-cols-2')}>
                <div>
                  <label className={LABEL_CLS} htmlFor={fid('start')}>Start date *</label>
                  <input id={fid('start')} type="date" value={start} onChange={(e) => changeStart(e.target.value)}
                    {...guard.mark('start')} className={cn(INPUT_CLS, guard.bad('start'))} />
                  <FieldError guard={guard} field="start" />
                </div>
                {!permanent && (
                  <div>
                    <label className={LABEL_CLS} htmlFor={fid('end')}>End date</label>
                    <input id={fid('end')} type="date" value={end} onChange={(e) => setEnd(e.target.value)}
                      {...guard.mark('end')} className={cn(INPUT_CLS, guard.bad('end'))} />
                    <FieldError guard={guard} field="end" />
                  </div>
                )}
              </div>
              {permanent && <p className="text-xs text-muted-foreground">Permanent placement — no end date.</p>}
              {adds && (
                <p className="rounded-lg border border-emerald-500/40 bg-emerald-500/5 px-3 py-2 text-sm"
                  data-testid="decide-win-adds">{adds}</p>
              )}
            </>
          ) : (
            <div>
              <label className={LABEL_CLS} htmlFor={fid('loss_reason')}>Reason *</label>
              <select id={fid('loss_reason')} value={lossReason}
                onChange={(e) => setLossReason(e.target.value as StaffingLossReason | '')}
                {...guard.mark('loss_reason')} className={cn(INPUT_CLS, guard.bad('loss_reason'))}>
                <option value="">Select…</option>
                {LOSS_REASONS.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
              <FieldError guard={guard} field="loss_reason" />
            </div>
          )}
          <div>
            <label className={LABEL_CLS} htmlFor={fid('note')}>Note</label>
            <textarea id={fid('note')} value={note} onChange={(e) => setNote(e.target.value)} rows={2}
              placeholder={outcome === 'won' ? 'e.g. Starts after background check' : 'e.g. Filled by another vendor at a lower rate'}
              {...guard.mark('note')} className={cn(INPUT_CLS, 'resize-none', guard.bad('note'))} />
            <FieldError guard={guard} field="note" />
          </div>
        </div>
        {/* Never disabled for an empty field — busy only. */}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} disabled={busy}
            className="rounded-lg border border-border bg-card px-3.5 py-1.5 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          <button type="button" onClick={submit} disabled={busy}
            className={cn('inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-sm font-medium disabled:opacity-50',
              outcome === 'won' ? 'gradient-primary text-primary-foreground' : 'bg-destructive text-destructive-foreground')}>
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {outcome === 'won' ? 'Mark won' : 'Mark lost'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};
