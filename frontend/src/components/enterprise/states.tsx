/**
 * Enterprise Design System — canonical page/section states.
 *
 * Every surface must render these four honestly (Wave-1 hard rule): loading,
 * empty, error, permission-denied. These are the SINGLE source of truth —
 * `lib/api/RemoteBoundary.tsx` delegates its 4-state rendering to them, so
 * there is one implementation, not two.
 *
 * Presentational only. No data fetching, no business logic.
 */
import * as React from 'react';
import { AlertTriangle, Inbox, Lock, RefreshCcw, WifiOff } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/utils';

interface StateShellProps {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  message?: string;
  /** Accent classes for the icon tile (defaults to neutral). */
  accent?: string;
  action?: React.ReactNode;
  className?: string;
  /** Compact inline variant (no big padding / border). */
  compact?: boolean;
}

/** Shared centred shell used by every state below. */
const StateShell = ({
  icon: Icon,
  title,
  message,
  accent = 'bg-muted text-muted-foreground',
  action,
  className,
  compact = false,
}: StateShellProps) => (
  <div
    className={cn(
      'flex flex-col items-center justify-center rounded-lg border border-dashed text-center',
      compact ? 'px-4 py-6' : 'px-6 py-12',
      className,
    )}
  >
    <div className={cn('mb-3 flex h-11 w-11 items-center justify-center rounded-full', accent)}>
      <Icon className="h-5 w-5" />
    </div>
    <h3 className="text-sm font-semibold">{title}</h3>
    {message && <p className="mt-1 max-w-md text-xs leading-relaxed text-muted-foreground">{message}</p>}
    {action && <div className="mt-4">{action}</div>}
  </div>
);

// ── Loading ──────────────────────────────────────────────────────────────
export interface LoadingStateProps {
  /** Number of skeleton rows. */
  rows?: number;
  compact?: boolean;
  className?: string;
  'data-testid'?: string;
}

export const LoadingState = ({ rows = 3, compact = false, className, ...rest }: LoadingStateProps) => (
  <div
    className={cn(compact ? 'space-y-2' : 'space-y-3', className)}
    data-testid={rest['data-testid'] ?? 'ds-loading'}
    aria-busy="true"
  >
    {Array.from({ length: rows }).map((_, i) => (
      <Skeleton key={i} className={compact ? 'h-8 w-full' : 'h-16 w-full'} />
    ))}
  </div>
);

// ── Empty ────────────────────────────────────────────────────────────────
export interface EmptyStateProps {
  title?: string;
  message?: string;
  icon?: React.ComponentType<{ className?: string }>;
  onRetry?: () => void;
  retryLabel?: string;
  action?: React.ReactNode;
  compact?: boolean;
  className?: string;
}

export const EmptyState = ({
  title = 'Nothing here yet',
  message = 'Once there are records for this view, they’ll appear here.',
  icon = Inbox,
  onRetry,
  retryLabel = 'Refresh',
  action,
  compact,
  className,
}: EmptyStateProps) => (
  <StateShell
    icon={icon}
    title={title}
    message={message}
    compact={compact}
    className={className}
    action={
      action ??
      (onRetry ? (
        <Button onClick={onRetry} variant="outline" size="sm">
          <RefreshCcw className="mr-2 h-3.5 w-3.5" /> {retryLabel}
        </Button>
      ) : undefined)
    }
  />
);

// ── Error / backend down ───────────────────────────────────────────────────
export interface ErrorStateProps {
  title?: string;
  message?: string;
  /** Raw error detail rendered monospace (optional). */
  detail?: string;
  onRetry?: () => void;
  offline?: boolean;
  compact?: boolean;
  className?: string;
}

export const ErrorState = ({
  title,
  message = 'We couldn’t complete that just now. This is usually transient — please retry.',
  detail,
  onRetry,
  offline = false,
  compact,
  className,
}: ErrorStateProps) => (
  <StateShell
    icon={offline ? WifiOff : AlertTriangle}
    title={title ?? (offline ? 'Service unavailable' : 'Something went wrong')}
    accent="bg-destructive/10 text-destructive"
    message={message}
    compact={compact}
    className={cn('border-destructive/30', className)}
    action={
      <div className="flex flex-col items-center gap-2">
        {detail && <p className="max-w-md break-all font-mono text-[11px] text-muted-foreground/70">{detail}</p>}
        {onRetry && (
          <Button onClick={onRetry} variant="outline" size="sm">
            <RefreshCcw className="mr-2 h-3.5 w-3.5" /> Retry
          </Button>
        )}
      </div>
    }
  />
);

// ── Permission denied (403) ─────────────────────────────────────────────────
export interface PermissionDeniedProps {
  /** The backend’s own reason — it usually names the role required. */
  message?: string;
  title?: string;
  compact?: boolean;
  className?: string;
}

export const PermissionDenied = ({
  message = 'This area is limited to specific roles. Ask an administrator if you need access.',
  title = 'Access restricted',
  compact,
  className,
}: PermissionDeniedProps) => (
  <StateShell
    icon={Lock}
    title={title}
    accent="bg-warning/10 text-warning"
    message={message}
    compact={compact}
    className={cn('border-warning/30', className)}
  />
);
