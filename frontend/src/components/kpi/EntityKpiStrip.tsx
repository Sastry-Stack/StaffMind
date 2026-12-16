/**
 * EntityKpiStrip — the funnel-complement insight row for Opportunities & Leads.
 *
 * Two variants:
 *  - `rates` (List views): only what the funnel can't show — win rate,
 *    conversion, what's closing/new this period + period deltas. The stock
 *    counts (open / qualified) are dropped because the funnel already shows
 *    them (no duplicate glance).
 *  - `full` (Today, where there is no funnel): every tile, incl. the counts.
 *
 * Renders via the shared KpiTileGrid; a slim period select (Week/Month/Quarter/
 * Year + Custom range) unless a controlled `range` is supplied.
 */
import { useState } from 'react';

import { EntityKpis, kpiRangeKey, type KpiRange, type KpiTile } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { KpiTileGrid } from '@/components/kpi/KpiTileGrid';
import { KpiPeriodSelect } from '@/components/kpi/KpiPeriodSelect';

// Tiles the funnel already shows — dropped in the `rates` variant.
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
  /** Single-line tiles — used on list pages so the strip does not push the
   *  grid below the fold. Ignored by the tall-card layout. */
  dense?: boolean;
  /** Controlled timeline — when supplied (a shared selector, e.g. the Today
   *  rail), the strip follows it and hides its own select. */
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
  // Dense: one line for the whole strip on a list page. The section label and
  // the period control anchor the LEFT; the tiles run to the right of them at
  // their natural width. Earlier passes put the control on its own line above,
  // then marooned it at the far right with the tiles stretched to meet it —
  // which is what left most of the row as empty space inside two over-wide
  // boxes. Naming the section also uses that space for something.
  if (dense) {
    return (
      <div
        className="flex flex-wrap items-center gap-x-6 gap-y-2 lg:flex-nowrap"
        data-tour="page-kpis"
        data-testid={`entity-kpi-strip-${entity}`}
      >
        {/* Section label + period control anchor the LEFT, tiles run to the
            right. This is what the leftover space is for: the strip previously
            had two compact tiles and a lot of air with the control marooned at
            the far edge. The heading also mirrors the "Lead pipeline" label on
            the row below, so the card reads as two named sections rather than
            an unlabelled metric row above a labelled filter row. */}
        <div className="flex shrink-0 items-center gap-2">
          {/* Third naming of this label, each fixing the last one's lie:
              "Lead analytics" read as a section title while sitting on a period
              filter; "Filtered data" claimed filtering — but the select scopes
              ONLY these stat tiles, while the thing that actually filters the
              grid is the funnel chip row below. "Insights" names what the tiles
              are (the strip's own docstring calls it the insight row) and makes
              no claim about the grid. */}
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
