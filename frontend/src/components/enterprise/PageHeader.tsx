import * as React from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight, LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

export interface Breadcrumb {
  label: string;
  to?: string;
}

export interface PageHeaderProps {
  title: React.ReactNode;
  description?: React.ReactNode;
  icon?: LucideIcon;
  breadcrumbs?: Breadcrumb[];
  actions?: React.ReactNode;
  meta?: React.ReactNode;
  className?: string;
}

export const PageHeader = ({
  title,
  description,
  icon: Icon,
  breadcrumbs,
  actions,
  meta,
  className,
}: PageHeaderProps) => (
  <header data-tour="page-header" className={cn('mb-4 space-y-2', className)}>
    {breadcrumbs && breadcrumbs.length > 0 && (
      <nav className="flex items-center gap-1 text-xs text-muted-foreground" aria-label="Breadcrumb">
        {breadcrumbs.map((b, i) => (
          <span key={`${b.label}-${i}`} className="flex items-center gap-1">
            {i > 0 && <ChevronRight className="h-3 w-3 opacity-50" />}
            {b.to ? (
              <Link to={b.to} className="transition-colors hover:text-foreground">{b.label}</Link>
            ) : (
              <span className={i === breadcrumbs.length - 1 ? 'text-foreground' : undefined}>{b.label}</span>
            )}
          </span>
        ))}
      </nav>
    )}
    <div className="flex flex-wrap items-start justify-between gap-4 sm:flex-nowrap">
      <div className="flex min-w-0 items-start gap-3">
        {Icon && (
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Icon className="h-5 w-5" />
          </div>
        )}
        <div className="min-w-0">
          <h1 className="truncate text-xl font-semibold tracking-tight">{title}</h1>
          {description && (
            <p className="mt-0.5 truncate text-sm text-muted-foreground">{description}</p>
          )}
          {meta && <div className="mt-1 text-xs text-muted-foreground/80">{meta}</div>}
        </div>
      </div>
      {actions && (
        <div className="flex shrink-0 flex-nowrap items-center gap-2 whitespace-nowrap">
          {actions}
        </div>
      )}
    </div>
  </header>
);

export default PageHeader;
