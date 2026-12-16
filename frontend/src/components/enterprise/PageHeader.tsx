/**
 * PageHeader — the one consistent page header across every surface.
 *
 * Dense, executive, Azure/Linear-style: optional breadcrumb, an icon tile,
 * title + description, an optional meta line (e.g. "Updated 2m ago"), and a
 * right-aligned actions slot. Replaces the bespoke per-page header blocks in
 * Wave 4.
 */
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
  /** Right-aligned actions (buttons, filters). */
  actions?: React.ReactNode;
  /** Muted meta line under the title (e.g. last-updated, counts). */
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
  // data-tour: the ONE universal anchor. Every page renders a PageHeader, so
  // hooking it here gives every page tour a reliable first step without
  // touching 20+ pages (rule 12 — anchor the shared component, not each caller).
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
    {/* Title left, actions right, ON ONE ROW from `sm` upward.
        `flex-wrap` used to apply at every width, and because the actions are
        shrink-0 the browser resolved a tight row by WRAPPING them to a second
        line rather than shrinking anything. Browser zoom narrows the viewport in
        CSS pixels, so at 100%+ the Leads header dropped "Lead analytics / Needs
        you now / Board / List / New Lead" below the title — the row reflowed as
        you zoomed. Now the row holds and the TITLE yields instead: it is
        `min-w-0` and truncates, which is the right thing to sacrifice since the
        page name is also in the nav and the breadcrumb. Wrapping is kept below
        `sm`, where a phone genuinely has no room for both. */}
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
            // Truncates too: it is the description's job to give up width so the
            // action row can stay intact, not the other way round.
            <p className="mt-0.5 truncate text-sm text-muted-foreground">{description}</p>
          )}
          {meta && <div className="mt-1 text-xs text-muted-foreground/80">{meta}</div>}
        </div>
      </div>
      {/* `whitespace-nowrap` so a label like "Needs you now" cannot break across
          two lines inside its own button once the row is tight. */}
      {actions && (
        <div className="flex shrink-0 flex-nowrap items-center gap-2 whitespace-nowrap">
          {actions}
        </div>
      )}
    </div>
  </header>
);

export default PageHeader;
