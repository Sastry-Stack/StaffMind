import { History } from 'lucide-react';

import { AuditLogPanel } from '@/components/settings/AuditLogPanel';
import useDocumentTitle from '@/hooks/useDocumentTitle';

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
