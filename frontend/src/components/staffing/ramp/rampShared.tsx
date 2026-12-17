import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { Panel } from '@/components/staffing/StaffingUI';
import { fmtMoney } from '@/components/staffing/staffingMoney';
import type { RemoteState } from '@/lib/api/useRemoteData';

export const RAMP_TYPES: { value: string; label: string }[] = [
  { value: '', label: 'All types' },
  { value: 'tm_consulting', label: 'T&M' },
  { value: 'enterprise_account', label: 'Enterprise' },
  { value: 'full_time', label: 'Full-Time' },
  { value: 'sow_package', label: 'SOW' },
];

export const moneyColumnsFor = (type: string) => ({
  weeklyGp: !type || type === 'tm_consulting' || type === 'enterprise_account',
  hiringFees: !type || type === 'full_time',
  sowProfit: !type || type === 'sow_package',
});

export const weeklyGpTypes = (type: string, short = false) =>
  type === 'tm_consulting' ? 'T&M' : type === 'enterprise_account' ? 'Enterprise' : short ? 'T&M + Ent.' : 'T&M + Enterprise';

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

export const totalWeighted = (total: number | null, weighted: number | null): string =>
  total === null && weighted === null ? '—' : `${fmtMoney(total)} → ${fmtMoney(weighted)}`;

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
