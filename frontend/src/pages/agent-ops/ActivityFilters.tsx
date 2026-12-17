import { useEffect, useMemo, useState } from 'react';
import { Filter, X } from 'lucide-react';

import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Switch } from '@/components/ui/switch';
import { MultiSelectField } from '@/components/shared/MultiSelectField';
import type { EntityOption } from '@/components/pickers/EntityPicker';
import { DateField } from '@/components/shared/DateField';
import { ExportMenu } from '@/components/shared/ExportMenu';
import type { AgentRegistryRow } from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';
import { HITL_META } from './shared';

export const PERIOD_CHOICES = [
  { key: '1', label: '1d' },
  { key: '7', label: '7d' },
  { key: '15', label: '15d' },
  { key: '30', label: '30d' },
  { key: 'custom', label: 'Custom' },
] as const;

export const STATUS_OPTIONS: EntityOption[] =
  (['pending', 'not_required', 'approved', 'overridden', 'rejected'] as const)
    .map((k) => ({ id: k, label: HITL_META[k].label }));

export interface ActivityFilterState {
  showCost: boolean;
  statuses: string[];
  agentIds: string[];
  windowDays: number;
  dateFrom: string;
  dateTo: string;
}

export interface ActivityFiltersProps {
  value: ActivityFilterState;
  onChange: (next: Partial<ActivityFilterState>) => void;
  registry: AgentRegistryRow[];
  total: number;
  isFiltered: boolean;
  exportParams: Record<string, unknown>;
}

const Group = ({
  label, children, className,
}: { label: string; children: React.ReactNode; className?: string }) => (
  <div className={cn('flex min-w-0 flex-col gap-1.5', className)}>
    <span className="text-xs font-medium text-muted-foreground">{label}</span>
    {children}
  </div>
);

export const ActivityFilters = ({
  value, onChange, registry, total, isFiltered, exportParams,
}: ActivityFiltersProps) => {
  const custom = Boolean(value.dateFrom || value.dateTo);
  const [showCustom, setShowCustom] = useState(custom);
  useEffect(() => { if (custom) setShowCustom(true); }, [custom]);

  const periodKey = custom ? 'custom' : String(value.windowDays);

  const agentOptions = useMemo<EntityOption[]>(
    () => registry.map((r) => ({ id: r.agent_id, label: r.name, hint: r.agent_id })),
    [registry],
  );

  return (
    <section className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-1.5">
          <Filter className="h-3.5 w-3.5 text-muted-foreground" />
          <h3 className="text-sm font-semibold">Filters</h3>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-xs text-muted-foreground tabular-nums">
            {total.toLocaleString()} run{total === 1 ? '' : 's'}
            {isFiltered && <span className="ml-1 text-primary">· filtered</span>}
          </span>
          <ExportMenu
            dataset="agent-activity"
            noun={isFiltered ? 'filtered runs' : 'runs'}
            count={total}
            params={exportParams}
          />
        </div>
      </div>

      <div className="flex flex-wrap items-start gap-x-6 gap-y-4">
        <Group label="Approval" className="w-full sm:w-52">
          <div data-testid="status-picker">
            <MultiSelectField
              value={value.statuses}
              onChange={(next) => onChange({ statuses: next })}
              options={STATUS_OPTIONS}
              placeholder="All approvals"
              maxChips={1}
              testid="status-multiselect"
              contentClassName="min-w-[14rem]"
            />
          </div>
        </Group>

        <Group label="Cost column">
          <label className="inline-flex h-10 cursor-pointer items-center gap-2 rounded-lg border border-border bg-background px-3">
            <Switch
              checked={value.showCost}
              onCheckedChange={(on) => onChange({ showCost: on })}
              data-testid="toggle-cost"
              aria-label="Show the cost column"
            />
            <span className="whitespace-nowrap text-xs font-medium text-muted-foreground">
              {value.showCost ? 'Shown' : 'Hidden'}
            </span>
          </label>
        </Group>

        <Group label="Agent" className="w-full sm:w-52">
          <div data-testid="agent-picker">
            <MultiSelectField
              value={value.agentIds}
              onChange={(ids) => onChange({ agentIds: ids })}
              options={agentOptions}
              placeholder="All agents"
              maxChips={1}
              testid="agent-multiselect"
              contentClassName="min-w-[20rem]"
            />
          </div>
        </Group>

        <Group label="Period">
          <Tabs
            value={periodKey}
            onValueChange={(v) => {
              if (v === 'custom') { setShowCustom(true); return; }
              setShowCustom(false);
              onChange({ windowDays: Number(v), dateFrom: '', dateTo: '' });
            }}
          >
            <TabsList>
              {PERIOD_CHOICES.map((p) => (
                <TabsTrigger key={p.key} value={p.key} data-testid={`period-${p.key}`}>
                  {p.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </Group>

        {showCustom && (
          <>
            <Group label="From">
              <DateField
                value={value.dateFrom}
                onChange={(iso) => onChange({ dateFrom: iso })}
                placeholder="Any date"
                data-testid="activity-from"
                triggerClassName="h-10 w-[150px]"
              />
            </Group>
            <Group label="To">
              <DateField
                value={value.dateTo}
                onChange={(iso) => onChange({ dateTo: iso })}
                placeholder="Any date"
                data-testid="activity-to"
                triggerClassName="h-10 w-[150px]"
              />
            </Group>
            {custom && (
              <Group label="Range">
                <button
                  type="button"
                  onClick={() => {
                    setShowCustom(false);
                    onChange({ dateFrom: '', dateTo: '', windowDays: 30 });
                  }}
                  className="inline-flex h-10 items-center gap-1 rounded-md border border-border px-3 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  <X className="h-3 w-3" /> Clear
                </button>
              </Group>
            )}
          </>
        )}
      </div>
    </section>
  );
};

export default ActivityFilters;
