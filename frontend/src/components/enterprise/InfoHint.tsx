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
  trigger?: 'hover' | 'click';
  children: React.ReactNode;
  className?: string;
  contentClassName?: string;
}) => trigger === 'click' ? (
  <Popover>
    <PopoverTrigger asChild>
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
