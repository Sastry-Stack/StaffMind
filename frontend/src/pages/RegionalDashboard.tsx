
import { useMemo, useState } from 'react';
import { formatMoneyShort as fmtMoney } from '@/lib/format';
import { MetricCard, PageHeader } from '@/components/enterprise';
import { motion } from 'framer-motion';
import { Globe, Users, TrendingUp, AlertTriangle } from 'lucide-react';
import { Reports as ReportsApi } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { FiscalPeriodPicker } from '@/components/shared/FiscalPeriodPicker';

const currentFY = new Date().getFullYear();

type LeaderboardRow = {
  id: string;
  name: string;
  region: string | null;
  revenue: string;
  closed_won_count: number;
  closed_lost_count: number;
  win_rate: number;
};

type BobByRep = {
  salesperson_user_id: string;
  name: string;
  target: string;
  bob: string;
  forecast: string;
  won: string;
  gap: string;
};

type Combined = { leaderboard: LeaderboardRow[]; bob: BobByRep[]; currency: string };

const RegionalDashboard = () => {
  const [fiscalYear, setFiscalYear] = useState<number>(currentFY);
  const state = useRemoteData<Combined>(
    ['reports', 'regional-dashboard', fiscalYear],
    async () => {
      const [lb, bob] = await Promise.all([
        ReportsApi.leaderboard(fiscalYear) as unknown as { leaderboard: LeaderboardRow[] },
        ReportsApi.bobCockpit(fiscalYear) as unknown as { by_salesperson: BobByRep[]; currency: string },
      ]);
      return {
        leaderboard: lb?.leaderboard ?? [],
        bob:         bob?.by_salesperson ?? [],
        currency:    bob?.currency ?? 'USD',
      };
    },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No regional data yet"
      emptyMessage="Regional rollups appear once at least one rep has a target and a recorded close."
    >
      {(d) => <Inner data={d} fiscalYear={fiscalYear} onFiscalYearChange={setFiscalYear} />}
    </RemoteBoundary>
  );
};

const Inner = ({
  data, fiscalYear, onFiscalYearChange,
}: { data: Combined; fiscalYear: number; onFiscalYearChange: (fy: number) => void }) => {
  const regionRollup = useMemo(() => {
    const regionByRepId = new Map<string, string>();
    data.leaderboard.forEach((lb) => {
      regionByRepId.set(lb.id, lb.region ?? 'Unassigned');
    });
    type Region = {
      region: string;
      reps: number;
      target: number;
      won: number;
      forecast: number;
      gap: number;
      topRep?: { name: string; won: number };
    };
    const byRegion = new Map<string, Region>();
    data.bob.forEach((r) => {
      const region = regionByRepId.get(r.salesperson_user_id) ?? 'Unassigned';
      const won = parseFloat(r.won);
      const target = parseFloat(r.target);
      const forecast = parseFloat(r.forecast);
      const gap = parseFloat(r.gap);
      const bucket = byRegion.get(region) ?? {
        region, reps: 0, target: 0, won: 0, forecast: 0, gap: 0, topRep: undefined,
      };
      bucket.reps += 1;
      bucket.target += target;
      bucket.won += won;
      bucket.forecast += forecast;
      bucket.gap += gap;
      if (!bucket.topRep || won > bucket.topRep.won) {
        bucket.topRep = { name: r.name, won };
      }
      byRegion.set(region, bucket);
    });
    return Array.from(byRegion.values()).sort((a, b) => b.won - a.won);
  }, [data]);

  const totals = useMemo(() => {
    return regionRollup.reduce(
      (acc, r) => ({
        target: acc.target + r.target,
        won: acc.won + r.won,
        forecast: acc.forecast + r.forecast,
        reps: acc.reps + r.reps,
      }),
      { target: 0, won: 0, forecast: 0, reps: 0 },
    );
  }, [regionRollup]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Regional Performance"
        description="Per-region target, attainment, and pipeline. Sorted by closed-won TCV."
        actions={<FiscalPeriodPicker fiscalYear={fiscalYear} onFiscalYearChange={onFiscalYearChange} />}
      />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
        <MetricCard label="Regions active" value={`${regionRollup.length}`} icon={Globe} />
        <MetricCard label="Total reps" value={`${totals.reps}`} icon={Users} />
        <MetricCard label="Won (org)" value={fmtMoney(totals.won, data.currency)} icon={TrendingUp} tone="success" />
        <MetricCard
          label="Gap"
          value={fmtMoney(Math.max(0, totals.target - totals.won), data.currency)}
          sublabel={totals.target > 0 ? `${Math.round((totals.won / totals.target) * 100)}% attained` : ''}
          icon={AlertTriangle}
          tone="warning"
        />
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left">Region</th>
              <th className="px-4 py-2 text-right">Reps</th>
              <th className="px-4 py-2 text-right">Target</th>
              <th className="px-4 py-2 text-right">Won</th>
              <th className="px-4 py-2 text-right">Forecast</th>
              <th className="px-4 py-2 text-right">Attainment</th>
              <th className="px-4 py-2 text-left">Top performer</th>
            </tr>
          </thead>
          <tbody>
            {regionRollup.map((r, i) => {
              const pct = r.target > 0 ? Math.round((r.won / r.target) * 100) : 0;
              const band = pct < 70 ? 'destructive' : pct < 90 ? 'warning' : 'success';
              return (
                <motion.tr
                  key={r.region}
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  transition={{ delay: Math.min(i * 0.02, 0.2) }}
                  className="border-t border-border hover:bg-accent/30"
                >
                  <td className="px-4 py-3 font-medium">{r.region}</td>
                  <td className="px-4 py-3 text-right">{r.reps}</td>
                  <td className="px-4 py-3 text-right">{fmtMoney(r.target, data.currency)}</td>
                  <td className="px-4 py-3 text-right font-medium">{fmtMoney(r.won, data.currency)}</td>
                  <td className="px-4 py-3 text-right text-muted-foreground">{fmtMoney(r.forecast, data.currency)}</td>
                  <td className={`px-4 py-3 text-right font-semibold text-${band}`}>{pct}%</td>
                  <td className="px-4 py-3 text-xs">
                    {r.topRep
                      ? <span><span className="font-medium">{r.topRep.name}</span> <span className="text-muted-foreground">· {fmtMoney(r.topRep.won, data.currency)}</span></span>
                      : <span className="text-muted-foreground">—</span>}
                  </td>
                </motion.tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <h3 className="text-sm font-semibold">Attainment by region</h3>
        <div className="mt-3 space-y-2">
          {regionRollup.map((r) => {
            const pct = r.target > 0 ? Math.round((r.won / r.target) * 100) : 0;
            const band = pct < 70 ? 'bg-destructive' : pct < 90 ? 'bg-warning' : 'bg-success';
            return (
              <div key={r.region}>
                <div className="mb-1 flex justify-between text-xs">
                  <span className="font-medium">{r.region}</span>
                  <span className="text-muted-foreground">{pct}%</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                  <div className={`h-full ${band}`} style={{ width: `${Math.min(pct, 100)}%` }} />
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export default RegionalDashboard;
