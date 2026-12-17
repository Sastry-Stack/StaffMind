import { useEffect, useId, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { FieldError } from '@/components/shared/FieldError';
import {
  Staffing, type StaffingEventKind, type StaffingPosition, type StaffingRequirement, type StaffingRole,
} from '@/lib/api/endpoints';
import { apiErrorField, formatApiError } from '@/lib/api/formatError';
import { localTodayISO } from '@/lib/format';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { INPUT_CLS, LABEL_CLS } from './staffingShared';
import { positionName, positionNo } from './positionStages';

export type RoleEventMode = 'submittal' | 'interview' | 'position';

type Field = 'status' | 'date' | 'candidates' | 'round' | 'note' | 'step' | 'detail';

export const POSITION_STEPS: { value: string; label: string; kind: StaffingEventKind; round: string | null }[] = [
  { value: 'sourcing', label: 'Sourcing', kind: 'sourcing', round: null },
  { value: 'submitted', label: 'Submitted', kind: 'submittal', round: null },
  { value: 'interview', label: 'Interview', kind: 'interview_completed', round: null },
  { value: 'offer', label: 'Offer', kind: 'offer', round: null },
];

export const INTERVIEW_DETAILS: {
  value: string; label: string; group: 'Scheduled' | 'Completed'; kind: StaffingEventKind; round: string;
}[] = (['scheduled', 'completed'] as const).flatMap((state) =>
  (['first', 'second', 'third'] as const).map((round) => ({
    value: `${state}:${round}`,
    label: `${round.charAt(0).toUpperCase()}${round.slice(1)} round ${state}`,
    group: state === 'scheduled' ? 'Scheduled' as const : 'Completed' as const,
    kind: state === 'scheduled' ? 'interview_scheduled' as const : 'interview_completed' as const,
    round,
  })));

const ROUNDS = [
  { value: 'first', label: 'First' },
  { value: 'second', label: 'Second' },
  { value: 'final', label: 'Final' },
  { value: 'other', label: 'Other' },
] as const;

const SERVER_FIELD: Record<string, Field> = {
  kind: 'status', occurred_on: 'date', candidates: 'candidates', interview_round: 'round', note: 'note',
};

export const RoleEventDialog = ({ open, mode, requirementId, role, position = null, onClose, onSaved }: {
  open: boolean;
  mode: RoleEventMode;
  requirementId: string;
  role: StaffingRole | null;
  position?: StaffingPosition | null;
  onClose: () => void;
  onSaved: (req: StaffingRequirement) => void;
}) => {
  const uid = useId();
  const fid = (name: string) => `roleevent-${uid.replace(/[^\w-]/g, '')}-${name}`;
  const [status, setStatus] = useState<'' | 'scheduled' | 'completed'>('');
  const [date, setDate] = useState('');
  const [candidates, setCandidates] = useState('');
  const [round, setRound] = useState('');
  const [note, setNote] = useState('');
  const [step, setStep] = useState('');
  const [detail, setDetail] = useState('');
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<Field>();
  const interview = mode === 'interview';
  const forPosition = mode === 'position';
  const asksCount = !forPosition || step === 'submitted';

  useEffect(() => {
    if (!open) return;
    setStatus('');
    setStep('');
    setDetail('');
    setDate(localTodayISO());
    setCandidates(forPosition ? '1' : '');
    setRound('');
    setNote('');
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode]);

  const submit = async () => {
    if (!role) return;
    if (forPosition && !step) {
      return guard.block('step', 'Choose where this position has got to.');
    }
    const interviewDetail = forPosition && step === 'interview'
      ? INTERVIEW_DETAILS.find((d) => d.value === detail) : undefined;
    if (forPosition && step === 'interview' && !interviewDetail) {
      return guard.block('detail', 'Choose which interview - scheduled or completed, and the round.');
    }
    if (interview && !status) {
      return guard.block('status', 'Say whether the interview is scheduled or has happened.');
    }
    if (!date) return guard.block('date', interview || forPosition ? 'Enter the date.' : 'Enter the date the candidates were submitted.');
    const chosen = POSITION_STEPS.find((s) => s.value === step);
    const kind: StaffingEventKind = interviewDetail
      ? interviewDetail.kind
      : forPosition && chosen
      ? chosen.kind
      : !interview
        ? 'submittal'
        : status === 'scheduled' ? 'interview_scheduled' : 'interview_completed';
    if (kind !== 'interview_scheduled' && date > localTodayISO()) {
      return guard.block('date', kind === 'submittal'
        ? 'A submittal cannot be dated in the future — log it once the candidates are sent.'
        : 'A completed interview cannot be in the future — mark it Scheduled instead.');
    }
    const n = asksCount ? Number(candidates) : 1;
    if (asksCount && !candidates.trim()) {
      return guard.block('candidates', interview || forPosition ? 'Enter how many candidates.' : 'Enter how many candidates were submitted.');
    }
    if (asksCount && (!Number.isInteger(n) || n < 1 || n > 100)) {
      return guard.block('candidates', 'Candidates must be a whole number between 1 and 100.');
    }
    guard.clear();
    setBusy(true);
    try {
      const fresh = await Staffing.logRoleEvent(requirementId, role.id, forPosition && chosen
        ? {
          kind, occurred_on: date, candidates: n, interview_round: interviewDetail?.round ?? chosen.round,
          note: note.trim() || null, position_id: position?.id ?? null,
        }
        : {
          kind, occurred_on: date, candidates: n,
          ...(interview ? { interview_round: round || null, note: note.trim() || null } : {}),
        });
      const said = interviewDetail ? `${interviewDetail.label.replace(' round ', ' round interview ')}` : chosen?.label ?? '';
      toast.success(forPosition && chosen
        ? `${position ? positionName(position, role.title) : 'Position'}: ${said.charAt(0).toLowerCase()}${said.slice(1)}`
        : kind === 'submittal'
          ? `${role.title}: ${n} candidate${n === 1 ? '' : 's'} submitted`
          : `${role.title}: interview ${kind === 'interview_scheduled' ? 'scheduled' : 'logged'}`);
      onSaved(fresh);
      onClose();
    } catch (err) {
      const raw = apiErrorField(err) ?? '';
      const field = forPosition && raw === 'interview_round' && step === 'interview'
        ? 'detail'
        : forPosition && (raw === 'kind' || raw === 'interview_round' || raw === 'position_id')
          ? 'step' : SERVER_FIELD[raw];
      const message = formatApiError(err, 'Could not log it');
      if (field && (interview || forPosition || (field !== 'status' && field !== 'round' && field !== 'note'))) {
        guard.block(field, message);
      } else {
        toast.error(message);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            {forPosition ? 'Update position status' : interview ? 'Log a client interview' : 'Log a submittal'}
            {role ? ` — ${role.title}` : ''}
          </DialogTitle>
          <DialogDescription>
            {forPosition
              ? 'Where this position has got to. The candidates themselves stay in the recruiting system.'
              : interview
                ? 'Counts and dates only — the candidates themselves stay in the recruiting system.'
                : 'How many candidates went to the client, and when. The candidates themselves stay in the recruiting system.'}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {forPosition && (
            <>
              <div>
                <label className={LABEL_CLS} htmlFor={fid('position')}>Position</label>
                <input id={fid('position')} readOnly tabIndex={-1} value={position ? `Position ${positionNo(position)}` : ''}
                  data-testid="role-event-position"
                  className={cn(INPUT_CLS, 'cursor-not-allowed bg-muted/50')} />
                {position?.progress && (
                  <p className="mt-1 text-xs text-muted-foreground">Now: {position.progress.label}</p>
                )}
              </div>
              <div>
                <label className={LABEL_CLS} htmlFor={fid('step')}>Status *</label>
                <select id={fid('step')} value={step} onChange={(e) => setStep(e.target.value)}
                  data-testid="role-event-step"
                  {...guard.mark('step')} className={cn(INPUT_CLS, guard.bad('step'))}>
                  <option value="">Choose…</option>
                  {POSITION_STEPS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </select>
                <FieldError guard={guard} field="step" />
              </div>
              {step === 'interview' && (
                <div>
                  <label className={LABEL_CLS} htmlFor={fid('detail')}>Interview *</label>
                  <select id={fid('detail')} value={detail} onChange={(e) => setDetail(e.target.value)}
                    data-testid="role-event-interview"
                    {...guard.mark('detail')} className={cn(INPUT_CLS, guard.bad('detail'))}>
                    <option value="">Choose…</option>
                    {(['Scheduled', 'Completed'] as const).map((g) => (
                      <optgroup key={g} label={g}>
                        {INTERVIEW_DETAILS.filter((d) => d.group === g).map((d) => (
                          <option key={d.value} value={d.value}>{d.label}</option>
                        ))}
                      </optgroup>
                    ))}
                  </select>
                  <FieldError guard={guard} field="detail" />
                </div>
              )}
            </>
          )}
          {interview && (
            <div>
              <span className={LABEL_CLS} id={fid('status-label')}>Status *</span>
              <div role="radiogroup" aria-labelledby={fid('status-label')} data-testid="role-event-status"
                aria-invalid={guard.isBlocked('status')}
                aria-describedby={guard.isBlocked('status') ? guard.errorId('status') : undefined}
                {...guard.markGroup('status')} className={cn('flex gap-2', guard.badGroup('status'))}>
                {(['scheduled', 'completed'] as const).map((s) => (
                  <label key={s}
                    className={cn('inline-flex flex-1 cursor-pointer items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm',
                      status === s && 'border-primary bg-primary/5')}>
                    <input type="radio" name={fid('status')} value={s} checked={status === s}
                      onChange={() => setStatus(s)} />
                    {s === 'scheduled' ? 'Scheduled' : 'Completed'}
                  </label>
                ))}
              </div>
              <FieldError guard={guard} field="status" />
            </div>
          )}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={LABEL_CLS} htmlFor={fid('date')}>Date *</label>
              <input id={fid('date')} type="date" value={date} onChange={(e) => setDate(e.target.value)}
                {...guard.mark('date')} className={cn(INPUT_CLS, guard.bad('date'))} />
              <FieldError guard={guard} field="date" />
            </div>
            {asksCount && (
            <div>
              <label className={LABEL_CLS} htmlFor={fid('candidates')}>Candidates *</label>
              <input id={fid('candidates')} type="number" min={1} max={100} value={candidates}
                onChange={(e) => setCandidates(e.target.value)} placeholder="e.g. 3"
                {...guard.mark('candidates')} className={cn(INPUT_CLS, guard.bad('candidates'))} />
              <FieldError guard={guard} field="candidates" />
            </div>
            )}
          </div>
          {forPosition && (
            <div>
              <label className={LABEL_CLS} htmlFor={fid('note')}>Note</label>
              <textarea id={fid('note')} value={note} onChange={(e) => setNote(e.target.value)} rows={2}
                placeholder="e.g. Panel with the hiring manager"
                {...guard.mark('note')} className={cn(INPUT_CLS, 'resize-none', guard.bad('note'))} />
              <FieldError guard={guard} field="note" />
            </div>
          )}
          {interview && (
            <>
              <div>
                <label className={LABEL_CLS} htmlFor={fid('round')}>Round</label>
                <select id={fid('round')} value={round} onChange={(e) => setRound(e.target.value)}
                  {...guard.mark('round')} className={cn(INPUT_CLS, guard.bad('round'))}>
                  <option value="">—</option>
                  {ROUNDS.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                </select>
                <FieldError guard={guard} field="round" />
              </div>
              <div>
                <label className={LABEL_CLS} htmlFor={fid('note')}>Note</label>
                <textarea id={fid('note')} value={note} onChange={(e) => setNote(e.target.value)} rows={2}
                  placeholder="e.g. Panel with the hiring manager"
                  {...guard.mark('note')} className={cn(INPUT_CLS, 'resize-none', guard.bad('note'))} />
                <FieldError guard={guard} field="note" />
              </div>
            </>
          )}
        </div>
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} disabled={busy}
            className="rounded-lg border border-border bg-card px-3.5 py-1.5 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          <button type="button" onClick={submit} disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {forPosition ? 'Save status' : interview ? 'Log interview' : 'Log submittal'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};
