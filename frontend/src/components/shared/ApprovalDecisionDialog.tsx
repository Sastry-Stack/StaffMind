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
  onConfirm: (note: string) => Promise<void> | void;
  title: ReactNode;
  description: ReactNode;
  confirmLabel: string;
  noteLabel?: string;
  notePlaceholder?: string;
  wide?: boolean;
  children?: ReactNode;
}) => {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<'note'>();

  useEffect(() => {
    if (open) {
      setNote('');
      guard.clear();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const takesNote = kind !== 'cancel';
  const needsNote = takesNote;

  const run = async () => {
    const trimmed = note.trim();
    if (needsNote && !trimmed) {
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
            disabled={busy}
          >
            {busy ? 'Saving…' : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
