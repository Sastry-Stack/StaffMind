/**
 * CitationChip — the shared evidence-citation pill. Renders a clickable Link
 * when the citation maps to a route (citationHref), otherwise a plain chip.
 * Reused by Ask StaffMind, StaffMind dock, and the approval cards so a citation
 * looks and behaves the same everywhere (rule 12).
 */
import { Link } from 'react-router-dom';
import { cn } from '@/lib/utils';
import { citationHref, citationLabel, citationDisplay, citationUrl } from '@/lib/citations';

const BASE = 'inline-flex items-center rounded-md border px-1.5 py-0.5 text-xs transition-colors';

export function CitationChip({
  cite,
  name,
  className,
}: {
  cite: string;
  /** The cited record's own name, when the turn carried one. Absent for engine
   *  evidence refs and for synthetic sources, which fall back to the kind. */
  name?: string;
  className?: string;
}) {
  const href = citationHref(cite);
  const label = citationDisplay(cite, name);
  const full = name?.trim() ? `${name.trim()} (${cite})` : citationLabel(cite);
  // A source page cited by its address opens that page, outside the app.
  const external = citationUrl(cite);
  if (external) {
    return (
      <a
        href={external}
        target="_blank"
        rel="noopener noreferrer"
        title={`Open the source: ${external}`}
        className={cn(
          BASE,
          'border-primary/30 bg-primary/5 text-primary hover:border-primary/50 hover:bg-primary/10',
          className,
        )}
      >
        {label}
      </a>
    );
  }
  return href ? (
    <Link
      to={href}
      title={`Open ${full}`}
      className={cn(
        BASE,
        'border-primary/30 bg-primary/5 text-primary hover:border-primary/50 hover:bg-primary/10',
        className,
      )}
    >
      {label}
    </Link>
  ) : (
    <span
      title={`${full} — no page to open for this source`}
      className={cn(BASE, 'border-border bg-muted/40 text-muted-foreground', className)}
    >
      {label}
    </span>
  );
}

export default CitationChip;
