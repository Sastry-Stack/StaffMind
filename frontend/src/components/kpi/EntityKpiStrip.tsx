import { useState } from 'react';

import { EntityKpis, kpiRangeKey, type KpiRange, type KpiTile } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { KpiTileGrid } from '@/components/kpi/KpiTileGrid';
import { KpiPeriodSelect } from '@/components/kpi/KpiPeriodSelect';

const FUNNEL_COUNT_KEYS = new Set(['open_opps', 'open_leads', 'qualified_leads']);

export function EntityKpiStrip({
  entity,
  variant = 'rates',
  showPeriodTabs = true,
  columns = 4,
  dense = false,
  range: controlledRange,
}: {
  entity: 'opportunities' | 'leads';
  variant?: 'rates' | 'full';
  showPeriodTabs?: boolean;
  columns?: 1 | 2 | 3 | 4 | 'auto';
  dense?: boolean;
  range?: KpiRange;
}) {
  const [internalRange, setInternalRange] = useState<KpiRange>({ period: 'quarter' });
  const range = controlledRange ?? internalRange;
  const ownSelect = showPeriodTabs && controlledRange === undefined;
  const state = useRemoteData(
    ['kpis', entity, kpiRangeKey(range)],
    () => (entity === 'opportunities' ? EntityKpis.opportunities(range) : EntityKpis.leads(range)),
  );
  if (state.status !== 'ok') return null;
  const tiles: KpiTile[] = variant === 'rates'
    ? state.data.tiles.filter((t) => !FUNNEL_COUNT_KEYS.has(t.key))
    : state.data.tiles;
  if (!tiles.length) return null;
  if (dense) {
    return (
      <div
        className="flex flex-wrap items-center gap-x-6 gap-y-2 lg:flex-nowrap"
        data-tour="page-kpis"
        data-testid={`entity-kpi-strip-${entity}`}
      >
        <div className="flex shrink-0 items-center gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Insights
          </h3>
          {ownSelect && (
            <KpiPeriodSelect value={range} onChange={setInternalRange} />
          )}
        </div>
        <div className="min-w-0 flex-1">
          <KpiTileGrid tiles={tiles} columns={columns} dense />
        </div>
      </div>
    );
  }
  return (
    <div className="space-y-2" data-tour="page-kpis" data-testid={`entity-kpi-strip-${entity}`}>
      {ownSelect && (
        <div className="flex justify-end">
          <KpiPeriodSelect value={range} onChange={setInternalRange} />
        </div>
      )}
      <KpiTileGrid tiles={tiles} columns={columns} />
    </div>
  );
}

export default EntityKpiStrip;
