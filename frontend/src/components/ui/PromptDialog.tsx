/**
 * PromptDialog — in-app replacement for window.prompt().
 *
 * Rebuilt on shadcn <Dialog> (rule 10 — no hand-rolled overlays) with the
 * SAME props API as the original hand-rolled version, so callers didn't
 * change. Matches ConfirmDialog so prompts feel consistent with confirms.
 * Use when the action needs free-text input (rationale, note, name) before
 * the user can confirm.
 *
 * - `required`: when true, the confirm button stays disabled until the
 *   input is non-empty.
 * - `multiline`: textarea instead of a single-line input.
 * - `placeholder`, `label`: form-control text.
 * - `destructive`: red primary button for risky actions.
 * - `extra`: an optional slot rendered under the input, before the buttons.
 *   Used for the shared SupportingDocuments section on governed corrections
 *   (re-open, revert win, backward stage move) — kept generic so PromptDialog
 *   itself stays a primitive and never learns about documents.
 */
import { useEffect, useState } from 'react';

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

export const PromptDialog = ({
  open, title, message, label, placeholder = '',
  confirmLabel = 'Confirm', cancelLabel = 'Cancel',
  required = false, multiline = true, destructive = false, busy = false,
  defaultValue = '',
  extra,
  onConfirm, onClose,
}: {
  open: boolean;
  title: string;
  message?: React.ReactNode;
  label?: string;
  placeholder?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  required?: boolean;
  multiline?: boolean;
  destructive?: boolean;
  busy?: boolean;
  defaultValue?: string;
  /** Optional content under the input (e.g. an attach-proof section). */
  extra?: React.ReactNode;
  onConfirm: (value: string) => void;
  onClose: () => void;
}) => {
  const [value, setValue] = useState(defaultValue);
  // Reset on open so re-opening the same dialog doesn't keep the prior text.
  useEffect(() => {
    if (open) setValue(defaultValue);
  }, [open, defaultValue]);

  const canConfirm = !busy && (!required || value.trim().length > 0);

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent
        className={`${extra ? 'sm:max-w-2xl max-h-[85vh] overflow-y-auto' : 'max-w-md'} ${destructive ? 'border-destructive/30' : ''}`}
      >
        <DialogHeader>
          <DialogTitle className="text-lg font-bold">{title}</DialogTitle>
        </DialogHeader>

        {message && <div className="text-sm text-muted-foreground">{message}</div>}

        <div>
          {label && (
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              {label}{required && ' *'}
            </label>
          )}
          {multiline ? (
            <textarea
              autoFocus
              value={value}
              onChange={(e) => setValue(e.target.value)}
              rows={3}
              placeholder={placeholder}
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
            />
          ) : (
            <input
              autoFocus
              type="text"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && canConfirm) onConfirm(value.trim());
              }}
              placeholder={placeholder}
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            />
          )}
        </div>

        {/* Wide children (a document row) can't push past the dialog edge —
            DialogContent pins its grid items to min-width:0 (see dialog.tsx). */}
        {extra && <div>{extra}</div>}

        <div className="mt-2 flex justify-end gap-3">
          <button
            onClick={onClose}
            disabled={busy}
            className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50"
          >
            {cancelLabel}
          </button>
          <button
            onClick={() => canConfirm && onConfirm(value.trim())}
            disabled={!canConfirm}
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
};
