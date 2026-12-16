/**
 * AgentBadge — identity chip for an AI employee/agent.
 *
 * Renders the agent's name with an optional live status dot (online / running
 * / idle / paused / failed) and an optional emoji/icon. Presentational — the
 * caller supplies the status from real telemetry; this never invents one.
 *
 * Used across the AI Operations Center (agent explorer, live activity) and
 * anywhere an agent authored something (AgentDecision attributions).
 */
import * as React from 'react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

export type AgentStatus = 'online' | 'running' | 'idle' | 'paused' | 'failed' | 'waiting';

const STATUS_TONE: Record<AgentStatus, Tone> = {
  online: 'success',
  running: 'primary',
  idle: 'neutral',
  paused: 'warning',
  failed: 'destructive',
  waiting: 'info',
};

const STATUS_LABEL: Record<AgentStatus, string> = {
  online: 'Online',
  running: 'Running',
  idle: 'Idle',
  paused: 'Paused',
  failed: 'Failed',
  waiting: 'Waiting',
};

export interface AgentBadgeProps {
  /** Human name / display label of the agent. */
  name: string;
  /** Optional agent code (e.g. "AGT-05") shown as a muted mono suffix. */
  code?: string;
  /** Optional emoji or single glyph. */
  glyph?: string;
  status?: AgentStatus;
  /** Pulse the status dot when running/online. */
  pulse?: boolean;
  size?: 'sm' | 'md';
  className?: string;
}

export const AgentBadge = ({
  name,
  code,
  glyph,
  status,
  pulse = true,
  size = 'md',
  className,
}: AgentBadgeProps) => {
  const c = status ? toneClasses(STATUS_TONE[status]) : null;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border border-border bg-card font-medium',
        size === 'sm' ? 'px-1.5 py-0.5 text-[11px]' : 'px-2 py-1 text-xs',
        className,
      )}
      title={status ? `${name}${code ? ` (${code})` : ''} — ${STATUS_LABEL[status]}` : name}
    >
      {status && c && (
        <span className="relative flex h-1.5 w-1.5" aria-hidden>
          {pulse && (status === 'running' || status === 'online') && (
            <span className={cn('absolute inline-flex h-full w-full animate-ping rounded-full opacity-60', c.solid)} />
          )}
          <span className={cn('relative inline-flex h-1.5 w-1.5 rounded-full', c.dot)} />
        </span>
      )}
      {glyph && <span aria-hidden>{glyph}</span>}
      <span className="truncate">{name}</span>
      {code && <span className="font-mono text-xs text-muted-foreground">{code}</span>}
    </span>
  );
};

export default AgentBadge;
