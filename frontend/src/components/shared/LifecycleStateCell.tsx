/**
 * LifecycleStateCell — the ONE way a list column renders an entity's lifecycle
 * state (CLAUDE.md rule 12).
 *
 * The rule, established by the Leads grid and now shared with Opportunities:
 *   · ACTIVE state  → a coloured dot + the label in foreground text. Calm; a
 *     grid full of pills is noise, and the dot still carries the colour so the
 *     stage is identifiable at a glance.
 *   · TERMINAL state → the shared StatusBadge pill. Converted / disqualified /
 *     won / lost are outcomes, and an outcome must be unmistakable — you should
 *     never mistake a closed row for a live one while scanning.
 *
 * Per-entity vocabulary (labels, dot hues, which states are terminal) stays with
 * the domain — leads own theirs, opportunities own theirs in
 * lib/opportunityStages — this component owns only the treatment.
 */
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
  /** Raw backend state — StatusBadge maps it to a tone when terminal. */
  state: string;
  /** Human label. Falls back to StatusBadge's title-casing when omitted. */
  label?: string;
  /** Tailwind bg-* for the active-state dot. */
  dotClass?: string;
  terminal?: boolean;
  /** Override the pill tone (e.g. a provisional win is not a booked win). */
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
