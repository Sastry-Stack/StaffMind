import type { ReactNode } from 'react';

/**
 * PanelNote — the small dashed inline note used inside a dense record-detail
 * side panel for "nothing here yet" / "loading…" lines (e.g. Account detail's
 * related-records panels: contacts, opportunities, contract, renewal,
 * timeline, memory). Deliberately lighter-weight than the full-page
 * `EmptyState` (components/enterprise/states.tsx) — that one is for an empty
 * section that owns the whole content area; this one is for a single line
 * inside a ~300px sidebar panel, where a big centered icon+title would blow
 * out the density this page relies on.
 */
export const PanelNote = ({ children, className }: { children: ReactNode; className?: string }) => (
  // Normal text flow — NOT flex. A flex row turned every text run and inline
  // <span>/<a> into a separate flex item, so a sentence like "…use Add contact
  // above…" broke into misaligned columns. Icons flow inline with the text.
  <div
    className={`rounded-lg border border-dashed border-border bg-muted/20 px-3 py-3 text-xs leading-relaxed text-muted-foreground [&_svg]:inline [&_svg]:align-[-0.125em]${className ? ` ${className}` : ''}`}
  >
    {children}
  </div>
);

export default PanelNote;
