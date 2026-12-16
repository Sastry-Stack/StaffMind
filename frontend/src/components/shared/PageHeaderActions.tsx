/**
 * PageHeaderActions — the shared "Analytics" + "Needs you now" header pair.
 *
 * Leads and Opportunities carry the same two actions and had them styled
 * inline, twice, identically — this is the single home (rule 12) so the pages
 * cannot drift apart again.
 *
 * Styling intent, after two rounds of feedback:
 *  1. The original neutral chips were invisible beside the view toggle and the
 *     gradient CTA — so both got a tinted treatment.
 *  2. The tinted WARNING fill then read as "very loaded": a filled amber block
 *     plus a solid badge plus a pulse is three attention devices on one small
 *     control, and it out-shouted the primary CTA.
 *
 * So now: OUTLINE, not fill. Both actions sit on the card surface with a
 * coloured border, coloured label and coloured icon. Colour still separates
 * them from page chrome, but weight is spent once — on the count badge, which
 * is the only genuinely urgent token in the row.
 *
 * `HEADER_ACTION` is the shared metric so every control in the header row —
 * these two, the view toggle, the create CTA — lands on ONE height. Mixed
 * heights were the "not aligned" report.
 */
import { cn } from '@/lib/utils';

/** One height, one radius, one type size for every page-header control. */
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
  // Renders only when something is actually waiting — an empty attention
  // button would be a false alarm.
  if (count <= 0) return null;
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={open}
      title={title}
      className={cn(
        HEADER_ACTION,
        // Outline, not fill: the badge below is the one weighted token.
        'border border-warning/45 bg-card text-warning hover:border-warning hover:bg-warning/10',
        open && 'bg-warning/10 ring-2 ring-warning/35',
      )}
    >
      <AlertTriangle className="h-4 w-4" /> Needs you now
      <span className="relative ml-0.5 flex h-5 min-w-5 items-center justify-center">
        {/* Slow attention ping behind the count — hidden for reduced motion. */}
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
