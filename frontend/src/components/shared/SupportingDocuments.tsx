/**
 * SupportingDocuments — the ONE "attach proof" section for governed dialogs.
 *
 * Promoting a lead, closing a deal won or lost, logging an activity: each is a
 * moment where a rep has the evidence in hand (a signed RFI, a PO, a budget
 * approval, meeting minutes) and nowhere to put it. This is that place, and it
 * is deliberately ONE component rather than the same disclosure pasted into
 * four dialogs (rule 12).
 *
 * It wraps the shared AttachmentPanel, so there is still exactly one uploader
 * in the app — same direct-to-blob flow, same categories, same role gating.
 * Files attach to the RECORD (lead / opportunity / …), not to the dialog, so
 * they upload immediately and appear in that record's Documents tab whether or
 * not the surrounding form is ever submitted.
 *
 * ALWAYS OPTIONAL: nothing here gates the dialog's primary action. Collapsed
 * by default so a dialog that is usually submitted without an attachment stays
 * light.
 */
import { useState } from 'react';
import { ChevronRight } from 'lucide-react';

import { AttachmentPanel } from '@/components/shared/AttachmentPanel';
import type { DocumentEntityType } from '@/lib/api/endpoints';

export function SupportingDocuments({
  entityType,
  entityId,
  label = 'Supporting documents',
  hint,
  defaultOpen = false,
}: {
  entityType: DocumentEntityType;
  entityId: string;
  /** Section heading. Override to name the evidence a dialog expects. */
  label?: string;
  /** One line under the panel saying where the files end up. */
  hint?: string;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <div className="rounded-lg border border-border">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs font-medium hover:bg-accent"
      >
        <ChevronRight
          className={`h-3.5 w-3.5 shrink-0 transition-transform ${open ? 'rotate-90' : ''}`}
        />
        {label}
        <span className="font-normal text-muted-foreground">optional</span>
      </button>
      {open && (
        <div className="min-w-0 border-t border-border p-3">
          <AttachmentPanel entityType={entityType} entityId={entityId} />
          {hint && <p className="mt-2 text-xs text-muted-foreground">{hint}</p>}
        </div>
      )}
    </div>
  );
}

export default SupportingDocuments;
