/**
 * The door into a record's brief. Renders nothing unless the org has company
 * research switched on (`useResearchEnabled` is false while loading and when
 * the settings cannot be read), so it never flashes on and never shows for an
 * org that has not turned research on.
 */
import { Link } from 'react-router-dom';
import { FileText } from 'lucide-react';

import type { BriefKind } from '@/lib/api/endpoints';
import { useResearchEnabled } from '@/lib/useOrgSettings';
import { cn } from '@/lib/utils';

export const BriefButton = ({ kind, id, className }: { kind: BriefKind; id: string; className?: string }) => {
  const enabled = useResearchEnabled();
  if (!enabled) return null;
  return (
    <Link
      to={`/brief/${kind}/${id}`}
      title="Open the brief: the record and what research found, side by side"
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium hover:bg-accent',
        className,
      )}
    >
      <FileText aria-hidden className="h-3 w-3" />
      Brief
    </Link>
  );
};

export default BriefButton;
