/**
 * SectionPanel — the standard titled content container.
 *
 * Composes the shadcn Card primitive with a consistent, dense header
 * (icon + title + optional description + right-aligned actions) and an
 * optional footer. Use this instead of hand-rolling Card + header markup on
 * every page.
 */
import * as React from 'react';
import { LucideIcon } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { cn } from '@/lib/utils';

export interface SectionPanelProps {
  title?: React.ReactNode;
  description?: React.ReactNode;
  icon?: LucideIcon;
  /** Right-aligned header actions. */
  actions?: React.ReactNode;
  footer?: React.ReactNode;
  /** Remove inner padding on the body (e.g. when wrapping a DataTable). */
  flush?: boolean;
  children: React.ReactNode;
  className?: string;
  bodyClassName?: string;
}

export const SectionPanel = ({
  title,
  description,
  icon: Icon,
  actions,
  footer,
  flush = false,
  children,
  className,
  bodyClassName,
}: SectionPanelProps) => {
  const hasHeader = title || description || actions || Icon;
  return (
    <Card className={cn('overflow-hidden', className)}>
      {hasHeader && (
        <div className="flex items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="flex min-w-0 items-start gap-2.5">
            {Icon && (
              <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
                <Icon className="h-4 w-4" />
              </div>
            )}
            <div className="min-w-0">
              {title && <h2 className="truncate text-sm font-semibold">{title}</h2>}
              {description && <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>}
            </div>
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className={cn(flush ? '' : 'p-4', bodyClassName)}>{children}</div>
      {footer && <div className="border-t border-border bg-muted/30 px-4 py-2.5 text-xs">{footer}</div>}
    </Card>
  );
};

export default SectionPanel;
