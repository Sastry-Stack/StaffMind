/**
 * InfoHint — the ONE hover-triggered "how is this number built?" icon
 * (rule 12). A metric on screen is only trustworthy if a reader can see the
 * formula behind it without leaving the page; this is the shared, minimal
 * affordance for that — an (i) icon that reveals its explanation on hover,
 * used both by MetricCard's `info` prop and directly on bespoke metric rows
 * that don't go through MetricCard.
 */
import { Info } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';

export const InfoHint = ({
  children,
  className,
  contentClassName,
  trigger = 'hover',
}: {
  /** 'hover' (default) — a tooltip for a one-line definition.
   *  'click' — a small popup that stays open, for a worked calculation a
   *  reader needs time to follow; the icon highlights on hover to show it
   *  can be clicked. Same icon, same component — never a second info hint. */
  trigger?: 'hover' | 'click';
  /** The explanation shown on hover — plain text, or (for a card that rolls
   *  up several calculations into one heading-level icon) a short list of
   *  label + formula lines. */
  children: React.ReactNode;
  className?: string;
  /** Override the popover's width — the default (max-w-64) fits one metric;
   *  a combined, whole-card explanation needs more room (e.g. max-w-80/96). */
  contentClassName?: string;
}) => trigger === 'click' ? (
  <Popover>
    <PopoverTrigger asChild>
      {/* stopPropagation: the icon may sit inside a card that is a <Link>. */}
      <button
        type="button"
        onClick={(e) => e.stopPropagation()}
        className={cn(
          'inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors',
          'hover:bg-primary/10 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40',
          'data-[state=open]:bg-primary/10 data-[state=open]:text-primary',
          className,
        )}
        aria-label="How is this calculated?"
      >
        <Info className="h-3.5 w-3.5" />
      </button>
    </PopoverTrigger>
    <PopoverContent align="start" {...POPOVER_FIT} style={popoverMaxHeight()}
      className={cn('w-80 overflow-y-auto p-3 text-xs leading-relaxed', contentClassName)}>
      {children}
    </PopoverContent>
  </Popover>
) : (
  <Tooltip delayDuration={150}>
    <TooltipTrigger asChild>
      {/* type="button" + stopPropagation/preventDefault: this icon sits
          inside cards that are themselves <Link>s (MetricCard's `href`) —
          without this, hovering still shows the tooltip fine, but a stray
          click would navigate the card instead of just dismissing the hint. */}
      <button
        type="button"
        onClick={(e) => { e.preventDefault(); e.stopPropagation(); }}
        className={cn('inline-flex shrink-0 items-center text-muted-foreground/60 hover:text-muted-foreground', className)}
        aria-label="How is this calculated?"
      >
        <Info className="h-3 w-3" />
      </button>
    </TooltipTrigger>
    <TooltipContent side="top" className={cn('max-w-64 text-xs leading-relaxed', contentClassName)}>
      {children}
    </TooltipContent>
  </Tooltip>
);

/**
 * InfoList — the body of a whole-CARD InfoHint that rolls up several
 * calculations under one heading-level icon (rather than one icon per tile).
 * Each entry gets its own bold sub-heading with the formula underneath in
 * normal weight, divided from its neighbors — so a reader can tell "a new
 * definition starts here" without the block reading as one bold wall of text.
 */
export const InfoList = ({ rows }: { rows: Array<{ label: string; info: React.ReactNode }> }) => (
  <div className="divide-y divide-border/60">
    {rows.map((r) => (
      <div key={r.label} className="py-2 first:pt-0 last:pb-0">
        <p className="text-xs font-semibold text-foreground">{r.label}</p>
        <p className="mt-0.5 text-xs font-normal leading-relaxed text-muted-foreground">{r.info}</p>
      </div>
    ))}
  </div>
);

export default InfoHint;
