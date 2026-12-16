import { History } from 'lucide-react';

import { AuditLogPanel } from '@/components/settings/AuditLogPanel';
import useDocumentTitle from '@/hooks/useDocumentTitle';

/**
 * Audit Log — its own destination, pinned in the utility area ABOVE Settings
 * (org request, 2026-08-25).
 *
 * It began as a Settings tab, which is where administrative CONFIG belongs. But
 * this screen configures nothing: it is a read-only investigative surface, the
 * thing you open when you need to answer "who changed this, and when" across the
 * whole org. Burying an investigation tool three clicks inside a settings page
 * made it something you had to already know about to find.
 *
 * It is a UTILITY entry, not one of the 8 primary destinations (CLAUDE.md rule
 * 10) — it sits in the same pinned bottom block as Settings, so the primary nav
 * still reads as the working day.
 *
 * The panel itself is shared with nothing else, but lives under
 * components/settings/ because that is where it was born and moving the file
 * would only churn history. The per-record version of this data is a different
 * component (RecordChangeList) on the record itself.
 */
const AuditLogPage = () => {
  useDocumentTitle('Audit Log');

  return (
    <div className="space-y-4 p-4 lg:p-6">
      <div className="flex items-center gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10">
          <History className="h-4 w-4 text-primary" />
        </div>
        <div>
          <h1 className="text-xl font-bold tracking-tight">Audit Log</h1>
          <p className="text-sm text-muted-foreground">
            Every recorded change across the organisation — what changed, when, and who changed it.
          </p>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-card p-4 shadow-card">
        <AuditLogPanel showHeading={false} />
      </div>
    </div>
  );
};

export default AuditLogPage;
