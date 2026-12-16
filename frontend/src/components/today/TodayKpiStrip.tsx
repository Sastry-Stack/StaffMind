/**
 * TodayKpiStrip — the role-driven KPI row at the top of Today.
 *
 * Renders the backend TodayKpisService tiles (leadership → org, rep → own,
 * others → empty) via the ONE canonical KpiTileGrid. A slim period select (or
 * a controlled `range` from the rail's shared selector) drives the window —
 * incl. a custom date range; leadership gets a Mission Control drill link.
 * Every tile carries a "so what" + a delta: no naked numbers. Self-hides when
 * the role has no tiles (honest — no empty strip).
 */
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';

import { Today, kpiRangeKey, type KpiRange } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { KpiTileGrid } from '@/components/kpi/KpiTileGrid';
import { KpiPeriodSelect } from '@/components/kpi/KpiPeriodSelect';

export function TodayKpiStrip({
  columns = 3,
  range: controlledRange,
}: {
  columns?: 1 | 2 | 3 | 4 | 'auto';
  /** Controlled timeline — when supplied (the rail's shared selector), the
   *  strip follows it and hides its own select. */
  range?: KpiRange;
} = {}) {
  const [internalRange, setInternalRange] = useState<KpiRange>({ period: 'quarter' });
  const range = controlledRange ?? internalRange;
  const ownSelect = controlledRange === undefined;
  const navigate = useNavigate();
  const state = useRemoteData(['today', 'kpis', kpiRangeKey(range)], () => Today.kpis(range));

  // Honest: render nothing while loading-first or when the role has no tiles.
  if (state.status !== 'ok') return null;
  const { tiles, scope, drill_to } = state.data;
  if (!tiles.length) return null;
  // Leadership gets a fuller set (the Mission Control fold-in); reps/others
  // stay tight (action surface).
  const cap = scope === 'org' ? 6 : 4;

  return (
    <div data-testid="today-kpi-strip" className="space-y-2">
      {ownSelect && (
        <div className="flex items-center justify-end">
          <KpiPeriodSelect value={range} onChange={setInternalRange} />
        </div>
      )}
      <KpiTileGrid tiles={tiles.slice(0, cap)} columns={columns} />
      {/* Drill link as a FOOTER (not a header row) so the tiles start flush at
          the top of the widget — keeps the rail level with the queue column. */}
      {drill_to && (
        <div className="flex justify-end">
          <button
            onClick={() => navigate(drill_to)}
            className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
          >
            Open Mission Control <ArrowRight className="h-3 w-3" />
          </button>
        </div>
      )}
    </div>
  );
}

export default TodayKpiStrip;
