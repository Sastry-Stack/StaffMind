/**
 * FR-R-16 — Quota Dashboard.
 *
 * Per-rep target vs attainment with HubSpot-style traffic-light bands
 * (red <70%, amber 70–90%, green ≥90%). Reads /reports/bob-cockpit which
 * already returns `by_salesperson` with target/bob/won/forecast/gap.
 */

import { useMemo, useState } from 'react';
import { formatMoneyShort as fmtMoney } from '@/lib/format';
import { MetricCard, PageHeader } from '@/components/enterprise';
import { motion } from 'framer-motion';
import { Target, TrendingUp, AlertTriangle, CheckCircle2 } from 'lucide-react';
import { api } from '@/lib/api/client';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { FiscalPeriodPicker } from '@/components/shared/FiscalPeriodPicker';

const currentFY = new Date().getFullYear();

type BobByRep = {
  salesperson_user_id: string;
  name: string;
  target: string;
  bob: string;
  forecast: string;
  won: string;
  gap: string;
  pre_sales_pair_name: string | null;
};

type BobCockpit = {
  fiscal_year: number;
  currency: string;
  target_total: string;
  bob_total: string;
  forecast_total: string;
  won_to_date_total: string;
  gap: string;
  // §I #11 — firm bookings ÷ target. Null when no target (honest absence).
  attainment_pct: number | null;
  by_salesperson: BobByRep[];
};



const QuotaDashboard = () => {
  const [fiscalYear, setFiscalYear] = useState<number>(currentFY);
  const state = useRemoteData<BobCockpit>(
    ['reports', 'bob-cockpit', 'quota-dashboard', fiscalYear],
    async () => {
      const resp = await api.get<BobCockpit>('/reports/bob-cockpit', { params: { fiscal_year: fiscalYear } });
      return resp.data;
    },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No quota data"
      emptyMessage="Targets will appear once the Delivery snapshot is loaded for the fiscal year."
    >
      {(d) => <Inner data={d} fiscalYear={fiscalYear} onFiscalYearChange={setFiscalYear} />}
    </RemoteBoundary>
  );
};

const Inner = ({
  data, fiscalYear, onFiscalYearChange,
}: { data: BobCockpit; fiscalYear: number; onFiscalYearChange: (fy: number) => void }) => {
  // Derive % attainment + traffic-light band per rep. % is won / target so
  // we're showing "money already in the bag against quota" — the strictest
  // read. Add forecast separately as an "if everything in pipeline lands"
  // optimistic line.
  const rows = useMemo(() => {
    return data.by_salesperson.map((r) => {
      const target = parseFloat(r.target);
      const won = parseFloat(r.won);
      const forecast = parseFloat(r.forecast);
      const wonPct = target > 0 ? Math.round((won / target) * 100) : 0;
      const projPct = target > 0 ? Math.round(((won + forecast) / target) * 100) : 0;
      const band: 'red' | 'amber' | 'green' =
        wonPct < 70 ? 'red' : wonPct < 90 ? 'amber' : 'green';
      return { ...r, targetN: target, wonN: won, forecastN: forecast, wonPct, projPct, band };
    }).sort((a, b) => b.wonPct - a.wonPct);
  }, [data]);

  const bandSummary = useMemo(() => {
    const out = { red: 0, amber: 0, green: 0 };
    rows.forEach((r) => { out[r.band]++; });
    return out;
  }, [rows]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Quota Attainment"
        description="Per-rep target vs attainment. Red <70%, Amber 70–90%, Green ≥90%."
        actions={<FiscalPeriodPicker fiscalYear={fiscalYear} onFiscalYearChange={onFiscalYearChange} />}
      />

      {/* Headline KPIs — the ONE enterprise metric surface (rule 12). */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
        <MetricCard label="Total target" value={fmtMoney(data.target_total, data.currency)} icon={Target} tone="primary" />
        <MetricCard label="Won to date" value={fmtMoney(data.won_to_date_total, data.currency)} icon={CheckCircle2} tone="success" />
        <MetricCard
          label="Attainment"
          value={data.attainment_pct != null ? `${data.attainment_pct.toFixed(0)}%` : '—'}
          icon={TrendingUp}
        />
        <MetricCard
          label="Reps at risk"
          value={`${bandSummary.red}`}
          sublabel={`${bandSummary.amber} amber · ${bandSummary.green} green`}
          icon={AlertTriangle}
          tone={bandSummary.red > 0 ? 'destructive' : 'neutral'}
        />
      </div>

      {/* Per-rep table */}
      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left">Rep</th>
              <th className="px-4 py-2 text-left">Pre-sales pair</th>
              <th className="px-4 py-2 text-right">Target</th>
              <th className="px-4 py-2 text-right">Won</th>
              <th className="px-4 py-2 text-right">Forecast</th>
              <th className="px-4 py-2 text-right">Won %</th>
              <th className="px-4 py-2 text-left">Attainment</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <motion.tr
                key={r.salesperson_user_id}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ delay: Math.min(i * 0.02, 0.2) }}
                className="border-t border-border hover:bg-accent/30"
              >
                <td className="px-4 py-3">
                  <p className="font-medium">{r.name}</p>
                </td>
                <td className="px-4 py-3 text-xs text-muted-foreground">
                  {r.pre_sales_pair_name ?? '—'}
                </td>
                <td className="px-4 py-3 text-right">{fmtMoney(r.targetN, data.currency)}</td>
                <td className="px-4 py-3 text-right font-medium">{fmtMoney(r.wonN, data.currency)}</td>
                <td className="px-4 py-3 text-right text-muted-foreground">{fmtMoney(r.forecastN, data.currency)}</td>
                <td className={`px-4 py-3 text-right font-semibold ${r.band === 'red' ? 'text-destructive' : r.band === 'amber' ? 'text-warning' : 'text-success'}`}>
                  {r.wonPct}%
                </td>
                <td className="px-4 py-3">
                  <AttainmentBar wonPct={r.wonPct} projPct={r.projPct} band={r.band} />
                </td>
              </motion.tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="text-xs text-muted-foreground">
        Won % = closed-won TCV ÷ target. Forecast bar (lighter) = won + pipeline-weighted projection.
        Source: Revenue Attainment (Delivery PMO snapshot — StaffMind is read-only on this ledger per Iron Rule 3).
      </p>
    </div>
  );
};

const AttainmentBar = ({
  wonPct, projPct, band,
}: { wonPct: number; projPct: number; band: 'red' | 'amber' | 'green' }) => {
  const barClass =
    band === 'red'   ? 'bg-destructive' :
    band === 'amber' ? 'bg-warning'     :
                       'bg-success';
  const cap = (n: number) => Math.min(n, 150);
  return (
    <div className="relative h-2 w-full overflow-hidden rounded-full bg-muted">
      {/* Forecast (won + projection) — lighter */}
      <div
        className={`absolute left-0 top-0 h-full opacity-30 ${barClass}`}
        style={{ width: `${cap(projPct)}%` }}
      />
      {/* Won bar — solid */}
      <div
        className={`absolute left-0 top-0 h-full ${barClass}`}
        style={{ width: `${cap(wonPct)}%` }}
      />
      {/* 100% target marker */}
      <div className="absolute left-[100%] top-0 h-full w-px bg-foreground/40" />
    </div>
  );
};

export default QuotaDashboard;
