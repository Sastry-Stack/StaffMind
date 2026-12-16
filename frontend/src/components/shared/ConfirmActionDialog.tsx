import { useState, type ReactNode } from 'react';

import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from '@/components/ui/dialog';

/**
 * ConfirmActionDialog — the ONE reusable confirmation for lifecycle actions
 * (deactivate / reactivate / delete) across the platform (CLAUDE.md rule 12 —
 * no per-page confirm modals). Runs the async action, shows a saving state, and
 * closes on success. `tone="danger"` styles the confirm button for removals.
 *
 * Everything is soft/recoverable in this system, so a plain confirm is enough —
 * no type-to-confirm gymnastics for permanent deletion (there is none).
 */
export const ConfirmActionDialog = ({
  open, onClose, onConfirm, title, message, confirmLabel = 'Confirm', tone = 'default',
  secondary, confirmDisabled = false, reason,
}: {
  open: boolean;
  onClose: () => void;
  onConfirm: (reason?: string) => Promise<void> | void;
  title: string;
  message: ReactNode;
  confirmLabel?: string;
  tone?: 'default' | 'danger';
  /** A SECOND, narrower action offered alongside the primary one — for a choice
   *  rather than a yes/no. Added for "delete the lead only" vs "delete the lead
   *  and the opportunity it became": those are different intentions with
   *  different revenue consequences, so the user has to pick, not accept a
   *  default. Extended here rather than forking a second dialog (rule 12). */
  secondary?: { label: string; onClick: () => Promise<void> | void };
  /** Primary unavailable (e.g. the cascade is blocked) while the secondary
   *  remains usable — so a partial refusal never becomes a dead end. */
  confirmDisabled?: boolean;
  /** Collect a REQUIRED free-text reason before confirming. Added for tenant
   *  lifecycle actions (ADM-07): a customer locked out with no recorded reason
   *  cannot be explained to them six months later, and the server refuses the
   *  call without one anyway — so asking here turns a 422 into a prompt.
   *
   *  Optional and off by default, so every existing call site is untouched
   *  (rule 12 — extend the one dialog, do not fork a second). */
  reason?: { label: string; placeholder?: string };
}) => {
  const [busy, setBusy] = useState(false);
  const [reasonText, setReasonText] = useState('');
  const needsReason = Boolean(reason) && !reasonText.trim();
  const run = async () => {
    setBusy(true);
    try {
      await onConfirm(reason ? reasonText.trim() : undefined);
      onClose();
    } finally {
      setBusy(false);
    }
  };
  const runSecondary = async () => {
    if (!secondary) return;
    setBusy(true);
    try {
      await secondary.onClick();
      onClose();
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className={secondary ? 'max-w-md' : 'max-w-sm'}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{message}</DialogDescription>
        </DialogHeader>
        {reason && (
          <div className="grid gap-1.5 py-1">
            <label htmlFor="confirm-reason" className="text-sm font-medium">
              {reason.label}
            </label>
            <input
              id="confirm-reason"
              value={reasonText}
              placeholder={reason.placeholder}
              onChange={(e) => setReasonText(e.target.value)}
              className="rounded-lg border border-border bg-background px-3 py-2 text-sm"
            />
          </div>
        )}
        <DialogFooter className="gap-2 sm:flex-col sm:items-stretch">
          <button onClick={onClose} disabled={busy}
            className="flex-1 rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          {secondary && (
            <button onClick={runSecondary} disabled={busy}
              className="flex-1 rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-accent disabled:opacity-50">
              {busy ? 'Working…' : secondary.label}
            </button>
          )}
          {/* `disabled` on an empty reason is the one case rule 12 still
              allows: this is not a form field the user can be scrolled to and
              guided towards — it is the single input in a small modal, sitting
              directly above the button, so the cause is never off screen. */}
          <button onClick={run} disabled={busy || confirmDisabled || needsReason}
            className={`flex-1 rounded-lg px-4 py-2 text-sm font-medium text-white disabled:opacity-50 ${
              tone === 'danger' ? 'bg-destructive hover:bg-destructive/90' : 'bg-primary hover:bg-primary/90'
            }`}>
            {busy ? 'Working…' : confirmLabel}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

export default ConfirmActionDialog;
