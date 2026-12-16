/**
 * ApprovalCard — the anti-rubber-stamp approval surface (005 §6).
 *
 * An approval is never a bare "Approve" button. This card forces the reviewer
 * to see: WHAT is being approved, WHY (rationale), WHO requested it, the SLA
 * clock, and the EVIDENCE behind it — before the action slot. Presentational:
 * the caller wires the approve/reject handlers to the governed engine; this
 * component adds no logic and executes nothing itself.
 */
import * as React from 'react';
import { Clock, User } from 'lucide-react';
import { cn } from '@/lib/utils';
import { StatusBadge } from './StatusBadge';

export interface ApprovalCardProps {
  title: React.ReactNode;
  /** What will happen if approved. */
  summary?: React.ReactNode;
  /** Why it was proposed (agent/user rationale). */
  rationale?: React.ReactNode;
  requestedBy?: string;
  /** Humanised SLA (e.g. "due in 4h" or "overdue 1h"). */
  sla?: React.ReactNode;
  /** True when the SLA is breached — turns the clock destructive. */
  slaBreached?: boolean;
  status?: string;
  /** Evidence chips (e.g. <EvidencePill>s). */
  evidence?: React.ReactNode;
  /** Action slot — Approve / Reject buttons wired by the caller. */
  actions?: React.ReactNode;
  className?: string;
}

export const ApprovalCard = ({
  title,
  summary,
  rationale,
  requestedBy,
  sla,
  slaBreached = false,
  status,
  evidence,
  actions,
  className,
}: ApprovalCardProps) => (
  <div className={cn('rounded-lg border border-border bg-card p-4', className)}>
    <div className="flex items-start justify-between gap-3">
      <div className="min-w-0">
        <h3 className="text-sm font-semibold leading-snug">{title}</h3>
        {summary && <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{summary}</p>}
      </div>
      {status && <StatusBadge status={status} />}
    </div>

    {rationale && (
      <div className="mt-3 rounded-md border border-border bg-muted/30 p-2.5">
        <p className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Why</p>
        <p className="mt-0.5 text-xs leading-relaxed">{rationale}</p>
      </div>
    )}

    {evidence && <div className="mt-3 flex flex-wrap items-center gap-1.5">{evidence}</div>}

    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        {requestedBy && (
          <span className="inline-flex items-center gap-1"><User className="h-3 w-3" /> {requestedBy}</span>
        )}
        {sla && (
          <span className={cn('inline-flex items-center gap-1', slaBreached && 'font-medium text-destructive')}>
            <Clock className="h-3 w-3" /> {sla}
          </span>
        )}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  </div>
);

export default ApprovalCard;
