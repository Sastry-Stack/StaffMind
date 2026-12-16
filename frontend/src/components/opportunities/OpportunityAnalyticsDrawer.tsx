/**
 * OpportunityAnalyticsDrawer — a real-data Opportunity Analytics dashboard.
 *
 * Opened from the Opportunities List toolbar's "Opportunity analytics" button.
 * Mirrors LeadAnalyticsDrawer: it reads the opportunity list ONCE
 * (the WHOLE list, walked page by page — see fetchAllPages; it used to read
 * one 200-row page and every metric silently stopped there — mapped through
 * the shared `toOpportunity` adapter so every
 * number is real backend data) and derives EVERY metric by direct count / sum
 * — no estimates, no fake AI. All charts are hand-built (CSS bars + an SVG
 * donut) so there is no external chart dependency (CSP-safe, inline only).
 *
 * Renders INLINE (a card ABOVE the real grid), not a fixed overlay. Interactive:
 * a time-range filter, facet dropdowns (Region / Rating / Engagement), and
 * click-to-drill on every KPI and chart.
 *   • STAGE deck/bar clicks + OWNER bar clicks filter the GRID below via
 *     `onFilterGrid` (stage → grid `stage`, owner → grid `owner_user_id`) — opps
 *     carry `ownerUserId`, so owner→grid is possible here (unlike leads).
 *   • Region / Rating / Engagement / Month clicks narrow the CHARTS only
 *     (local cross-filters); each chart shows its own dimension across the
 *     OTHER active local filters.
 * The tabular data is the REAL grid rendered below — there is no mini-table.
 */
import { useEffect, useMemo, useState } from 'react';
import { BarChart3, X, Link2, Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Opportunities as OpportunitiesApi } from '@/lib/api/endpoints';
import { toOpportunity, unwrapList } from '@/lib/api/adapters';
import { fetchAllPages } from '@/lib/api/fetchAllPages';
import { formatApiError } from '@/lib/api/formatError';
import { formatCurrencyShort } from '@/lib/format';
import type { Opportunity } from '@/lib/types';

// Stage overview in lifecycle order. `code` is the adapter's `Opportunity.stage`
// (the 4 open stages + closed_won / closed_lost); `grid` is the value handed to
// the grid facet (open stages pass through; closed_won→'won', closed_lost→
// 'lost' — the grid maps those onto ?close_outcome). `bar` is the DS token used
// on the KPI/bar. Note: closed_won here counts BOTH firm + provisional wins,
// while the grid's 'won' facet resolves to firm close_outcome=won — an honest,
// documented nuance (the analytics scope is the full 200-row snapshot).
const STAGE_META: { code: Opportunity['stage']; grid: string; label: string; bar: string }[] = [
  { code: 'qualifying', grid: 'qualifying', label: 'Qualifying', bar: 'bg-foreground/50' },
  { code: 'developing', grid: 'developing', label: 'Developing', bar: 'bg-info' },
  { code: 'proposing',  grid: 'proposing',  label: 'Proposing',  bar: 'bg-warning' },
  { code: 'closing',    grid: 'closing',    label: 'Closing',    bar: 'bg-primary' },
  { code: 'closed_won', grid: 'won',        label: 'Won',        bar: 'bg-success' },
  { code: 'closed_lost', grid: 'lost',      label: 'Lost',       bar: 'bg-destructive' },
];

// Categorical palette for the engagement donut (readable on both themes).
const DONUT_COLORS = ['#7c5cff', '#2f9e6f', '#d9a441', '#3b82c4', '#c65b3c', '#8a8f2e', '#b0553f', '#556b2f'];

const TIME_PRESETS: { key: string; label: string }[] = [
  { key: 'all', label: 'All time' },
  { key: 'today', label: 'Today' },
  { key: 'yesterday', label: 'Yesterday' },
  { key: 'week', label: 'This Week' },
  { key: 'lastweek', label: 'Last Week' },
  { key: 'month', label: 'This Month' },
  { key: 'lastmonth', label: 'Last Month' },
  { key: 'quarter', label: 'This Quarter' },
  { key: 'year', label: 'This Year' },
  { key: 'lastyear', label: 'Last Year' },
  { key: 'custom', label: 'Custom' },
];

const humanize = (s: string | null | undefined) =>
  (s || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) || '—';

const monthKey = (iso: string | null | undefined): string => (iso ? iso.slice(0, 7) : '');
const monthLabel = (key: string): string => {
  const [y, m] = key.split('-').map(Number);
  if (!y || !m) return key;
  return new Date(y, m - 1, 1).toLocaleString(undefined, { month: 'short', year: '2-digit' });
};

// Resolve a preset into [from, to) Date bounds (null = unbounded).
const rangeBounds = (preset: string, from: string, to: string): { from: Date | null; to: Date | null } => {
  const now = new Date();
  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const addDays = (d: Date, n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  switch (preset) {
    case 'today': return { from: startOfDay(now), to: addDays(startOfDay(now), 1) };
    case 'yesterday': return { from: addDays(startOfDay(now), -1), to: startOfDay(now) };
    case 'week': { const d = startOfDay(now); const ws = addDays(d, -((d.getDay() + 6) % 7)); return { from: ws, to: addDays(ws, 7) }; }
    case 'lastweek': { const d = startOfDay(now); const ws = addDays(d, -((d.getDay() + 6) % 7)); return { from: addDays(ws, -7), to: ws }; }
    case 'month': return { from: new Date(now.getFullYear(), now.getMonth(), 1), to: new Date(now.getFullYear(), now.getMonth() + 1, 1) };
    case 'lastmonth': return { from: new Date(now.getFullYear(), now.getMonth() - 1, 1), to: new Date(now.getFullYear(), now.getMonth(), 1) };
    case 'quarter': { const q = Math.floor(now.getMonth() / 3); return { from: new Date(now.getFullYear(), q * 3, 1), to: new Date(now.getFullYear(), q * 3 + 3, 1) }; }
    case 'year': return { from: new Date(now.getFullYear(), 0, 1), to: new Date(now.getFullYear() + 1, 0, 1) };
    case 'lastyear': return { from: new Date(now.getFullYear() - 1, 0, 1), to: new Date(now.getFullYear(), 0, 1) };
    case 'custom': return { from: from ? new Date(from) : null, to: to ? addDays(new Date(to), 1) : null };
    default: return { from: null, to: null };
  }
};

// ── Small chart primitives ──────────────────────────────────────────────────

const HBar = ({ label, count, max, colorClass, active, onClick }: {
  label: string; count: number; max: number; colorClass: string; active?: boolean; onClick?: () => void;
}) => {
  const pct = max > 0 ? Math.round((count / max) * 100) : 0;
  return (
    <button
      type="button"
      onClick={onClick}
      className={`group grid w-full grid-cols-[8rem_1fr_3rem] items-center gap-2 rounded px-1 py-0.5 text-left ${onClick ? 'hover:bg-accent' : 'cursor-default'} ${active ? 'bg-accent' : ''}`}
    >
      <span className="truncate text-sm text-foreground" title={label}>{label}</span>
      <span className="h-2.5 overflow-hidden rounded-full bg-secondary">
        <span className={`block h-full rounded-full ${colorClass} ${active ? '' : 'opacity-90'}`} style={{ width: `${Math.max(pct, count > 0 ? 3 : 0)}%` }} />
      </span>
      <span className="text-right text-sm tabular-nums text-muted-foreground">{count}</span>
    </button>
  );
};

const Donut = ({ segments }: { segments: { key: string; label: string; count: number; color: string; active: boolean; onClick: () => void }[] }) => {
  const total = segments.reduce((s, x) => s + x.count, 0);
  const r = 52; const C = 2 * Math.PI * r; let offset = 0;
  return (
    <div className="flex items-center gap-5">
      <svg viewBox="0 0 140 140" className="h-32 w-32 shrink-0">
        <g transform="rotate(-90 70 70)">
          {total === 0 && <circle cx="70" cy="70" r={r} fill="none" stroke="var(--secondary, #e5e5e5)" strokeWidth="16" />}
          {total > 0 && segments.map((s) => {
            const len = (s.count / total) * C;
            const dash = `${len} ${C - len}`;
            const el = (
              <circle key={s.key} cx="70" cy="70" r={r} fill="none" stroke={s.color} strokeWidth="16"
                strokeDasharray={dash} strokeDashoffset={-offset}
                opacity={s.active || segments.every((x) => !x.active) ? 1 : 0.35}
                onClick={s.onClick} style={{ cursor: 'pointer' }} />
            );
            offset += len;
            return el;
          })}
        </g>
        <text x="70" y="66" textAnchor="middle" className="fill-foreground text-[18px] font-bold" style={{ fontVariantNumeric: 'tabular-nums' }}>{total}</text>
        <text x="70" y="84" textAnchor="middle" className="fill-muted-foreground text-[9px]">deals</text>
      </svg>
      <div className="min-w-0 flex-1 space-y-1">
        {segments.map((s) => (
          <button key={s.key} type="button" onClick={s.onClick}
            className={`flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-sm hover:bg-accent ${s.active ? 'bg-accent' : ''}`}>
            <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: s.color }} />
            <span className="flex-1 truncate text-foreground">{s.label}</span>
            <span className="tabular-nums text-muted-foreground">{total > 0 ? Math.round((s.count / total) * 100) : 0}%</span>
          </button>
        ))}
      </div>
    </div>
  );
};

const Panel = ({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) => (
  <section className="rounded-xl border border-border bg-card p-4 shadow-card">
    <h3 className="text-sm font-semibold text-foreground">{title}</h3>
    {hint && <p className="mb-3 text-xs text-muted-foreground">{hint}</p>}
    {!hint && <div className="mb-3" />}
    {children}
  </section>
);

// ── Main dashboard ───────────────────────────────────────────────────────────

export const OpportunityAnalyticsDrawer = ({
  open, onClose, onOpen, onFilterGrid, gridFacets,
}: {
  open: boolean;
  onClose: () => void;
  /** Open a deal (parent navigates to /deals/:id). */
  onOpen: (id: string) => void;
  /** STAGE / OWNER deck/bar clicks filter the grid below via this (single facet). */
  onFilterGrid: (facets: Record<string, string>) => void;
  /** The grid's current external facets — drives the active-state highlight. */
  gridFacets: Record<string, string>;
}) => {
  const [rows, setRows] = useState<Opportunity[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Non-null => the page walk hit its cap; carries the true total so the UI
  // can say it is showing part of the book rather than implying otherwise.
  const [truncated, setTruncated] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);

  const [time, setTime] = useState('all');
  const [customFrom, setCustomFrom] = useState('');
  const [customTo, setCustomTo] = useState('');
  // Analytical (local) filters — dropdowns + Region/Rating/Engagement/Month
  // chart clicks. These DRIVE the KPI cards + charts (the analytical scope).
  // Stage + owner do NOT live here — they filter the grid below (onFilterGrid).
  const [filters, setFilters] = useState({ region: '', heat: '', engagement: '', month: '' });
  const setF = (k: keyof typeof filters, v: string) => setFilters((f) => ({ ...f, [k]: v }));
  const toggleF = (k: keyof typeof filters, v: string) => setF(k, filters[k] === v ? '' : v);
  // STAGE / OWNER clicks filter the GRID below (not the charts). Single active
  // grid filter; clicking the active one again clears it (mirrors leads).
  const toggleGridFacet = (key: string, val: string) =>
    onFilterGrid(gridFacets[key] === val ? {} : { [key]: val });

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true); setError(null);
    (async () => {
      try {
        // The POPULATION, not the first page. Every metric below is a direct
        // count or sum over these rows, so a page_size=200 fetch capped every
        // one of them: a 483-deal book reported 200 deals, and the stage/owner/
        // month breakdowns split 200 instead of 483.
        const all = await fetchAllPages<unknown>(
          ({ page, page_size }) => OpportunitiesApi.list({ page, page_size })
            .then((r) => r as { items?: unknown[]; total?: number }),
        );
        if (!cancelled) {
          setRows(all.items.map((row) => toOpportunity(row as never)));
          setTruncated(all.truncated ? all.total : null);
        }
      } catch (err) {
        if (!cancelled) setError(formatApiError(err, 'Could not load opportunity analytics'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [open]);

  // Esc closes.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const bounds = useMemo(() => rangeBounds(time, customFrom, customTo), [time, customFrom, customTo]);

  const view = useMemo(() => {
    const base = rows ?? [];
    const inRange = (o: Opportunity): boolean => {
      if (!bounds.from && !bounds.to) return true;
      if (!o.createdAt) return false;
      const t = Date.parse(o.createdAt);
      if (!Number.isFinite(t)) return false;
      if (bounds.from && t < bounds.from.getTime()) return false;
      if (bounds.to && t >= bounds.to.getTime()) return false;
      return true;
    };
    // Apply the time window + every active local facet EXCEPT the excluded
    // dimension (so each chart shows its own axis across the other filters —
    // real cross-filtering). `null` = the analytical scope (KPI + charts).
    const apply = (exclude: keyof typeof filters | null): Opportunity[] =>
      base.filter((o) =>
        inRange(o) &&
        (exclude === 'region' || !filters.region || (o.region || 'Global') === filters.region) &&
        (exclude === 'heat' || !filters.heat || (o.heat || 'unrated') === filters.heat) &&
        (exclude === 'engagement' || !filters.engagement || (o.engagementType || 'unset') === filters.engagement) &&
        (exclude === 'month' || !filters.month || monthKey(o.createdAt) === filters.month));

    const scope = apply(null);
    const count = (list: Opportunity[], pred: (o: Opportunity) => boolean) => list.filter(pred).length;
    const sum = (list: Opportunity[], pred: (o: Opportunity) => boolean) =>
      list.reduce((s, o) => s + (pred(o) ? (o.value || 0) : 0), 0);

    const timed = base.filter(inRange);
    const distinct = (get: (o: Opportunity) => string) =>
      [...new Set(timed.map(get))].filter(Boolean).sort();

    const isOpenStage = (o: Opportunity) => o.stage !== 'closed_won' && o.stage !== 'closed_lost';

    // KPI counts — per-stage overview + TCV totals (from the analytical scope).
    const kpis = STAGE_META.map((s) => ({ ...s, n: count(scope, (o) => o.stage === s.code) }));
    const openTcv = sum(scope, isOpenStage);
    const wonTcv = sum(scope, (o) => o.stage === 'closed_won');
    const won = count(scope, (o) => o.stage === 'closed_won');
    const lost = count(scope, (o) => o.stage === 'closed_lost');
    const decided = won + lost;

    // Stage distribution (analytical scope; every stage bar shows).
    const stageRows = STAGE_META
      .map((s) => ({ ...s, n: count(scope, (o) => o.stage === s.code) }))
      .filter((s) => s.n > 0)
      .sort((a, b) => b.n - a.n);

    // Owner performance — grouped by ownerUserId (the grid drill key), labelled
    // by name. Deals without an ownerUserId are grouped under a non-clickable
    // "Unassigned" bucket (no id to filter the grid by).
    const ownerMap = new Map<string, { id: string; name: string; n: number }>();
    for (const o of scope) {
      const id = o.ownerUserId || '';
      const key = id || '__unassigned__';
      const name = o.owner || 'Unassigned';
      const cur = ownerMap.get(key);
      if (cur) cur.n += 1;
      else ownerMap.set(key, { id, name, n: 1 });
    }
    const ownerRows = [...ownerMap.values()].sort((a, b) => b.n - a.n);

    // Region / Rating / Engagement cross-filtered views (local drills).
    const regionRows = distinctAgg(apply('region'), (o) => o.region || 'Global');
    const heatRows = distinctAgg(apply('heat'), (o) => o.heat || 'unrated');
    const engagementRows = distinctAgg(apply('engagement'), (o) => o.engagementType || 'unset');

    // Creation trend by month (over the analytical scope).
    const monthMap = new Map<string, number>();
    for (const o of scope) { const k = monthKey(o.createdAt); if (k) monthMap.set(k, (monthMap.get(k) ?? 0) + 1); }
    const monthRows = [...monthMap.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([key, n]) => ({ key, n }));

    return {
      scope, total: scope.length, kpis, openTcv, wonTcv, won, lost, decided,
      stageRows, ownerRows, regionRows, heatRows, engagementRows, monthRows,
      regions: distinct((o) => o.region || 'Global'),
      heats: distinct((o) => o.heat || 'unrated'),
      engagements: distinct((o) => o.engagementType || 'unset'),
      baseTotal: base.length,
    };
  }, [rows, bounds, filters]);

  const activeChips = (Object.entries(filters) as [keyof typeof filters, string][])
    .filter(([, v]) => v)
    .map(([k, v]) => ({ k, label: k === 'month' ? monthLabel(v) : humanize(v), key: k }));

  if (!open) return null;

  const successPct = view.decided > 0 ? Math.round((view.won / view.decided) * 100) : 0;
  const failedPct = view.decided > 0 ? 100 - successPct : 0;
  const maxOwner = Math.max(1, ...view.ownerRows.map((r) => r.n));
  const maxRegion = Math.max(1, ...view.regionRows.map((r) => r.n));
  const maxHeat = Math.max(1, ...view.heatRows.map((r) => r.n));
  const maxStage = Math.max(1, ...view.stageRows.map((r) => r.n));
  const maxMonth = Math.max(1, ...view.monthRows.map((r) => r.n));

  const copyLink = () => {
    navigator.clipboard?.writeText(window.location.href).then(
      () => toast.success('Link copied'),
      () => toast.error('Could not copy link'),
    );
  };

  return (
    <div className="rounded-xl border border-border bg-card shadow-card">
      {/* Header — inline (renders above the grid, in the same window). */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3 lg:px-6">
        <div className="flex items-center gap-2">
          <BarChart3 className="h-5 w-5 text-primary" />
          <h2 className="text-lg font-semibold">Opportunity analytics</h2>
          <span className="hidden text-sm text-muted-foreground sm:inline">Filter a time or click any deal metric — the table below is filtered too</span>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={copyLink} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-accent">
            <Link2 className="h-4 w-4" /> Copy link
          </button>
          <button type="button" aria-label="Back to opportunities list" onClick={onClose} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-accent">
            <X className="h-4 w-4" /> Back to list
          </button>
        </div>
      </div>

      <div className="space-y-4 p-4 lg:p-6">
        {loading && <div className="flex items-center gap-2 py-16 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" /> Loading opportunity analytics…</div>}
        {error && !loading && <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">{error}</div>}

        {truncated !== null && (
          /* Honest at the boundary: the walk is capped, so when it stops early
             SAY the numbers cover part of the book. Silence here would let a
             partial figure read as a total — the very bug this file just
             fixed, reintroduced at a larger scale. */
          <div className="mx-4 mb-3 rounded-lg border border-warning/40 bg-warning/5 px-3 py-2 text-xs text-muted-foreground">
            Showing the most recent <span className="font-medium text-foreground">{rows?.length ?? 0}</span>
            {' '}of <span className="font-medium text-foreground">{truncated}</span> deals.
            Narrow the date range for figures that cover everything.
          </div>
        )}
        {!loading && !error && rows && (
          <>
            {/* Time presets */}
            <div className="flex flex-wrap items-center gap-1.5">
              {TIME_PRESETS.map((p) => (
                <button key={p.key} type="button" onClick={() => setTime(p.key)}
                  className={`rounded-full px-3 py-1 text-xs font-medium ${time === p.key ? 'bg-foreground text-background' : 'border border-border text-muted-foreground hover:bg-accent'}`}>
                  {p.label}
                </button>
              ))}
              {time === 'custom' && (
                <span className="ml-1 inline-flex items-center gap-1.5">
                  <input type="date" value={customFrom} onChange={(e) => setCustomFrom(e.target.value)} className="h-8 rounded-lg border border-input bg-background px-2 text-xs" />
                  <span className="text-xs text-muted-foreground">→</span>
                  <input type="date" value={customTo} onChange={(e) => setCustomTo(e.target.value)} className="h-8 rounded-lg border border-input bg-background px-2 text-xs" />
                </span>
              )}
            </div>

            {/* Facet dropdowns — local (chart-scope) filters. */}
            <div className="flex flex-wrap items-center gap-2">
              <FacetSelect label="Region" value={filters.region} options={view.regions} onChange={(v) => setF('region', v)} />
              <FacetSelect label="Deal Heat" value={filters.heat} options={view.heats} render={humanize} onChange={(v) => setF('heat', v)} />
              <FacetSelect label="Engagement" value={filters.engagement} options={view.engagements} render={humanize} onChange={(v) => setF('engagement', v)} />
            </div>

            {/* Viewing context */}
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted-foreground">Viewing</span>
              {activeChips.length === 0 ? (
                <span className="font-medium text-foreground">All opportunities · company-wide</span>
              ) : (
                <>
                  {activeChips.map((c) => (
                    <button key={c.key} type="button" onClick={() => setF(c.k, '')}
                      className="inline-flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
                      {humanize(String(c.k))}: {c.label} <X className="h-3 w-3" />
                    </button>
                  ))}
                  <button type="button" onClick={() => setFilters({ region: '', heat: '', engagement: '', month: '' })}
                    className="text-xs text-muted-foreground hover:text-foreground hover:underline">Clear all</button>
                </>
              )}
              <span className="ml-auto text-xs text-muted-foreground">Showing analytics for {view.total} of {view.baseTotal} deals</span>
            </div>

            {/* KPI row — a STAGE card click filters the grid below (a drill); it
                does not recompute the cards, so the others never collapse.
                Matches the Leads analytics KPI row (Total + per-stage), 7 cols. */}
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
              <KpiCard label="Total deals" value={view.total} active={!gridFacets.stage && !gridFacets.owner_user_id} onClick={() => onFilterGrid({})} highlight />
              {view.kpis.map((k) => (
                <KpiCard key={k.code} label={k.label} value={k.n} active={gridFacets.stage === k.grid} onClick={() => toggleGridFacet('stage', k.grid)} />
              ))}
            </div>

            {/* TCV totals — read-only money tiles on their own row so the
                currency has room to render (short form, e.g. $800K). */}
            <div className="grid grid-cols-2 gap-2 sm:max-w-md">
              <KpiCard label="Open TCV" value={formatCurrencyShort(view.openTcv)} highlight />
              <KpiCard label="Won TCV" value={formatCurrencyShort(view.wonTcv)} highlight />
            </div>

            {/* Win / loss ratio — identical layout to the Leads analytics bar. */}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-border bg-card px-4 py-2 text-sm shadow-card">
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-success" /> Win ratio <b className="tabular-nums">{successPct}%</b></span>
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-destructive" /> Loss ratio <b className="tabular-nums">{failedPct}%</b></span>
              <span className="text-muted-foreground">of {view.decided} decided deals · {view.won} won / {view.lost} lost</span>
            </div>

            {/* Charts grid */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <Panel title="Deal creation trend" hint="Click a month to narrow the charts">
                {view.monthRows.length === 0 ? <Empty /> : (
                  <div className="flex h-40 items-end gap-3 pt-2">
                    {view.monthRows.map((m) => (
                      <button key={m.key} type="button" onClick={() => toggleF('month', m.key)}
                        className="group flex flex-1 flex-col items-center justify-end gap-1">
                        <span className="text-xs tabular-nums text-muted-foreground">{m.n}</span>
                        <span className={`w-full max-w-[3rem] rounded-t ${!filters.month || filters.month === m.key ? 'bg-primary' : 'bg-primary/40'} group-hover:bg-primary`}
                          style={{ height: `${Math.max((m.n / maxMonth) * 120, m.n > 0 ? 6 : 0)}px` }} />
                        <span className="text-xs text-muted-foreground">{monthLabel(m.key)}</span>
                      </button>
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Stage distribution" hint="Click a stage to filter the deals table below">
                {view.stageRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.stageRows.map((s) => (
                      <HBar key={s.code} label={s.label} count={s.n} max={maxStage} colorClass={s.bar}
                        active={gridFacets.stage === s.grid} onClick={() => toggleGridFacet('stage', s.grid)} />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Owner performance" hint="Click an owner to filter the deals table below">
                {view.ownerRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.ownerRows.map((r) => (
                      <HBar key={r.id || r.name} label={r.name} count={r.n} max={maxOwner} colorClass="bg-foreground/70"
                        active={!!r.id && gridFacets.owner_user_id === r.id}
                        onClick={r.id ? () => toggleGridFacet('owner_user_id', r.id) : undefined} />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Region performance" hint="Click a region to narrow the charts">
                {view.regionRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.regionRows.map((r) => (
                      <HBar key={r.key} label={r.key} count={r.n} max={maxRegion} colorClass="bg-info"
                        active={filters.region === r.key} onClick={() => toggleF('region', r.key)} />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Deal Heat breakdown" hint="Click a deal heat to narrow the charts">
                {view.heatRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.heatRows.map((r) => (
                      <HBar key={r.key} label={humanize(r.key)} count={r.n} max={maxHeat} colorClass="bg-warning"
                        active={filters.heat === r.key} onClick={() => toggleF('heat', r.key)} />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Engagement type" hint="Share of deals by commercial model">
                <Donut segments={view.engagementRows.map((r, i) => ({
                  key: r.key, label: humanize(r.key), count: r.n, color: DONUT_COLORS[i % DONUT_COLORS.length],
                  active: filters.engagement === r.key, onClick: () => toggleF('engagement', r.key),
                }))} />
              </Panel>
            </div>

            {/* The tabular data is the REAL opportunities grid rendered BELOW —
                a STAGE / OWNER deck/bar click filters it (via externalFacets),
                so there is no separate table here. */}
            <p className="rounded-lg border border-border bg-card px-3 py-2 text-xs text-muted-foreground">
              Click a <span className="font-medium text-foreground">stage</span> deck/bar or an <span className="font-medium text-foreground">owner</span> bar to filter the deals table below.
              Region / rating / engagement / month clicks narrow these charts.
            </p>

            <p className="text-xs text-muted-foreground">Computed from your {view.baseTotal} most recent opportunities. No estimates — every number is a direct count or TCV sum.</p>
          </>
        )}
      </div>
    </div>
  );
};

// Aggregate a list into { key, n } rows sorted desc, used by the region/rating/
// engagement charts.
function distinctAgg(list: Opportunity[], get: (o: Opportunity) => string) {
  const m = new Map<string, number>();
  for (const o of list) { const k = get(o) || '—'; m.set(k, (m.get(k) ?? 0) + 1); }
  return [...m.entries()].sort((a, b) => b[1] - a[1]).map(([key, n]) => ({ key, n }));
}

const FacetSelect = ({ label, value, options, onChange, render }: {
  label: string; value: string; options: string[]; onChange: (v: string) => void; render?: (v: string) => string;
}) => (
  <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}
    className={`h-8 rounded-lg border px-2.5 text-sm outline-none focus:ring-2 focus:ring-ring ${value ? 'border-primary/40 bg-primary/5 text-primary' : 'border-border bg-background text-muted-foreground'}`}>
    <option value="">{label}: All</option>
    {options.map((o) => <option key={o} value={o}>{render ? render(o) : o}</option>)}
  </select>
);

const KpiCard = ({ label, value, active, onClick, highlight }: {
  label: string; value: number | string; active?: boolean; onClick?: () => void; highlight?: boolean;
}) => (
  <button type="button" onClick={onClick} disabled={!onClick}
    className={`min-w-0 rounded-xl border p-3 text-left transition-colors ${!onClick ? 'cursor-default' : ''} ${
      active ? 'border-primary bg-primary/10' : highlight ? 'border-border bg-secondary' : 'border-border bg-card hover:bg-accent'
    }`}>
    <p className="truncate text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
    <p className="mt-1 truncate text-2xl font-bold tabular-nums">{value}</p>
  </button>
);

const Empty = () => <p className="py-6 text-sm text-muted-foreground">No deals in this view.</p>;

export default OpportunityAnalyticsDrawer;
