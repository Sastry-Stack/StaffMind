import { cn } from '@/lib/utils';
import { StatusBadge } from '@/components/enterprise/StatusBadge';
import type { Tone } from '@/components/enterprise/tone';

export function LifecycleStateCell({
  state,
  label,
  dotClass,
  terminal = false,
  tone,
  title,
}: {
  state: string;
  label?: string;
  dotClass?: string;
  terminal?: boolean;
  tone?: Tone;
  title?: string;
}) {
  if (terminal) {
    const pill = <StatusBadge status={state} label={label} tone={tone} />;
    return title ? <span title={title}>{pill}</span> : pill;
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-foreground" title={title}>
      <span
        className={cn('h-1.5 w-1.5 shrink-0 rounded-full', dotClass || 'bg-muted-foreground')}
        aria-hidden
      />
      {label ?? state}
    </span>
  );
}

export default LifecycleStateCell;
