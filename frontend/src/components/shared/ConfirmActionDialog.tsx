import { useState, type ReactNode } from 'react';

import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from '@/components/ui/dialog';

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
  secondary?: { label: string; onClick: () => Promise<void> | void };
  confirmDisabled?: boolean;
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
