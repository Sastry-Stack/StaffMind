/**
 * AIActivityCard — the atom of the AI Operations Center's live/recent agent
 * activity, and of any "an AI employee did X" surface.
 *
 * Answers the enterprise success questions in one card: WHAT happened, WHICH
 * AI employee, its STATUS, the EVIDENCE, whether it needs APPROVAL, and the
 * LLM cost/latency behind it. Presentational only — the caller supplies real
 * telemetry / AgentDecision data; this invents nothing (no fake AI, no fake
 * metrics). Composes AgentBadge + StatusBadge + TrustIndicator + EvidencePill.
 */
import * as React from 'react';
import { Clock, Cpu, DollarSign, Gauge } from 'lucide-react';
import { cn } from '@/lib/utils';
import { AgentBadge, AgentStatus } from './AgentBadge';
import { StatusBadge } from './StatusBadge';
import { TrustIndicator, AutonomyLevel } from './TrustIndicator';

export interface AIActivityMetrics {
  model?: string;
  costUsd?: number;
  latencyMs?: number;
  tokens?: number;
}

export interface AIActivityCardProps {
  /** AI employee display name. */
  agentName: string;
  agentCode?: string;
  agentGlyph?: string;
  agentStatus?: AgentStatus;
  /** What the agent did / is doing. */
  title: React.ReactNode;
  detail?: React.ReactNode;
  /** Humanised timestamp (e.g. "2m ago"). */
  timestamp?: React.ReactNode;
  /** Run / decision status (executed, pending, failed…). */
  status?: string;
  /** Governed autonomy level for this action (L0–L4). */
  autonomyLevel?: AutonomyLevel;
  /** Real LLM metrics — each field renders only when provided. */
  metrics?: AIActivityMetrics;
  /** Provenance / evidence chips (e.g. <EvidencePill>s). */
  evidence?: React.ReactNode;
  /** Action slot (e.g. Review / Approve). */
  actions?: React.ReactNode;
  onClick?: () => void;
  className?: string;
}

const fmtCost = (v: number) => `$${v < 0.01 ? v.toFixed(4) : v.toFixed(2)}`;

export const AIActivityCard = ({
  agentName,
  agentCode,
  agentGlyph,
  agentStatus,
  title,
  detail,
  timestamp,
  status,
  autonomyLevel,
  metrics,
  evidence,
  actions,
  onClick,
  className,
}: AIActivityCardProps) => {
  const metricBits: React.ReactNode[] = [];
  if (metrics?.model) metricBits.push(<span key="m" className="inline-flex items-center gap-1"><Cpu className="h-3 w-3" />{metrics.model}</span>);
  if (typeof metrics?.latencyMs === 'number') metricBits.push(<span key="l" className="inline-flex items-center gap-1 tabular-nums"><Gauge className="h-3 w-3" />{metrics.latencyMs}ms</span>);
  if (typeof metrics?.tokens === 'number') metricBits.push(<span key="t" className="tabular-nums">{metrics.tokens.toLocaleString()} tok</span>);
  if (typeof metrics?.costUsd === 'number') metricBits.push(<span key="c" className="inline-flex items-center gap-1 tabular-nums"><DollarSign className="h-3 w-3" />{fmtCost(metrics.costUsd)}</span>);

  return (
    <div
      className={cn(
        'rounded-lg border border-border bg-card p-3 transition-colors',
        onClick && 'cursor-pointer hover:border-primary/40',
        className,
      )}
      onClick={onClick}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <AgentBadge name={agentName} code={agentCode} glyph={agentGlyph} status={agentStatus} size="sm" />
          {autonomyLevel !== undefined && <TrustIndicator level={autonomyLevel} compact />}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {status && <StatusBadge status={status} />}
          {timestamp && (
            <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
              <Clock className="h-3 w-3" /> {timestamp}
            </span>
          )}
        </div>
      </div>

      <p className="mt-2 text-sm font-medium leading-snug">{title}</p>
      {detail && <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{detail}</p>}

      {metricBits.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          {metricBits}
        </div>
      )}

      {evidence && <div className="mt-2 flex flex-wrap items-center gap-1.5">{evidence}</div>}

      {actions && <div className="mt-3 flex items-center justify-end gap-2 border-t border-border pt-2">{actions}</div>}
    </div>
  );
};

export default AIActivityCard;
