/**
 * IntegrationStatusBadge — health chip for an external integration
 * (Teams, Graph, Outlook, CLM/Claim, email, ERP…).
 *
 * Shows a health state + optional last-sync timestamp + optional latency. The
 * caller supplies real health from the integration-health source; an unknown
 * state renders honestly as "Unknown", never a fake green.
 */
import * as React from 'react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

export type IntegrationHealth = 'healthy' | 'degraded' | 'down' | 'unknown';

const HEALTH_TONE: Record<IntegrationHealth, Tone> = {
  healthy: 'success',
  degraded: 'warning',
  down: 'destructive',
  unknown: 'neutral',
};

const HEALTH_LABEL: Record<IntegrationHealth, string> = {
  healthy: 'Healthy',
  degraded: 'Degraded',
  down: 'Down',
  unknown: 'Unknown',
};

export interface IntegrationStatusBadgeProps {
  health: IntegrationHealth;
  /** Optional integration name shown before the state. */
  name?: string;
  /** Humanised last-sync string (e.g. "2m ago"). */
  lastSync?: string;
  /** Latency in ms. */
  latencyMs?: number;
  size?: 'sm' | 'md';
  className?: string;
}

export const IntegrationStatusBadge = ({
  health,
  name,
  lastSync,
  latencyMs,
  size = 'sm',
  className,
}: IntegrationStatusBadgeProps) => {
  const c = toneClasses(HEALTH_TONE[health]);
  const meta = [
    lastSync ? `synced ${lastSync}` : null,
    typeof latencyMs === 'number' ? `${latencyMs}ms` : null,
  ].filter(Boolean).join(' · ');
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border font-medium',
        c.soft, c.text, c.border,
        size === 'sm' ? 'px-2 py-0.5 text-[11px]' : 'px-2.5 py-1 text-xs',
        className,
      )}
      title={`${name ? name + ' — ' : ''}${HEALTH_LABEL[health]}${meta ? ' · ' + meta : ''}`}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full', c.dot)} aria-hidden />
      {name && <span className="text-foreground">{name}</span>}
      <span>{HEALTH_LABEL[health]}</span>
      {meta && <span className="font-normal text-muted-foreground">· {meta}</span>}
    </span>
  );
};

export default IntegrationStatusBadge;
