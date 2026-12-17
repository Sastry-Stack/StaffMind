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
  label?: string;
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
