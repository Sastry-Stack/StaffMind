/**
 * ActivityFilters — the one filter surface for the agent activity feed.
 *
 * LAYOUT. Each filter is a labelled block, and the blocks sit in a wrapping row
 * at a single control height. Two earlier shapes failed here and are worth not
 * repeating: a 4-column grid with a wrapping pill strip inside one cell threw
 * "Rejected" onto its own centred line, and the six-chip Approval strip that
 * replaced it was then the widest thing on the card, which is what made the row
 * wrap at all. Both plural filters are dropdowns now, so the row stays compact
 * and every control is 40px tall.
 *
 * MULTI-SELECT where the question is genuinely plural. Approval and Agent both
 * accept several values — "everything still needing review OR already rejected"
 * and "these three agents" are real asks a single-value filter cannot express.
 * Both send a comma-list; the backend applies `IN (...)`.
 *
 * That is a deliberate trade against the sliding indicator asked for earlier: a
 * pill sliding to the active option only means something when exactly one option
 * is active. The slide is KEPT for Period, where only one value can ever apply
 * (via the shared `ui/tabs`).
 *
 * Empty means NO FILTER, not "none selected". `MultiSelectField` documents
 * itself as a FORM control, where those two readings are opposites; as a filter
 * the placeholder has to say which one applies ("All approvals" / "All agents").
 *
 * Both lists are WIDER than their triggers. The triggers are deliberately
 * compact so the row stays tidy, and the shared control otherwise binds its list
 * to the trigger width — which truncated "Shortfall-Against-Target Narrative" in
 * the list, where reading it is the entire job.
 *
 * COST is ONE switch, not half of a Duration/Cost pair. Duration answers the
 * basic operational question and belongs on every row; cost is the occasional
 * one. Two equal choices where one is always selected is a false pair.
 *
 * Period offers the short windows plus Custom. No "More" dropdown: Custom is the
 * escape hatch, and two overflow affordances on one control is a coin toss for
 * the reader. Custom uses the shared themed `DateField`.
 */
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

/** Approval options, labels DERIVED from HITL_META so they cannot drift from the
 *  chips in the table they filter. */
export const STATUS_OPTIONS: EntityOption[] =
  (['pending', 'not_required', 'approved', 'overridden', 'rejected'] as const)
    .map((k) => ({ id: k, label: HITL_META[k].label }));

export interface ActivityFilterState {
  /** Duration is always shown; this adds the cost column beside it. */
  showCost: boolean;
  /** Empty = every approval state. */
  statuses: string[];
  /** Empty = every agent. */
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

/** A labelled filter block. Wraps as a unit, so a group never loses an option
 *  to the line below. */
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

  // The registry is already in hand, so build the options rather than refetch.
  //
  // The AGT code comes back as the secondary line. Removing it earlier was an
  // over-correction: it was lumped in with the DOTTED SKILL id
  // ("deal_coach.assess"), which the user genuinely never sees, but an AGT code
  // is different — the Overview's capability cards print it under every card, so
  // it is established user-visible vocabulary and it disambiguates two agents
  // with similar names.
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
            {/* Say it before they click: an export of a filtered view is a
                different file from an export of everything. */}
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
          {/* A dropdown rather than a chip strip: six chips in a row was the
              widest thing on the card and the reason it wrapped at all. Same
              control as Agent, so the two plural filters look and behave alike.
              Empty = every state, which the placeholder says out loud. */}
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
          {/* One switch, not a Duration/Cost pair. Duration answers the basic
              question ("how long did it take") and is always on; cost is the
              occasional one. Two equal choices where one is always selected is
              a false pair. */}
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
          {/* The shared multi-select (rule 12): searchable checklist that stays
              open while you pick, so choosing three agents is three clicks
              rather than three reopenings. Its own docstring warns that in a
              FORM an empty value reads as "none"; here it is a FILTER, so the
              placeholder says what empty actually means. */}
          <div data-testid="agent-picker">
            <MultiSelectField
              value={value.agentIds}
              onChange={(ids) => onChange({ agentIds: ids })}
              options={agentOptions}
              placeholder="All agents"
              maxChips={1}
              testid="agent-multiselect"
              // The list is wider than the trigger on purpose: the trigger is
              // deliberately compact to match its neighbours, and at that width
              // names like "Shortfall-Against-Target Narrative" truncated in the
              // list — where the whole job is reading them.
              contentClassName="min-w-[20rem]"
            />
          </div>
        </Group>

        <Group label="Period">
          {/* Single-select, so a sliding indicator still means something. */}
          <Tabs
            value={periodKey}
            onValueChange={(v) => {
              if (v === 'custom') { setShowCustom(true); return; }
              setShowCustom(false);
              // Leaving Custom must CLEAR the range, or the feed keeps honouring
              // dates the control no longer shows.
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
