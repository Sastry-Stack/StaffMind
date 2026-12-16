/**
 * A source: its title (opens the page) and its date ("as of …" when the page
 * states none and the date is the day it was read). Hovering shows the
 * sentence the fact or item came from — every researched value on the brief
 * is cited through this one component.
 */
import type { ResearchSource } from '@/lib/api/endpoints';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/utils';

import { READ_DATE_NOTE, sourceDate } from './format';

const host = (url: string) => {
  try { return new URL(url).hostname.replace(/^www\./, ''); } catch { return url; }
};

/** Only a web page is a link: a `javascript:` or `data:` URL in a source is
 *  rendered as text, never as something a click would run. */
export const isWebUrl = (url: string): boolean => {
  try {
    const { protocol } = new URL(url);
    return protocol === 'http:' || protocol === 'https:';
  } catch {
    return false;
  }
};

export const SourceLink = ({ source, className, compact = false }: {
  source: ResearchSource;
  className?: string;
  /** Name the site only ("sec.gov"); the full title is on hover. For tight
   *  places such as the key figures under a company's name. */
  compact?: boolean;
}) => {
  const label = compact ? host(source.url) : (source.title || host(source.url));
  const link = isWebUrl(source.url) ? (
    <a
      href={source.url}
      target="_blank"
      rel="noopener noreferrer"
      title={compact && !source.quote ? source.title || undefined : undefined}
      className="underline-offset-2 hover:text-foreground hover:underline"
    >
      {label}
    </a>
  ) : (
    <span>{label}</span>
  );
  const date = sourceDate(source);
  return (
    <span className={cn('inline-flex flex-wrap items-baseline gap-x-1 text-xs text-muted-foreground', className)}>
      {source.quote ? (
        // Own provider: the tooltip works wherever a card is rendered (tests,
        // drawers), not only under the app shell's provider.
        <TooltipProvider delayDuration={150}>
          <Tooltip>
            <TooltipTrigger asChild>{link}</TooltipTrigger>
            <TooltipContent className="max-w-sm text-xs leading-relaxed">
              {compact && source.title && <span className="mb-1 block font-medium">{source.title}</span>}
              “{source.quote}”
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      ) : link}
      {date && (
        <span title={source.date_basis === 'read' ? READ_DATE_NOTE : undefined}>· {date}</span>
      )}
    </span>
  );
};

export default SourceLink;
