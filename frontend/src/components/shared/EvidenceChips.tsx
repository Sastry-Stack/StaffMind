/**
 * EvidenceChips — the ONE renderer for a card's `evidence_refs` (rule 12;
 * previously forked identically between Today.tsx and MissionControl.tsx).
 *
 * A ref is `<entity_type>:<uuid>` — an audit-trail pointer for tracing where
 * a card's claim came from, not something a business user should read as
 * prose. The chip shows only the humanized TYPE ("Notification", never
 * "notification:2409afd8e-..."); the full ref stays available in the
 * tooltip on hover for anyone actually tracing evidence.
 */
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { citationUrl } from '@/lib/citations';

/** Types whose words alone would mislead ("Research item" reads as a task). */
const REF_TYPE_LABELS: Record<string, string> = {
  research_item: 'News item',
};

const humanizeRefType = (type: string): string => {
  if (REF_TYPE_LABELS[type]) return REF_TYPE_LABELS[type];
  const words = type.replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};


export const EvidenceChips = ({ refs }: { refs: string[] | undefined | null }) => {
  if (!refs || refs.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {refs.map((ref) => {
        // A news card cites the page it came from by its address, not a
        // `type:id` pointer: it opens the source (the shared citation rule).
        const source = citationUrl(ref);
        if (source) {
          return (
            <a
              key={ref}
              href={source}
              target="_blank"
              rel="noopener noreferrer"
              title={ref}
              className="inline-block max-w-40 truncate rounded-full border border-border bg-muted/40 px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground hover:underline"
            >
              Source
            </a>
          );
        }
        const [type] = ref.split(':');
        return (
          <Tooltip key={ref}>
            <TooltipTrigger asChild>
              <span className="inline-block max-w-40 truncate rounded-full border border-border bg-muted/40 px-2 py-0.5 text-xs text-muted-foreground">
                {humanizeRefType(type || ref)}
              </span>
            </TooltipTrigger>
            <TooltipContent>
              <span className="font-mono text-xs">{ref}</span>
            </TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );
};

export default EvidenceChips;
