/**
 * Pieces the three AE-ramp blocks share: the type chips, a segmented switch,
 * and the not-loaded states. Every figure these blocks print was computed by
 * the server (`staffing_ramp_service` over the Formula Library); nothing here
 * does arithmetic on an amount — it only prints it.
 */
import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { Panel } from '@/components/staffing/StaffingUI';
import { fmtMoney } from '@/components/staffing/staffingMoney';
import type { RemoteState } from '@/lib/api/useRemoteData';

/** The four requirement types, short labels for a chip row. Values are the
 *  server's `staffing_type` keys; '' means every type. */
export const RAMP_TYPES: { value: string; label: string }[] = [
  { value: '', label: 'All types' },
  { value: 'tm_consulting', label: 'T&M' },
  { value: 'enterprise_account', label: 'Enterprise' },
  { value: 'full_time', label: 'Full-Time' },
  { value: 'sow_package', label: 'SOW' },
];

/** Which money columns a type filter shows. Money is shown BY TYPE and never
 *  added across, so a column that cannot hold the selected type is hidden:
 *  weekly GP is T&M + Enterprise, hiring fees are Full-Time, project profit is
 *  SOW. '' (every type) shows them all. */
export const moneyColumnsFor = (type: string) => ({
  weeklyGp: !type || type === 'tm_consulting' || type === 'enterprise_account',
  hiringFees: !type || type === 'full_time',
  sowProfit: !type || type === 'sow_package',
});

/** The weekly-GP column's type label for the chosen filter. */
export const weeklyGpTypes = (type: string, short = false) =>
  type === 'tm_consulting' ? 'T&M' : type === 'enterprise_account' ? 'Enterprise' : short ? 'T&M + Ent.' : 'T&M + Enterprise';

/** A row of mutually exclusive buttons (period switch, type chips). */
export const Segmented = ({
  options, value, onChange, label, testid,
}: {
  options: { value: string; label: string }[];
  value: string;
  onChange: (v: string) => void;
  label: string;
  testid?: string;
}) => (
  <div role="group" aria-label={label} data-testid={testid} className="inline-flex flex-wrap items-center gap-1">
    {options.map((o) => (
      <button
        key={o.value || 'all'}
        type="button"
        aria-pressed={value === o.value}
        onClick={() => onChange(o.value)}
        className={cn(
          'rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors',
          value === o.value
            ? 'border-primary bg-primary/10 text-primary'
            : 'border-border bg-background text-foreground hover:bg-accent',
        )}
      >
        {o.label}
      </button>
    ))}
  </div>
);

/**
 * What a block shows while its request is not answered. A failure must never
 * read as "nothing to show" — an unanswered request cannot support that claim.
 * Returns null once there is data to render.
 */
export const NotLoaded = ({
  state, title, action,
}: { state: RemoteState<unknown>; title: string; action?: ReactNode }) => {
  if (state.status === 'loading') {
    return <div className="h-32 animate-pulse rounded-xl border border-border bg-card" />;
  }
  if (state.status === 'forbidden') {
    return (
      <Panel title={title} action={action}>
        <p className="py-2 text-sm text-muted-foreground">This section is not available for your role.</p>
      </Panel>
    );
  }
  if (state.status === 'down') {
    return (
      <Panel title={title} action={action}>
        <div className="flex items-center gap-3 py-2 text-sm text-muted-foreground">
          <span>Couldn&apos;t load this section just now.</span>
          <button type="button" onClick={() => void state.retry()}
            className="rounded-lg border border-border px-2.5 py-1 text-sm font-medium hover:bg-accent">
            Retry
          </button>
        </div>
      </Panel>
    );
  }
  return null;
};

/** "$12.5K → $6.3K" — a total and its weighted figure, both server-made. */
export const totalWeighted = (total: number | null, weighted: number | null): string =>
  total === null && weighted === null ? '—' : `${fmtMoney(total)} → ${fmtMoney(weighted)}`;

/** Money at stake on an attention item, in the unit the server named. */
export const stakeLabel = (
  money: { amount: number | null; unit: 'week' | 'fee' | 'project' | 'project_ends' } | null,
): string => {
  if (!money) return '—';
  if (money.unit === 'project_ends') return 'project ends';
  if (money.amount === null) return '—';
  const amt = fmtMoney(money.amount);
  if (money.unit === 'week') return `${amt} / wk`;
  if (money.unit === 'fee') return `${amt} fee`;
  return `${amt} project`;
};
