import { motion } from 'framer-motion';
import { PageHeader, MetricCard, InfoHint, InfoList, toneClasses, type Tone } from '@/components/enterprise';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip,
  ResponsiveContainer, LabelList
} from 'recharts';
import { formatCurrency } from '@/lib/format';
import {
  AlertTriangle, CheckCircle2, Target, DollarSign, RefreshCw,
  Sparkles, Loader2, TrendingUp, ShieldCheck, BarChart3, Star, AlertCircle, ChevronDown, Download,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { Forecast, Reports as ReportsApi, Agents as AgentsApi, Decisions as DecisionsApi, OrgSettings, Opportunities as OpportunitiesApi, Regions, type RemoteRecord } from '@/lib/api/endpoints';
import { unwrapList, toOpportunity } from '@/lib/api/adapters';
import { opportunitiesHref } from '@/lib/opportunityDrill';
import { saveBlobResponse } from '@/lib/api/download';
import { formatApiError } from '@/lib/api/formatError';
import { formatDate, formatDateTime } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import { useAuth } from '@/contexts/AuthContext';
import { toast } from 'sonner';
import { FiscalPeriodPicker } from '@/components/shared/FiscalPeriodPicker';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  rowLabel, topRollupRows, filterRollupRows, splitRollup,
  availableLenses, resolveLens,
  ROLLUP_CHART_LIMIT, type RollupLens, type RollupRow,
} from '@/lib/forecastRollup';

// Simple ratio of two already-real numbers — null (never 0/∞) when there's
// no target to divide by, matching the "no evidence ⇒ no number" rule used
// for every other honest-absence metric in this app.
const pctOfTarget = (value: number, target: number): number | null =>
  target > 0 ? (value / target) * 100 : null;

// Real response shape from /forecast/quarterly-report
// (src/schemas/target_forecast.py::QuarterlyForecastResponse).
type ForecastRow = {
  salesperson_user_id: string | null;
  // The owner's name, resolved by the SERVER (both period modes send it).
  // This page must never label a row by re-fetching the user directory:
  // that call is sales_manager+, so it 403s for the rep whose own roll-up
  // this is.
  name: string | null;
  target: string | number;
  bob: string | number;
  won_to_date: string | number;
  provisional: string | number;
  in_pipeline: string | number;
  gap: string | number;
};
type ForecastCumulative = {
  target: string | number;
  bob: string | number;
  won_to_date: string | number;
  provisional: string | number;
  in_pipeline: string | number;
  gap: string | number;
};
type QuarterlyForecast = {
  fiscal_year: number;
  quarter: number;
  period_start: string;
  period_end: string;
  rows: ForecastRow[];
  cumulative: ForecastCumulative;
  bob_source_note: string;
};

const asNum = (v: unknown): number => {
  if (typeof v === 'number') return v;
  if (typeof v === 'string') {
    const n = Number(v);
    return Number.isFinite(n) ? n : 0;
  }
  return 0;
};

// The org's CURRENT fiscal (year, quarter) for "now", honoring
// fiscal_year_start_month. Mirrors the backend exactly
// (revenue_guards.fiscal_year_and_period + target_forecast quarter bounds):
// FY is labeled by its start calendar year; Q1 = the first 3 fiscal months
// from start_month. A calendar-FY org (start_month=1) gets the plain calendar
// quarter — e.g. July → FY2026 Q3.
export const currentFiscalPeriod = (startMonth = 1) => {
  const now = new Date();
  const m = now.getMonth() + 1; // 1..12
  const fy = m >= startMonth ? now.getFullYear() : now.getFullYear() - 1;
  const period = ((m - startMonth + 12) % 12) + 1; // 1..12 fiscal-month index
  const q = Math.floor((period - 1) / 3) + 1;       // 1..4 fiscal quarter
  return { fy, q };
};

const Forecasting = () => {
  const nowP = currentFiscalPeriod();
  // Period selector — users need to see prior/next quarters AND the
  // full-year view on this same page. Convention: selQ=0 means "Annual"
  // (routes the fetch to /reports/bob-cockpit which already aggregates
  // annually). Q1-4 use the quarter-scoped endpoint.
  const [selFy, setSelFy] = useState<number>(nowP.fy);
  const [selQ, setSelQ]   = useState<number>(nowP.q);
  // Land on the org's CURRENT fiscal quarter. The initial state assumes a
  // calendar FY (common case — unchanged); once org settings load, correct to
  // the real fiscal quarter for a non-January fiscal year, unless the user has
  // already picked a period.
  const userPickedRef = useRef(false);
  // Region narrowing (Hema, UAT). Server-side, like the cockpit's: the
  // headline, the cumulative breakdown and the roll-up all follow it.
  // `''` = no filter; 'unassigned' = the deals that carry no region.
  //
  // It lives in the URL rather than in component state. As plain state the
  // filter was invisible to the address bar: it could not be shared or
  // bookmarked, and the only way out of a bad selection was a reload that
  // happened to reset it — recovery by accident. In the URL, Back works.
  const [searchParams, setSearchParams] = useSearchParams();
  const regionId = searchParams.get('region_id') ?? '';
  const setRegionId = (id: string) => {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (id) next.set('region_id', id);
      else next.delete('region_id');
      return next;
    }, { replace: true });
  };
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const s = await OrgSettings.get();
        const sm = Number((s as { fiscal_year_start_month?: number }).fiscal_year_start_month) || 1;
        if (cancelled || userPickedRef.current || sm === 1) return;
        const p = currentFiscalPeriod(sm);
        setSelFy(p.fy);
        setSelQ(p.q);
      } catch { /* keep the calendar default */ }
    })();
    return () => { cancelled = true; };
  }, []);
  const state = useRemoteData<QuarterlyForecast>(
    // `regionId` MUST be in the key: without it the cache serves the
    // previous region with no fetch at all — silent and hard to spot.
    ['forecast', 'quarterly', selFy, selQ, regionId || 'all'],
    async () => {
      if (selQ === 0) {
        // Annual view: reshape the BoB cockpit payload into the
        // ForecastData shape ForecastingInner already renders. The
        // cockpit's won_to_date_total is FIRM-only (H-8) and the verbal
        // book arrives separately as won_provisional_total — map both.
        const bob = await ReportsApi.bobCockpit(selFy, regionId || undefined) as unknown as {
          // target_total and gap are NULL when the viewer is region-scoped
          // and no target exists at their scope (RD §F.2 — a company plan
          // cannot be divided by region). `asNum` turns null into 0, so the
          // note has to travel with them or the card reads a confident $0.
          target_total: string | null; bob_total: string; forecast_total: string;
          won_to_date_total: string; won_provisional_total: string;
          gap: string | null; currency: string;
          target_scope_note?: string | null;
          period_start?: string | null; period_end?: string | null;
          by_salesperson: Array<{ salesperson_user_id?: string; name: string;
            target: string; bob: string; forecast: string; won: string;
            won_provisional?: string; gap: string;
          }>;
        };
        return {
          fiscal_year: selFy,
          quarter: 0,
          // The SERVER's fiscal window, not a hardcoded calendar year. This
          // was `${selFy}-01-01`/`-12-31`, which is simply wrong for any org
          // whose fiscal year does not start in January — and the header
          // renders this range (rule 5: no client-side period math).
          period_start: bob.period_start ?? `${selFy}-01-01`,
          period_end: bob.period_end ?? `${selFy}-12-31`,
          bob_source_note: 'Annual view · this ledger is Delivery-owned (Iron Rule 3).',
          target_scope_note: bob.target_scope_note ?? null,
          cumulative: {
            target:      bob.target_total,
            bob:         bob.bob_total,
            won_to_date: bob.won_to_date_total,
            provisional: bob.won_provisional_total ?? '0',
            in_pipeline: bob.forecast_total,
            gap:         bob.gap,
          },
          rows: bob.by_salesperson.map((r) => ({
            salesperson_user_id: r.salesperson_user_id,
            name:        r.name ?? null,
            target:      r.target,
            bob:         r.bob,
            won_to_date: r.won,
            provisional: r.won_provisional ?? '0',
            in_pipeline: r.forecast,
            gap:         r.gap,
          })),
        } as unknown as QuarterlyForecast;
      }
      return Forecast.quarterly(
        selFy, selQ, regionId || undefined,
      ) as Promise<QuarterlyForecast>;
    },
    {
      // Region and period are both in the query key, so changing either used
      // to blank the page: RemoteBoundary swaps the body for a skeleton, the
      // document collapses and the browser clamps scroll to the top. Holding
      // the previous payload keeps the layout steady. The stale window is
      // DIMMED below — it must never be silent.
      keepPrevious: true,
      // The endpoint always returns a payload; treat all-zero cumulative as empty.
      isEmpty: (d) => {
        if (!d || !d.cumulative) return true;
        const c = d.cumulative;
        return (
          asNum(c.target) === 0 &&
          asNum(c.bob) === 0 &&
          asNum(c.won_to_date) === 0 &&
          asNum(c.in_pipeline) === 0 &&
          asNum(c.provisional) === 0
        );
      },
    },
  );
  // BUG-005 — explicit "Recompute" button. Sales leaders expect this after a
  // deal closes to refresh weighted totals without waiting for stale-time.
  const handleRecompute = async () => {
    try {
      await Forecast.recompute();
      state.retry();
      toast.success('Forecast recomputed');
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Recompute failed')
        : 'Recompute failed';
      toast.error(msg);
    }
  };
  // `status: 'empty'` carries NO data (useRemoteData.ts:29), so the header
  // cannot read the period off the payload — it reads page state instead,
  // which is what lets it render in every state. Only the date range needs
  // figures, so only the date range waits for them.
  const payload =
    state.status === 'ok' || state.status === 'partial' ? state.data : null;
  return (
    <div className="space-y-6">
      {/* OUTSIDE the boundary on purpose — see ForecastControls. */}
      <PageHeader
        title={
          <span className="flex items-center gap-2">
            Forecasting
            <span className="rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
              FY {selFy} · {selQ === 0 ? 'Annual' : `Q${selQ}`}
            </span>
          </span>
        }
        description={
          payload
            ? `${formatDate(payload.period_start)} → ${formatDate(payload.period_end)} · Firm Won + probability-weighted open pipeline.`
            : 'Firm Won + probability-weighted open pipeline.'
        }
        actions={
          <ForecastControls
            selFy={selFy} selQ={selQ}
            onPeriodChange={(fy, q) => { userPickedRef.current = true; setSelFy(fy); setSelQ(q); }}
            regionId={regionId}
            onRegionChange={setRegionId}
            onRecompute={handleRecompute}
          />
        }
      />
    {/* While `keepPrevious` holds the last payload, those figures belong to
       the region or period you just LEFT. Dimming says so, and blocking
       pointer events stops a click landing on data about to be replaced.
       The filter bar above is deliberately NOT dimmed: it is how you leave. */}
    <div
      className={
        state.refreshing
          ? 'pointer-events-none opacity-60 transition-opacity'
          : 'transition-opacity'
      }
      aria-busy={state.refreshing}
    >
    <RemoteBoundary
      state={state}
      emptyTitle={regionId ? 'No forecast in this region' : 'No forecast yet'}
      emptyMessage={
        regionId
          ? 'This region has no target, pipeline or bookings for the selected period. Pick another region — or "All regions" — from the filter above.'
          : 'Forecast is computed once you have pipeline data and targets configured. Set targets and promote leads to populate this view.'
      }
    >
      {(d) => (
        <ForecastingInner data={d} regionId={regionId} />
      )}
    </RemoteBoundary>
    </div>
    </div>
  );
};

/**
 * The page's filter bar — period, region, and the two page-level actions.
 *
 * It lives OUT here, beside `RemoteBoundary` rather than inside it, and that
 * placement is the whole point. These controls used to sit in the header of
 * `ForecastingInner`, which only renders when the fetch returns figures.
 * Pick a region with no numbers in it and `isEmpty` is true, the boundary
 * swaps in "No forecast yet", and the region select — the one control that
 * could undo the choice — unmounts with it. The filter trapped the page.
 *
 * The rule this encodes: a control that CHANGES a query must never render
 * inside the result that query produced.
 */
const ForecastControls = ({
  selFy, selQ, onPeriodChange, regionId, onRegionChange, onRecompute,
}: {
  selFy: number;
  selQ: number;
  onPeriodChange: (fy: number, q: number) => void;
  /** `''` = all regions; 'unassigned' = deals carrying no region. */
  regionId: string;
  onRegionChange: (id: string) => void;
  onRecompute: () => void;
}) => {
  // The quarterly payload has NO region axis, so the cockpit trick of
  // deriving options from the payload would leave all four quarter views
  // with an empty dropdown. The catalogue is the only source that works in
  // every period mode. It offers regions with no data in them — which is
  // fine now that picking one is reversible.
  const regionsState = useRemoteData<RemoteRecord[]>(['regions'], async () =>
    (await Regions.list()) as RemoteRecord[]);
  const regionOptions = useMemo(() => {
    const rows =
      regionsState.status === 'ok' || regionsState.status === 'partial'
        ? regionsState.data : [];
    return [
      ...rows.map((x) => ({
        id: String((x as { id?: string }).id ?? ''),
        name: String((x as { name?: string }).name ?? ''),
      })).filter((x) => x.id),
      // NOT in the catalogue, because it is the ABSENCE of a region. On the
      // production book it is the majority of deals, so omitting it would
      // hide more than every real region combined.
      { id: 'unassigned', name: 'Global (Unassigned)' },
    ];
  }, [regionsState]);

  return (
    <div className="flex flex-wrap items-center gap-2">
      {/* Period selector — FY + Annual/Q1-Q4 (0 = Annual, our convention
          for routing to /book-of-business's annual roll-up; Q1-4 hit the
          quarter-scoped /forecast/quarterly-report). */}
      <FiscalPeriodPicker
        fiscalYear={selFy}
        onFiscalYearChange={(fy) => onPeriodChange(fy, selQ)}
        quarter={selQ as 0 | 1 | 2 | 3 | 4}
        onQuarterChange={(q) => onPeriodChange(selFy, q)}
      />
      {/* Region narrowing (Hema, UAT). Server-side: the headline, the
          cumulative breakdown and the roll-up all follow it. The AI brief
          and Top opportunity cannot, and say so where they render. */}
      <select
        aria-label="Filter by region"
        value={regionId || 'all'}
        onChange={(e) => onRegionChange(e.target.value === 'all' ? '' : e.target.value)}
        className={`h-8 rounded-md border bg-background px-2 text-xs outline-none focus:ring-2 focus:ring-ring ${
          regionId ? 'border-primary/40 text-primary' : 'border-input text-muted-foreground'
        }`}
      >
        <option value="all">All regions</option>
        {regionOptions.map((x) => (
          <option key={x.id} value={x.id}>{x.name}</option>
        ))}
      </select>
      <Link
        to="/revenue-attainment"
        className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
        title="Open Revenue Attainment — are we on track to the target?"
      >
        Revenue Attainment
      </Link>
      {/* BUG-005 — manual Recompute */}
      <button
        onClick={onRecompute}
        className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
      >
        <RefreshCw className="h-3.5 w-3.5" /> Recompute
      </button>
    </div>
  );
};

const ForecastingInner = ({
  data, regionId,
}: {
  data: QuarterlyForecast;
  /** `''` = all regions; 'unassigned' = deals carrying no region. */
  regionId: string;
}) => {
  const c = data.cumulative;
  const totalTarget = asNum(c.target);
  const wonToDate = asNum(c.won_to_date);
  const provisional = asNum(c.provisional);
  const inPipeline = asNum(c.in_pipeline);
  const gap = asNum(c.gap);
  // H-8 — achievement is FIRM bookings only. A provisional (verbal) win
  // never inflates Achieved, the gap, or an "Over Target" claim; it is
  // shown as its own labeled line. (This page used to show "Over Target"
  // on the strength of a verbal deal.)
  const totalAchieved = wonToDate;
  const weightedPipeline = inPipeline;

  // Row labels come from the REPORT payload (`row.name`), not from a second
  // request. This page used to fetch the whole user directory to resolve
  // `salesperson_user_id` → name; that endpoint is sales_manager+ gated, the
  // 403 was swallowed by an empty `catch`, and the result was a rep opening
  // their own roll-up and reading "Unknown user" on every line — while the
  // report they were looking at had every name in it already. The server
  // resolves the name next to the number it belongs to, for every role.

  // "Top opportunity" in the At-a-glance panel — the single largest OPEN deal,
  // fetched live (sort=tcv desc, page_size=1). Never a placeholder name: an
  // org with no open pipeline shows an honest absence instead of a fake row.
  const [topOpp, setTopOpp] = useState<{ name: string; value: number; id: string } | null>(null);
  const [topOppLoaded, setTopOppLoaded] = useState(false);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await OpportunitiesApi.list({
          open_only: true, sort: 'tcv', order: 'desc', page_size: 1,
          // Follows the region narrowing rather than naming a deal from
          // somewhere else under a region-scoped heading.
          ...(regionId ? { region_id: regionId } : {}),
        });
        if (cancelled) return;
        const rows = unwrapList(resp, toOpportunity);
        setTopOpp(rows[0] ? { name: rows[0].name, value: rows[0].value, id: rows[0].id } : null);
      } catch {
        setTopOpp(null);
      } finally {
        if (!cancelled) setTopOppLoaded(true);
      }
    })();
    return () => { cancelled = true; };
  }, [regionId]);

  const rowChart = data.rows.map((r) => ({
    name: rowLabel(r),
    salespersonUserId: r.salesperson_user_id,
    target: asNum(r.target),
    achieved: asNum(r.won_to_date),
    provisional: asNum(r.provisional),
    pipeline: asNum(r.in_pipeline),
    gap: asNum(r.gap),
  }));

  return (
    <div className="space-y-6">
      {/* AGT-14 — Shortfall narrative brief. Runs against the current
          fiscal_year + quarter and produces a markdown brief explaining
          where the target is at risk and what to do about it. Especially
          useful in the back half of the quarter. Leads the page — this is
          the "where are we at risk" read, ahead of the raw numbers. */}
      <ShortfallBriefPanel fiscalYear={data.fiscal_year} quarter={data.quarter}
        regionNarrowed={!!regionId} />

      {/* Summary deck — the enterprise-standard MetricCard (rule 12), matching
          Book of Business / Quota Attainment / Regional Performance.
          Gap-to-Target compares against FIRM Won only (H-8)
          only. Including weighted pipeline in the gap calc lets a big
          hopeful funnel mask a real shortfall — the tile would report
          "$0 gap" while achieved sat below target. The tone flips to
          success when achievement actually meets/exceeds quota. */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {(() => {
          // Gap semantics match the Formula Library: target − FIRM
          // bookings. BoB and provisional are their own tiles/lines and
          // never shrink the gap or mint an "Over Target" claim.
          const achievedGap = totalTarget - totalAchieved;
          // No target at this viewer's scope ⇒ no target card and no gap
          // claim. Without this, `asNum(null)` makes totalTarget 0 and the
          // page announces "Target Met" to someone whose target is simply
          // unknown — a stronger wrong answer than the $0 beside it.
          const scopeNote = (data as unknown as { target_scope_note?: string | null })
            .target_scope_note ?? null;
          const gapValue = scopeNote
            ? '—'
            : achievedGap > 0 ? formatCurrency(achievedGap) : formatCurrency(0);
          const gapLabel = scopeNote
            ? 'Gap to Target'
            : achievedGap > 0 ? 'Gap to Target' : achievedGap === 0 ? 'Target Met' : 'Over Target';
          const gapTone: Tone = scopeNote ? 'neutral' : achievedGap > 0 ? 'warning' : 'success';
          const gapAmount = achievedGap < 0 ? -achievedGap : achievedGap;
          return [
            { icon: Target,        label: data.quarter === 0 ? 'Annual Target' : 'Quarterly Target', value: scopeNote ? '—' : formatCurrency(totalTarget), tone: 'primary' as Tone, href: '/revenue-attainment', pct: null,
              info: scopeNote ?? 'The target set for this period in Manage Targets — company-level plus any per-salesperson targets. Not derived from pipeline or bookings.' },
            { icon: CheckCircle2,  label: 'Achieved (Won, firm)',   value: formatCurrency(totalAchieved),    tone: 'success' as Tone, href: '/revenue-attainment', pct: pctOfTarget(totalAchieved, totalTarget),
              info: 'Sum of deal value for opportunities Closed-Won in this period — FIRM bookings only. Provisional (verbally won, unsigned) deals are excluded here and tracked separately as Provisional.' },
            { icon: DollarSign,    label: 'In Pipeline (weighted)', value: formatCurrency(weightedPipeline), tone: 'info' as Tone,    href: opportunitiesHref({ open: true, regionId: regionId || null }), pct: pctOfTarget(weightedPipeline, totalTarget),
              info: 'Sum of (deal value × win probability) across every OPEN opportunity in this period — the probability-weighted pipeline, not the raw open-pipeline total.' },
            { icon: AlertTriangle, label: gapLabel,                 value: scopeNote ? '—' : achievedGap < 0 ? formatCurrency(-achievedGap) : gapValue, tone: gapTone, href: opportunitiesHref({ open: true, regionId: regionId || null }), pct: pctOfTarget(gapAmount, totalTarget),
              info: 'Target − Achieved (firm Won only). Positive = short of target ("Gap to Target"). Once Achieved ≥ Target this flips to "Over Target" and shows the surplus instead. Pipeline is never added in — a big hopeful pipeline can\'t mask a real shortfall.' },
          ];
        })().map((item) => (
          <MetricCard
            key={item.label}
            icon={item.icon}
            tone={item.tone}
            label={item.label}
            value={item.value}
            href={item.href}
            info={item.info}
            sublabel={item.pct != null ? (
              <span className={toneClasses(item.tone).text + ' font-medium'}>
                {item.pct.toFixed(0)}% of target
              </span>
            ) : undefined}
          />
        ))}
      </div>

      {/* Product-surgery (2026-07-12, truth principle): the Delivery "Book of
          Business (committed)" tile showed BobSnapshot.bob_amount, a number with
          no defined metric contract (contracted? delivered? billed?). Removed
          from executive reporting until Delivery publishes an explicit
          definition — matching the Revenue Attainment cockpit. No API/data
          change; the field is simply not displayed. */}

      {/* Cumulative numeric breakdown table.
          The last tile compares TARGET against FIRM Won only (H-8)
          — the deals we've actually booked or near-booked. In-pipeline is
          hopeful weighted revenue and shouldn't count toward "over target"
          because you can't declare victory on deals that haven't closed.
          If achieved >= target → "Target met" (success).
          If achieved < target → "Gap to target" with the shortfall
          (warning). "Over target" only fires when achieved actually
          exceeds the quota, not when pipeline pads the total. */}
      <div className="grid gap-4 lg:grid-cols-3">
        {(() => {
          const achievedGap = totalTarget - wonToDate;  // firm-only (H-8)
          const gapInfo = 'Target − Won to date (firm bookings only). Positive = short of target; zero = met exactly; negative flips this tile to "Over Target" and shows the surplus. Pipeline is never added in.';
          const lastTile = achievedGap > 0
            ? { label: 'Gap to target', value: achievedGap, tone: 'warning' as const, info: gapInfo }
            : achievedGap === 0
              ? { label: 'Target met',    value: 0,           tone: 'success' as const, info: gapInfo }
              : { label: 'Over target',   value: -achievedGap, tone: 'success' as const, info: gapInfo };
          const cumulativeRows = [
            { label: 'Target',      value: totalTarget, tone: 'default' as const, pct: null,
              info: 'The target set for this period in Manage Targets — company-level plus any per-salesperson targets.' },
            { label: 'Won to date', value: wonToDate,   tone: 'default' as const, pct: pctOfTarget(wonToDate, totalTarget),
              info: 'Sum of deal value for opportunities Closed-Won in this period — FIRM bookings only, excluding provisional wins.' },
            { label: 'Provisional', value: provisional, tone: 'default' as const, pct: pctOfTarget(provisional, totalTarget),
              info: 'Sum of deal value for opportunities marked Won provisionally (verbal/unsigned commitments) — tracked separately so it never inflates Won to date or closes the Gap.' },
            { label: 'In pipeline', value: inPipeline,  tone: 'default' as const, pct: pctOfTarget(inPipeline, totalTarget),
              info: 'Sum of (deal value × win probability) across every OPEN opportunity — the probability-weighted pipeline, not the raw open-pipeline total.' },
            { ...lastTile, pct: pctOfTarget(lastTile.value, totalTarget) },
          ];
          return (
        <div className="rounded-xl border border-border bg-card p-5 shadow-card lg:col-span-2">
          <h3 className="mb-4 flex items-center gap-1.5 text-sm font-semibold">
            Cumulative Breakdown
            {/* ONE icon for the whole card, not one per tile — every tile's
                formula in a single popover. */}
            <InfoHint contentClassName="max-w-80">
              <InfoList rows={cumulativeRows} />
            </InfoHint>
          </h3>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-sm">
            {cumulativeRows.map((row) => (
              <div
                key={row.label}
                className={`rounded-lg border p-3 ${
                  row.tone === 'success' ? 'border-success/30 bg-card dark:bg-success/5'
                  : row.tone === 'warning' ? 'border-warning/30 bg-card dark:bg-warning/5'
                  : 'border-border'
                }`}
              >
                <p className="text-xs text-muted-foreground">{row.label}</p>
                <p className={`text-lg font-bold ${
                  row.tone === 'success' ? 'text-success'
                  : row.tone === 'warning' ? 'text-warning'
                  : ''
                }`}>{formatCurrency(row.value)}</p>
                {row.pct != null && (
                  <p className="mt-0.5 text-xs font-medium text-muted-foreground">{row.pct.toFixed(0)}% of target</p>
                )}
              </div>
            ))}
          </div>
        </div>
          );
        })()}

        {/* At a glance — composed ENTIRELY from numbers already real on this
            page (total forecast = achieved + weighted pipeline; coverage =
            simple ratios of those to target) plus one live fetch (the single
            largest open opportunity, by TCV). Nothing here is estimated or
            invented — an org with no target/pipeline/opportunities renders
            an honest "—"/absence rather than a fabricated figure. */}
        {(() => {
          const totalForecast = totalAchieved + weightedPipeline;
          const forecastCoveragePct = pctOfTarget(totalForecast, totalTarget);
          const pipelineCoveragePct = pctOfTarget(weightedPipeline, totalTarget);
          const achievedGap = totalTarget - totalAchieved;
          const gapNode = achievedGap > 0
            ? <span className="text-warning">{formatCurrency(achievedGap)} gap</span>
            : <span className="text-success">
                {achievedGap === 0 ? 'Target met' : `None — over target by ${formatCurrency(-achievedGap)}`}
              </span>;
          const glanceRows = [
            {
              icon: TrendingUp, label: 'Total forecast',
              value: formatCurrency(totalForecast),
              info: 'Achieved (firm Won) + In Pipeline (weighted) — everything booked plus everything still open, weighted by win probability.',
            },
            {
              icon: ShieldCheck, label: 'Forecast coverage',
              value: forecastCoveragePct != null ? `${forecastCoveragePct.toFixed(0)}% of target` : '—',
              info: 'Total forecast ÷ Target × 100 — how many times over target your booked-plus-weighted-pipeline total covers. Shown as "—" when no target is set.',
            },
            {
              icon: BarChart3, label: 'Pipeline coverage',
              value: pipelineCoveragePct != null ? `${pipelineCoveragePct.toFixed(0)}% of target` : '—',
              info: 'In Pipeline (weighted) ÷ Target × 100 — how much of the target the open, probability-weighted pipeline alone covers, on its own (excludes Achieved).',
            },
            {
              icon: Star, label: 'Top opportunity',
              value: !topOppLoaded
                ? <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
                : topOpp
                  ? <Link to={`/deals/${topOpp.id}`} className="text-primary hover:underline">
                      {topOpp.name} · {formatCurrency(topOpp.value)}
                    </Link>
                  : <span className="text-muted-foreground">No open opportunities</span>,
              info: 'The single largest OPEN opportunity by deal value, fetched live (sorted by TCV) — never estimated or a placeholder.',
            },
            {
              icon: AlertCircle, label: 'Largest gap',
              value: gapNode,
              info: 'Target − Achieved (firm Won only). When Achieved meets or exceeds Target, shown as "Target met" / "None — over target by $X" instead of a negative number.',
            },
          ];
          return (
        <div className="rounded-xl border border-border bg-card p-5 shadow-card">
          <h3 className="mb-4 flex items-center gap-1.5 text-sm font-semibold">
            At a glance
            {/* ONE icon for the whole card — every row's formula in a single
                popover, not five separate ones. */}
            <InfoHint contentClassName="max-w-80">
              <InfoList rows={glanceRows} />
            </InfoHint>
          </h3>
          <div className="space-y-3 text-sm">
            {glanceRows.map((row) => (
              <div key={row.label} className="flex items-start justify-between gap-3">
                <span className="inline-flex items-center gap-1.5 text-muted-foreground">
                  <row.icon className="h-3.5 w-3.5" /> {row.label}
                </span>
                <span className="text-right font-medium">{row.value}</span>
              </div>
            ))}
          </div>
        </div>
          );
        })()}
      </div>

      {/* Per-salesperson roll-up — a capped chart over a complete table. */}
      <RollupSection rows={rowChart} />
    </div>
  );
};

/**
 * Per-Salesperson Roll-up.
 *
 * Was ONE vertical bar chart sized `rows.length * 40`, which on an org with a
 * hundred salespeople rendered a 4,000px-tall chart with no search, no sort and
 * no way to compare two people (reported 2026-12-09). Height was never the
 * problem: a bar chart with a hundred categories is not a chart.
 *
 * So the chart answers the question a chart is good at -- "who are the
 * extremes, by this measure" -- over a bounded number of bars, and the TABLE
 * below holds every row, searchable and sortable. The cap is honest because
 * nothing is hidden by it; the table is the reason the cap is allowed to exist
 * at all (CLAUDE.md rule 10: no client-side row caps).
 */
/** Axis + bar labels. `$4.5M` / `$820K` — the old axis formatter was
 *  `$${v / 1000000}M`, which rendered `$0.8200000000000001M`. */
const compactMoney = (v: number): string => {
  const a = Math.abs(v);
  if (a >= 1_000_000) return `$${(v / 1_000_000).toFixed(a >= 10_000_000 ? 0 : 1)}M`;
  if (a >= 1_000) return `$${Math.round(v / 1_000)}K`;
  return `$${Math.round(v)}`;
};

const RollupSection = ({ rows: allRows }: { rows: RollupRow[] }) => {
  const [lens, setLens] = useState<RollupLens>('gap');
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<RollupLens | 'name'>('gap');
  const [desc, setDesc] = useState(true);

  // The company plan is a different PLAN LEVEL, not the biggest salesperson
  // (RD §F.2). It is shown on its own below, never ranked against people.
  const { people: rows, companyPlan } = useMemo(
    () => splitRollup(allRows), [allRows],
  );

  // Only measures somebody actually has. On an org whose plan sits at company
  // level, "Target" and "Gap to target" are 0 for every person — offering them
  // is a control that cannot change what you see.
  const lenses = useMemo(() => availableLenses(rows), [rows]);
  const activeLens = resolveLens(rows, lens);

  const capped = rows.length > ROLLUP_CHART_LIMIT;
  const chartRows = useMemo(
    () => {
      if (!activeLens) return [];
      const ranked = capped ? topRollupRows(rows, activeLens) : rows;
      // ONE measure per view. The old chart stacked Won + Provisional +
      // Pipeline and put Target beside them, so on data where three of the
      // four are zero it drew one blue bar under a four-colour legend
      // promising a breakdown it never showed. The breakdown lives in the
      // table below, where columns can actually be compared.
      return ranked.map((r) => ({ ...r, value: r[activeLens] }));
    },
    [rows, activeLens, capped],
  );
  const tableRows = useMemo(
    () => filterRollupRows(rows, query, sort, desc),
    [rows, query, sort, desc],
  );

  const lensLabel = lenses.find((l) => l.key === activeLens)?.label ?? '';

  // Click a bar (or a name) and land on THAT person's deals. Before this,
  // `/opportunities` read no owner param at all, so there was nowhere for the
  // link to go -- the roll-up could tell you someone had $4.4M in pipeline and
  // then leave you to find it by hand.
  const navigate = useNavigate();
  const dealsHref = (r: RollupRow, won: boolean) =>
    won
      ? opportunitiesHref({ ownerUserId: r.salespersonUserId, filter: 'closed_won' })
      : opportunitiesHref({ ownerUserId: r.salespersonUserId, open: true });
  const openDeals = (r?: RollupRow) => {
    // The won lens leads to won deals; every other lens is about open
    // pipeline. A link that shows a different population than the bar it came
    // from is the failure `opportunityDrill` exists to prevent.
    if (r?.salespersonUserId) navigate(dealsHref(r, activeLens === 'achieved'));
  };

  const sortBy = (key: RollupLens | 'name') => {
    if (sort === key) { setDesc((d) => !d); return; }
    setSort(key);
    // Names read A-Z; money reads biggest-first. Defaulting both the same way
    // makes one of them useless on the first click.
    setDesc(key !== 'name');
  };

  const columns: { key: RollupLens | 'name'; label: string }[] = [
    { key: 'name', label: 'Salesperson' },
    { key: 'target', label: 'Target' },
    { key: 'achieved', label: 'Won (firm)' },
    { key: 'provisional', label: 'Provisional' },
    { key: 'pipeline', label: 'In pipeline' },
    { key: 'gap', label: 'Gap' },
  ];

  if (rows.length === 0) {
    return (
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <h3 className="mb-4 text-sm font-semibold">Per-Salesperson Roll-up</h3>
        <p className="py-8 text-center text-xs text-muted-foreground">
          No per-salesperson rows in this quarter.
          {companyPlan && (
            // The company plan alone is not an empty quarter, and saying
            // nothing about it would hide the only row that HAS a target.
            <>
              {' '}The {formatCurrency(companyPlan.target)} target for this
              period is held at company level, not against individuals.
            </>
          )}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">
            Per-Salesperson Roll-up
            <span className="ml-2 font-normal text-muted-foreground">
              {/* Says WHICH rows these are and BY WHAT, in the heading, rather
                  than leaving a reader to assume a top-15 chart is the whole
                  org — or to guess what the bars measure from a legend. */}
              {capped && `top ${ROLLUP_CHART_LIMIT} of ${rows.length}`}
              {capped && activeLens && ' · '}
              {activeLens && `by ${lenses.find((l) => l.key === activeLens)?.label.toLowerCase()}`}
            </span>
          </h3>
          {/* Only lenses somebody has data for. A single remaining lens needs
              no control: there is nothing to choose between. */}
          {lenses.length > 1 && (
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              Showing
              <select
                value={activeLens ?? ''}
                onChange={(e) => setLens(e.target.value as RollupLens)}
                className="rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground"
                data-testid="rollup-lens"
              >
                {lenses.map((l) => (
                  <option key={l.key} value={l.key}>{l.label}</option>
                ))}
              </select>
            </label>
          )}
        </div>
        {companyPlan && (
          // NOT a bar, and not sorted with the people. It is a different plan
          // LEVEL (RD §F.2 -- levels reconcile, never sum), so charting it
          // beside individuals would both dwarf them and invite reading the
          // org's plan as one person's. Shown rather than dropped: it often
          // holds the only target in the period.
          <div
            data-testid="rollup-company-plan"
            className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed border-border bg-muted/30 px-3 py-2 text-xs"
          >
            <span className="font-medium text-foreground">
              Company plan
              <span className="ml-2 font-normal text-muted-foreground">
                a different plan level — not ranked with individuals
              </span>
            </span>
            <span className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums text-muted-foreground">
              <span>Target <b className="text-foreground">{formatCurrency(companyPlan.target)}</b></span>
              <span>Won <b className="text-foreground">{formatCurrency(companyPlan.achieved)}</b></span>
              <span>Pipeline <b className="text-foreground">{formatCurrency(companyPlan.pipeline)}</b></span>
              <span>
                Gap{' '}
                <b className={companyPlan.gap > 0 ? 'text-destructive' : 'text-foreground'}>
                  {formatCurrency(companyPlan.gap)}
                </b>
              </span>
            </span>
          </div>
        )}
        {!activeLens ? (
          // No measure has a value for anyone. Say so, rather than draw an
          // empty chart under a legend promising four series.
          <p className="py-8 text-center text-xs text-muted-foreground">
            No bookings, pipeline or per-person targets in this period.
          </p>
        ) : (
          <ResponsiveContainer width="100%" height={Math.max(240, chartRows.length * 44)}>
            <BarChart
              data={chartRows}
              layout="vertical"
              margin={{ left: 8, right: 72, top: 4, bottom: 4 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" horizontal={false} />
              <XAxis
                type="number" tick={{ fontSize: 11 }}
                stroke="hsl(var(--muted-foreground))"
                tickFormatter={(v) => compactMoney(v)}
              />
              <YAxis
                type="category" dataKey="name" tick={{ fontSize: 11 }}
                stroke="hsl(var(--muted-foreground))" width={130}
              />
              <Tooltip
                cursor={{ fill: 'hsl(var(--muted))', fillOpacity: 0.35 }}
                contentStyle={{ background: 'hsl(var(--card))', border: '1px solid hsl(var(--border))', borderRadius: '8px', fontSize: '12px' }}
                formatter={(value: number) => [formatCurrency(value), lensLabel]}
              />
              {/* ONE measure, ONE colour, and no legend. Four colours said
                  nothing here: three of the four series were zero for every
                  person, so the palette described a breakdown the chart did
                  not contain. The heading names the measure instead, and the
                  value sits on the bar so nobody has to read it off an axis. */}
              <Bar
                dataKey="value"
                fill="hsl(var(--chart-1))"
                radius={[0, 4, 4, 0]}
                maxBarSize={22}
                cursor="pointer"
                onClick={(d: { payload?: RollupRow }) => openDeals(d?.payload)}
              >
                <LabelList
                  dataKey="value" position="right"
                  className="fill-muted-foreground"
                  fontSize={11}
                  formatter={(v: number) => compactMoney(v)}
                />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        )}
      </div>

      {/* EVERY row. This is what makes the chart's cap honest — the chart
          narrows a view, it never removes a person from the page. */}
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">
            All salespeople
            <span className="ml-2 font-normal text-muted-foreground">
              {query.trim()
                ? `${tableRows.length} of ${rows.length}`
                : `${rows.length}`}
            </span>
          </h3>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search name…"
            aria-label="Search salespeople"
            data-testid="rollup-search"
            className="w-48 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground placeholder:text-muted-foreground"
          />
        </div>
        {tableRows.length === 0 ? (
          <p className="py-6 text-center text-xs text-muted-foreground">
            No salesperson matches “{query}”.
          </p>
        ) : (
          // Scrolls with a sticky header rather than paging: the rows are
          // already all in hand, and paging a complete payload only adds a
          // second place a reader can lose someone.
          <div className="max-h-[28rem] overflow-auto rounded-md border border-border">
            <table className="w-full text-sm">
              <thead className="sticky top-0 z-10 bg-muted/90 text-xs uppercase text-muted-foreground backdrop-blur">
                <tr>
                  {columns.map((c) => (
                    <th
                      key={c.key}
                      className={`px-3 py-2 font-medium ${c.key === 'name' ? 'text-left' : 'text-right'}`}
                    >
                      <button
                        type="button"
                        onClick={() => sortBy(c.key)}
                        className="inline-flex items-center gap-1 hover:text-foreground"
                        aria-label={`Sort by ${c.label}`}
                      >
                        {c.label}
                        {sort === c.key && (
                          <span aria-hidden className="text-[10px]">{desc ? '▼' : '▲'}</span>
                        )}
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {tableRows.map((r) => (
                  <tr key={r.name} className="border-t border-border hover:bg-accent/40">
                    <td className="px-3 py-2 font-medium text-foreground">
                      {/* The name goes to this person's OPEN pipeline — the
                          question a roll-up row raises. Won has its own link
                          below rather than sharing one, because they are
                          different populations. */}
                      <Link
                        to={dealsHref(r, false)}
                        className="hover:text-primary hover:underline"
                      >
                        {r.name}
                      </Link>
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatCurrency(r.target)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {r.achieved > 0 ? (
                        <Link to={dealsHref(r, true)} className="hover:text-primary hover:underline">
                          {formatCurrency(r.achieved)}
                        </Link>
                      ) : formatCurrency(r.achieved)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                      {formatCurrency(r.provisional)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {r.pipeline > 0 ? (
                        <Link to={dealsHref(r, false)} className="hover:text-primary hover:underline">
                          {formatCurrency(r.pipeline)}
                        </Link>
                      ) : formatCurrency(r.pipeline)}
                    </td>
                    {/* Gap is the number this page exists for, so it carries
                        the only colour in the table — and only when it is a
                        real shortfall. */}
                    <td className={`px-3 py-2 text-right font-medium tabular-nums ${r.gap > 0 ? 'text-destructive' : 'text-muted-foreground'}`}>
                      {formatCurrency(r.gap)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};

// ─── AGT-14 Shortfall Brief panel ─────────────────────────────────────────
// On-demand narrative brief: where the target is at risk, recommended
// actions to close the gap. Markdown-only output (no JSON parsing).

const ShortfallBriefPanel = ({
  fiscalYear, quarter, regionNarrowed = false,
}: {
  fiscalYear: number;
  quarter: number;
  /** True when the page is narrowed to a region. AGT-14 runs against the
   *  WHOLE org and its stored decision has no region dimension, so the brief
   *  cannot follow the filter. Generated prose describing the org while the
   *  numbers above it describe one region is the worst form of this
   *  contradiction — it is argued, not just displayed — so it says so. */
  regionNarrowed?: boolean;
}) => {
  const { user } = useAuth();
  const [loading, setLoading] = useState(false);
  const [brief, setBrief] = useState<string | null>(null);
  const [ranAt, setRanAt] = useState<string | null>(null);
  const [loadingCached, setLoadingCached] = useState(false);
  // Auto-load the org's last AGT-14 brief. AGT-14 ran against the entire
  // org so the same brief is meaningful for everyone viewing this page.
  // Note: AGT-14 doesn't store fiscal_year/quarter in _meta the same way
  // AGT-08/15 do; we surface the cached result whatever quarter it was
  // computed for, since the user usually re-runs anyway after navigating
  // the period selector.
  useEffect(() => {
    if (!user?.org_id) return;
    let cancelled = false;
    setBrief(null);
    setRanAt(null);
    setLoadingCached(true);
    (async () => {
      try {
        const dec = await DecisionsApi.latest('AGT-14', 'organizations', user.org_id) as
          | { output?: { brief_markdown?: string }; created_at?: string }
          | null;
        if (cancelled) return;
        if (dec && dec.output?.brief_markdown) {
          setBrief(dec.output.brief_markdown);
          setRanAt(dec.created_at ?? null);
        }
      } catch { /* leave empty state */ }
      finally { if (!cancelled) setLoadingCached(false); }
    })();
    return () => { cancelled = true; };
  }, [user?.org_id, fiscalYear, quarter]);
  // AGT-14 is quarter-scoped (the API requires quarter 1–4). In the Annual
  // view quarter is 0, which previously posted `quarter: 0` → 422 → "failed".
  const quarterScoped = quarter >= 1 && quarter <= 4;
  const run = async () => {
    if (!quarterScoped) {
      toast.error('Pick a specific quarter (Q1–Q4) to generate a shortfall brief.');
      return;
    }
    setLoading(true);
    setBrief(null);
    try {
      const resp = await AgentsApi.shortfallBrief({ fiscal_year: fiscalYear, quarter }) as {
        output?: { brief_markdown?: string };
      };
      setBrief(resp.output?.brief_markdown ?? '(agent returned no brief)');
      setRanAt(new Date().toISOString());
      toast.success('Shortfall brief ready — saved automatically');
    } catch (err) {
      toast.error(formatApiError(err, 'Shortfall brief failed'));
    } finally {
      setLoading(false);
    }
  };
  // A REAL file straight into the browser's Downloads — not the print
  // dialog (that version needed the user to manually pick "Save as PDF"
  // and click Save). The backend renders the SAME stored decision text
  // (`shortfall_brief_pdf.render_shortfall_brief_pdf`), so this can never
  // drift from what's on screen; saved via `saveBlobResponse`, the one
  // canonical blob-to-disk helper (rule 12).
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const downloadPdf = async () => {
    if (!brief) return;
    setDownloadingPdf(true);
    try {
      const resp = await AgentsApi.shortfallBriefPdf(fiscalYear, quarter);
      saveBlobResponse(resp, `shortfall-brief-fy${fiscalYear}-q${quarter}.pdf`);
    } catch (err) {
      toast.error(formatApiError(err, 'Could not download the PDF'));
    } finally {
      setDownloadingPdf(false);
    }
  };
  // The ENTIRE card is the dropdown (not just the brief text): closed, it's
  // a single compact blue bar; opened, everything — the Generate/Regenerate
  // action, the brief, the refreshed timestamp — lives in an OVERLAY
  // (Popover, rule 10: shadcn overlays only) that floats above the page and
  // scrolls internally, never pushing the KPI cards below it down.
  const [open, setOpen] = useState(false);
  const generateBtn = (
    <button
      onClick={(e) => { e.stopPropagation(); setOpen(true); run(); }}
      disabled={loading || !quarterScoped}
      title={quarterScoped ? undefined : 'Select a quarter (Q1–Q4) — the shortfall brief is quarter-scoped'}
      className="inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary/10 px-3 py-1.5 text-xs font-medium text-primary hover:bg-primary/20 disabled:opacity-50"
    >
      {loading ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Generating…</> : <><Sparkles className="h-3.5 w-3.5" /> {brief ? 'Regenerate brief' : 'Generate brief'}</>}
    </button>
  );
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        {/* A plain div, not a <button> — the Generate/Regenerate action now
            lives ON this bar (not inside the dropdown), and a <button>
            can't nest another <button>. stopPropagation on that nested
            button keeps it from also toggling the dropdown. */}
        <div
          role="button"
          tabIndex={0}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') setOpen((o) => !o); }}
          className="flex w-full cursor-pointer items-center justify-between rounded-xl border border-primary/30 bg-card p-5 text-left transition-colors hover:bg-primary/5 dark:bg-primary/5"
        >
          <span className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" />
            <span className="text-sm font-semibold">Target-vs-Pipeline Shortfall Brief</span>
          </span>
          <span className="flex items-center gap-3 text-xs text-muted-foreground">
            {/* Nothing to drop down to until a brief exists — show ONLY the
                action that produces one, no chevron, no status filler. */}
            {!brief ? generateBtn : (
              <>
                {ranAt && <span>Last refreshed <span className="font-medium text-foreground/80">{formatDateTime(ranAt)}</span></span>}
                {generateBtn}
                <ChevronDown className={`h-4 w-4 text-primary transition-transform ${open ? 'rotate-180' : ''}`} />
              </>
            )}
          </span>
        </div>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-[var(--radix-popover-trigger-width)] max-h-[70vh] overflow-y-auto border-primary/30 p-5"
        // Radix renders this in a PORTAL to <body>, outside the page's own
        // scroll container (<main>, AppLayout.tsx) — so once this panel's own
        // scroll is exhausted, the wheel event has no scrollable ANCESTOR
        // left to bubble to and just stops. Forward the remaining delta to
        // <main> by hand so scrolling past the bottom (or above the top)
        // continues scrolling the page instead of dead-ending.
        onWheel={(e) => {
          const el = e.currentTarget;
          const atTop = el.scrollTop <= 0;
          const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
          if ((e.deltaY < 0 && atTop) || (e.deltaY > 0 && atBottom)) {
            document.querySelector('main')?.scrollBy({ top: e.deltaY });
          }
        }}
      >
        <div className="mb-3 flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold">Target-vs-Pipeline Shortfall Brief</h3>
            {regionNarrowed && (
              <p className="mt-0.5 text-xs text-warning">
                Covers the whole organisation — this brief is not narrowed by
                the selected region.
              </p>
            )}
          </div>
          {brief && (
            <button
              onClick={downloadPdf}
              disabled={downloadingPdf}
              title="Download this brief as a PDF"
              className="inline-flex items-center gap-1.5 rounded-md border border-border px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-50"
            >
              {downloadingPdf ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />} Download PDF
            </button>
          )}
        </div>
        {!brief && !loading && loadingCached && (
          <p className="text-xs italic text-muted-foreground inline-flex items-center gap-1.5">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading saved shortfall brief…
          </p>
        )}
        {!brief && !loading && !loadingCached && (
          <p className="text-xs italic text-muted-foreground">
            Click <span className="font-medium">Generate brief</span> to ask the agent for a "where are we at risk and what should we do about it" narrative for FY {fiscalYear} · Q{quarter}. Result auto-saves.
          </p>
        )}
        {loading && (
          <p className="text-xs italic text-muted-foreground">
            Agent is reading targets + pipeline + commits and drafting a brief. Usually 10-30 seconds.
          </p>
        )}
        {brief && (
          <div className="space-y-2">
            {/* Rendered through the shared Markdown renderer (rule 12 — one
                canonical component); AGT-14 emits markdown, so raw `#`/`**`
                must never reach the user. No whitespace-pre-wrap here: the
                renderer emits real blocks and pre-wrap would double the gaps. */}
            <Markdown text={brief} className="text-xs leading-relaxed text-foreground/90" />
            {ranAt && (
              <p className="border-t border-primary/30 pt-2 text-xs italic text-muted-foreground">
                Last refreshed <span className="font-medium not-italic text-foreground/80">{formatDateTime(ranAt)}</span> · click <span className="font-medium not-italic">Regenerate brief</span> to refresh
              </p>
            )}
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
};

export default Forecasting;
