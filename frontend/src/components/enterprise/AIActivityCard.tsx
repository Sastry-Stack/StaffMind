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
  agentName: string;
  agentCode?: string;
  agentGlyph?: string;
  agentStatus?: AgentStatus;
  title: React.ReactNode;
  detail?: React.ReactNode;
  timestamp?: React.ReactNode;
  status?: string;
  autonomyLevel?: AutonomyLevel;
  metrics?: AIActivityMetrics;
  evidence?: React.ReactNode;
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
