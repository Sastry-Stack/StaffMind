/**
 * ApprovalDecisionDialog — the ONE place an approval decision is confirmed and
 * its reason captured (CLAUDE.md rule 12; 005 §6 anti-rubber-stamp).
 *
 * A governed decision is the last human checkpoint before something executes —
 * a proposal reaches a customer, an intent runs through the engine. Two things
 * follow from that, and this component owns both so no surface can skip them:
 *
 *   1. NOTHING DECIDES ON ONE CLICK. The confirm step is the pause that makes a
 *      decision a decision. Today used to approve and send straight from the
 *      queue card, which is precisely the rubber-stamp the approval exists to
 *      prevent.
 *   2. EVERY DECISION SAYS WHY — approvals included (2026-08-12, at the org's
 *      request). A rejection has to tell whoever prepared the work what to
 *      change; "Declined" alone sends them back with nothing. An approval is
 *      the one that authorised an irreversible act, so months later "who let
 *      this go out, and on what basis?" has to have an answer in the ledger.
 *      Requiring a sentence is also the friction that makes a reviewer look:
 *      you cannot write the basis for a decision you did not make.
 *
 * A `cancel` takes no note — withdrawing your own request is not a judgement
 * anyone else has to act on.
 *
 * Surface-specific content (the original rationale, staged edits, supporting
 * evidence) goes in `children`, so the Approvals page keeps its richer body
 * while both surfaces share these rules rather than re-deriving them.
 */
import { useEffect, useState, type ReactNode } from 'react';

import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

export type DecisionKind = 'approve' | 'reject' | 'cancel';

const KIND_CHIP: Record<DecisionKind, { label: string; className: string }> = {
  approve: { label: 'Approve', className: 'bg-success/10 text-success' },
  reject: { label: 'Reject', className: 'bg-destructive/10 text-destructive' },
  cancel: { label: 'Cancel request', className: 'bg-muted text-foreground' },
};

export const ApprovalDecisionDialog = ({
  open,
  kind,
  onClose,
  onConfirm,
  title,
  description,
  confirmLabel,
  noteLabel,
  notePlaceholder,
  wide = false,
  children,
}: {
  open: boolean;
  kind: DecisionKind;
  onClose: () => void;
  /** Receives the trimmed note — '' when the kind takes no note. Throwing
   *  leaves the dialog OPEN so the reviewer can read the error and retry
   *  without retyping their rationale. */
  onConfirm: (note: string) => Promise<void> | void;
  /** What is being decided (request type, card title). */
  title: ReactNode;
  /** What confirming will actually do — spell out irreversibility here. */
  description: ReactNode;
  confirmLabel: string;
  noteLabel?: string;
  notePlaceholder?: string;
  /** Approvals' body carries evidence upload + edit preview and needs room. */
  wide?: boolean;
  children?: ReactNode;
}) => {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<'note'>();

  // A reopened dialog must never carry the previous decision's rationale —
  // pasting one rejection's reason onto the next one is worse than blank.
  useEffect(() => {
    if (open) {
      setNote('');
      guard.clear();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Both real decisions carry a rationale; only `cancel` is exempt. The policy
  // lives HERE rather than at each call site, so a new surface cannot quietly
  // ship a laxer version of the same decision.
  const takesNote = kind !== 'cancel';
  const needsNote = takesNote;

  const run = async () => {
    const trimmed = note.trim();
    if (needsNote && !trimmed) {
      // Through the ONE refusal mechanism: toast + the field marked, named and
      // focused, so "why can't I submit" is never a hunt.
      guard.block(
        'note',
        kind === 'reject'
          ? 'A reason is required — the requester needs to know what to change.'
          : 'A note is required — record the basis for approving this.',
      );
      return;
    }
    guard.clear();
    setBusy(true);
    try {
      await onConfirm(trimmed);
      onClose();
    } catch {
      // Stay open. The caller surfaces the error; the typed rationale survives.
    } finally {
      setBusy(false);
    }
  };

  const chip = KIND_CHIP[kind];

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className={cn(
        'min-w-0 max-h-[85vh] overflow-y-auto',
        wide ? 'sm:max-w-2xl' : 'sm:max-w-md',
      )}>
        <DialogHeader>
          <DialogTitle className="flex flex-wrap items-center gap-2">
            <span className={cn('rounded-full px-2 py-0.5 text-xs font-medium', chip.className)}>
              {chip.label}
            </span>
            <span className="min-w-0 truncate">{title}</span>
          </DialogTitle>
        </DialogHeader>

        <p className="text-sm text-muted-foreground">{description}</p>

        {children}

        {takesNote && (
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              {noteLabel ?? (kind === 'reject' ? 'Reason *' : 'Note *')}
            </label>
            <textarea
              autoFocus
              rows={3}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              {...guard.mark('note')}
              placeholder={notePlaceholder ?? (kind === 'reject'
                ? 'Required — explain what needs to change'
                : 'Required — e.g. Pricing signed off in the 30 Jun QBR')}
              className={cn(
                'w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                guard.bad('note'),
              )}
            />
            <FieldError guard={guard} field="note" />
          </div>
        )}

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button
            variant={kind === 'reject' ? 'destructive' : 'default'}
            onClick={run}
            // Deliberately NOT disabled on an empty reason: a greyed-out button
            // explains nothing. Clicking it routes through the guard, which
            // says what is missing and puts the cursor in the field.
            disabled={busy}
          >
            {busy ? 'Saving…' : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
