import { cn } from '@/lib/utils';

export const HEADER_ACTION =
  'inline-flex h-9 items-center gap-2 rounded-lg px-3.5 text-sm font-semibold transition-all';
import type { LucideIcon } from 'lucide-react';
import { AlertTriangle } from 'lucide-react';

export function AnalyticsAction({
  label, icon: Icon, onClick,
}: {
  label: string;
  icon: LucideIcon;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        HEADER_ACTION,
        'border border-primary/35 bg-card text-primary hover:border-primary hover:bg-primary/10',
      )}
    >
      <Icon className="h-4 w-4" /> {label}
    </button>
  );
}

export function NeedsAttentionAction({
  count, open, onClick, title,
}: {
  count: number;
  open: boolean;
  onClick: () => void;
  title?: string;
}) {
  if (count <= 0) return null;
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={open}
      title={title}
      className={cn(
        HEADER_ACTION,
        'border border-warning/45 bg-card text-warning hover:border-warning hover:bg-warning/10',
        open && 'bg-warning/10 ring-2 ring-warning/35',
      )}
    >
      <AlertTriangle className="h-4 w-4" /> Needs you now
      <span className="relative ml-0.5 flex h-5 min-w-5 items-center justify-center">
        <span
          aria-hidden
          className="absolute inline-flex h-full w-full animate-ping rounded-full bg-warning opacity-25 [animation-duration:2.2s] motion-reduce:hidden"
        />
        <span className="relative flex h-5 min-w-5 items-center justify-center rounded-full bg-warning px-1.5 text-xs font-bold text-warning-foreground">
          {count}
        </span>
      </span>
    </button>
  );
}
