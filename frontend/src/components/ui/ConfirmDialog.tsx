/**
 * ConfirmDialog — reusable in-app confirmation modal.
 *
 * Replaces `window.confirm` so the browser's "localhost says…" chrome never
 * appears in the product. Rebuilt on shadcn <Dialog> (rule 10 — no
 * hand-rolled overlays): same props API as the original hand-rolled
 * version, so its callers didn't change. Focus trap, ESC, scroll lock,
 * and the scrim now come from the one shared primitive.
 *
 * Pass `destructive` to switch the primary button to red — used for delete
 * confirms. Supply `icon` and `title`; `message` accepts any ReactNode so
 * callers can embed counts, lists, etc.
 */
import { type ReactNode } from 'react';

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

export const ConfirmDialog = ({
  open, title, message, confirmLabel = 'Confirm', cancelLabel = 'Cancel',
  destructive = false, busy = false, icon, onConfirm, onClose,
}: {
  open: boolean;
  title: string;
  message: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  busy?: boolean;
  icon?: ReactNode;
  onConfirm: () => void;
  onClose: () => void;
}) => (
  <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
    <DialogContent
      className={`max-w-md ${destructive ? 'border-destructive/30' : ''}`}
    >
      <DialogHeader>
        <DialogTitle className="flex items-center gap-2 text-lg font-bold">
          {icon}
          {title}
        </DialogTitle>
      </DialogHeader>
      <div className="text-sm space-y-2">{message}</div>
      <div className="mt-2 flex justify-end gap-3">
        <button
          onClick={onClose}
          disabled={busy}
          className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50"
        >
          {cancelLabel}
        </button>
        <button
          onClick={onConfirm}
          disabled={busy}
          className={`rounded-lg px-4 py-2 text-sm font-medium disabled:opacity-50 ${
            destructive
              ? 'bg-destructive text-destructive-foreground hover:bg-destructive/90'
              : 'gradient-primary text-primary-foreground shadow-glow'
          }`}
        >
          {busy ? `${confirmLabel}…` : confirmLabel}
        </button>
      </div>
    </DialogContent>
  </Dialog>
);
