import type { ReactNode } from 'react';

export const PanelNote = ({ children, className }: { children: ReactNode; className?: string }) => (
  <div
    className={`rounded-lg border border-dashed border-border bg-muted/20 px-3 py-3 text-xs leading-relaxed text-muted-foreground [&_svg]:inline [&_svg]:align-[-0.125em]${className ? ` ${className}` : ''}`}
  >
    {children}
  </div>
);

export default PanelNote;
