import { ReactNode } from 'react';
import { AlertTriangle, RefreshCcw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  EmptyState,
  ErrorState,
  LoadingState,
  PermissionDenied,
} from '@/components/enterprise';
import type { RemoteState } from './useRemoteData';

interface RemoteBoundaryProps<T> {
  state: RemoteState<T>;
  children: (data: T) => ReactNode;
  emptyMessage?: string;
  emptyTitle?: string;
  emptyAction?: ReactNode;
  loadingRows?: number;
  compact?: boolean;
}

export function RemoteBoundary<T>({
  state,
  children,
  emptyMessage = 'No data yet. Once the backend has records for this view, they will appear here.',
  emptyTitle = 'No data yet',
  emptyAction,
  loadingRows = 3,
  compact = false,
}: RemoteBoundaryProps<T>) {
  if (state.status === 'loading') {
    return <LoadingState rows={loadingRows} compact={compact} data-testid="remote-loading" />;
  }

  if (state.status === 'forbidden') {
    return <PermissionDenied message={state.error?.message} />;
  }

  if (state.status === 'down') {
    return <BackendDownCard onRetry={state.retry} error={state.error} />;
  }

  if (state.status === 'empty') {
    return (
      <EmptyStateCard
        title={emptyTitle}
        message={emptyMessage}
        onRetry={state.retry}
        action={emptyAction}
      />
    );
  }

  if (state.status === 'partial') {
    return (
      <div className="space-y-3">
        <PartialDataBanner reason={state.reason} onRetry={state.retry} />
        {children(state.data)}
      </div>
    );
  }

  return <>{children(state.data)}</>;
}


export function BackendDownCard({ onRetry, error }: { onRetry: () => void; error?: Error }) {
  return <ErrorState offline onRetry={onRetry} detail={error?.message} />;
}

export function AccessRestrictedCard({ error }: { error?: Error }) {
  return <PermissionDenied message={error?.message} />;
}

export function EmptyStateCard({
  title = 'No data yet',
  message,
  onRetry,
  action,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
  action?: ReactNode;
}) {
  return <EmptyState title={title} message={message} onRetry={onRetry} action={action} />;
}


export function PartialDataBanner({
  reason,
  onRetry,
}: {
  reason: string;
  onRetry?: () => void;
}) {
  return (
    <div
      className="flex items-start gap-3 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm"
      data-testid="partial-data-banner"
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
      <div className="flex-1">
        <div className="font-medium text-foreground">Data is partial: {reason}</div>
        <div className="text-xs text-muted-foreground">
          You're not seeing the full picture. Some fields may be missing or out of date.
        </div>
      </div>
      {onRetry && (
        <Button onClick={onRetry} variant="ghost" size="sm" className="shrink-0">
          <RefreshCcw className="mr-1 h-3 w-3" /> Retry
        </Button>
      )}
    </div>
  );
}
