/**
 * LeadAnalyticsDrawer — a full-screen, real-data Lead Analytics dashboard.
 *
 * Opened from the Leads toolbar's "Lead analytics" button. Reads the leads
 * list once (include_terminal so the funnel + conversion reflect the full
 * lifecycle) and derives EVERY number by direct count — no estimates, no fake
 * AI. All charts are hand-built (CSS bars + an SVG donut) so there is no
 * external chart dependency (CSP-safe, inline only).
 *
 * Interactive: a time-range filter, four facet dropdowns (Owner / Region /
 * Source / Status), and click-to-filter on every KPI and chart. Each chart
 * cross-filters — it shows its own dimension across the OTHER active filters —
 * while the KPI row and the table below reflect the fully-filtered set.
 */
import { useEffect, useMemo, useState } from 'react';
import { BarChart3, X, Link2, Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Leads as LeadsApi } from '@/lib/api/endpoints';
import { fetchAllPages } from '@/lib/api/fetchAllPages';
import { formatApiError } from '@/lib/api/formatError';
import { formatDate } from '@/lib/format';

type LeadRow = {
  id: string;
  subject: string;
  status: string;
  source_channel: string | null;
  mql_status: string | null;
  sql_status: string | null;
  owner_name: string | null;
  region_name: string | null;
  account_name: string | null;
  converted_opportunity_id: string | null;
  created_at: string | null;
};

// Lifecycle statuses in funnel order, with the label + bar colour used across
// the KPI row and the Status-distribution chart.
const STATUS_META: { code: string; label: string; kpi: string; bar: string }[] = [
  { code: 'new',                label: 'New',          kpi: 'New',         bar: 'bg-foreground/50' },
  { code: 'attempting_contact', label: 'Contacting',   kpi: 'Contacting',  bar: 'bg-warning' },
  { code: 'engaged',            label: 'Engaged',      kpi: 'Engaged',     bar: 'bg-success' },
  { code: 'qualified',          label: 'Qualified',    kpi: 'Qualified',   bar: 'bg-info' },
  { code: 'converted',          label: 'Converted',    kpi: 'Converted',   bar: 'bg-primary' },
  { code: 'disqualified',       label: 'Disqualified', kpi: 'Lost',        bar: 'bg-destructive' },
];

// Status chip tones — mirror the Leads list grid (LeadsGrid STATUS_TONE) so the
// drilled table reads exactly like the list page.
const STATUS_CHIP: Record<string, string> = {
  new: 'bg-info/10 text-info',
  attempting_contact: 'bg-warning/10 text-warning',
  engaged: 'bg-warning/10 text-warning',
  qualified: 'bg-success/10 text-success',
  converted: 'bg-primary/10 text-primary',
  disqualified: 'bg-destructive/10 text-destructive',
};

// Conversion-funnel drill map: each stage → the grid facet that scopes the
// leads which reached it. `null` (New) clears the filter (all leads). MQL/SQL
// use their gate facets; Qualified spans qualified+converted (multi-value CSV).
const FUNNEL_DRILL: Record<string, { key: string; value: string } | null> = {
  new: null,
  mql: { key: 'mql_status', value: 'approved' },
  sql: { key: 'sql_status', value: 'approved' },
  qualified: { key: 'status', value: 'qualified,converted' },
  converted: { key: 'status', value: 'converted' },
};

// Categorical palette for the source donut (readable on both themes).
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

const monthKey = (iso: string | null): string => (iso ? iso.slice(0, 7) : '');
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
        <text x="70" y="84" textAnchor="middle" className="fill-muted-foreground text-[9px]">leads</text>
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

export const LeadAnalyticsDrawer = ({
  open, onClose, onOpen, onFilterGrid, gridFacets,
}: {
  open: boolean;
  onClose: () => void;
  onOpen: (id: string) => void;
  /** STATUS deck/count clicks filter the grid below via this (single facet). */
  onFilterGrid: (facets: Record<string, string>) => void;
  /** The grid's current external facets — drives the active-state highlight. */
  gridFacets: Record<string, string>;
}) => {
  const [rows, setRows] = useState<LeadRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Non-null => the walk hit its cap; carries the true total so the UI can
  // say it is showing part of the book instead of implying otherwise.
  const [truncated, setTruncated] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);

  const [time, setTime] = useState('all');
  const [customFrom, setCustomFrom] = useState('');
  const [customTo, setCustomTo] = useState('');
  // Analytical filters (dropdowns + chart clicks) — these DRIVE the KPI cards +
  // charts (the analytical scope). Region/Source/Month chart clicks toggle here.
  const [filters, setFilters] = useState({ owner: '', region: '', source: '', status: '', month: '' });
  const setF = (k: keyof typeof filters, v: string) => setFilters((f) => ({ ...f, [k]: v }));
  const toggleF = (k: keyof typeof filters, v: string) => setF(k, filters[k] === v ? '' : v);
  // STATUS deck/count clicks filter the GRID below (not the charts). Single
  // active grid filter; clicking the active one again clears it.
  const toggleGridStatus = (code: string) =>
    onFilterGrid(gridFacets.status === code ? {} : { status: code });

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true); setError(null);
    (async () => {
      try {
        const all = await fetchAllPages<LeadRow>(
          ({ page, page_size }) => LeadsApi.list({ include_terminal: true, page, page_size }) as Promise<{ items?: LeadRow[]; total?: number }>,
        );
        if (!cancelled) {
          // The POPULATION, not the first page: every KPI, chart and
          // breakdown below is computed from these rows, and a
          // page_size=200 fetch made all of them stop at 200.
          setRows(all.items);
          setTruncated(all.truncated ? all.total : null);
        }
      } catch (err) {
        if (!cancelled) setError(formatApiError(err, 'Could not load lead analytics'));
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [open]);

  // Esc closes; lock background scroll while open.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const bounds = useMemo(() => rangeBounds(time, customFrom, customTo), [time, customFrom, customTo]);

  const view = useMemo(() => {
    const base = rows ?? [];
    const inRange = (l: LeadRow): boolean => {
      if (!bounds.from && !bounds.to) return true;
      if (!l.created_at) return false;
      const t = Date.parse(l.created_at);
      if (!Number.isFinite(t)) return false;
      if (bounds.from && t < bounds.from.getTime()) return false;
      if (bounds.to && t >= bounds.to.getTime()) return false;
      return true;
    };
    // Apply the time window + every active DROPDOWN facet EXCEPT the excluded
    // dimension (so each chart shows its own axis across the other filters —
    // real cross-filtering). `null` = the analytical scope (drives KPI + charts).
    const apply = (exclude: keyof typeof filters | null): LeadRow[] =>
      base.filter((l) =>
        inRange(l) &&
        (exclude === 'owner' || !filters.owner || (l.owner_name ?? '—') === filters.owner) &&
        (exclude === 'region' || !filters.region || (l.region_name ?? '—') === filters.region) &&
        (exclude === 'source' || !filters.source || (l.source_channel ?? 'unknown') === filters.source) &&
        (exclude === 'month' || !filters.month || monthKey(l.created_at) === filters.month) &&
        (exclude === 'status' || !filters.status || l.status === filters.status));

    // The analytical scope — the KPI cards, ratio, and charts are all computed
    // from THIS. Clicking a card/chart (the drill) does not touch it, so the
    // cards never collapse on a click.
    const scope = apply(null);
    const count = (list: LeadRow[], pred: (l: LeadRow) => boolean) => list.filter(pred).length;

    // Distinct dropdown options come from the whole (time-filtered) base so you
    // can always pick any value.
    const timed = base.filter(inRange);
    const distinct = (get: (l: LeadRow) => string) =>
      [...new Set(timed.map(get))].filter(Boolean).sort();

    // KPI counts — the stable status overview (from the analytical scope).
    const kpis = STATUS_META.map((s) => ({ ...s, n: count(scope, (l) => l.status === s.code) }));
    const converted = count(scope, (l) => l.status === 'converted');
    const lost = count(scope, (l) => l.status === 'disqualified');
    const decided = converted + lost;

    // Status distribution (cross-filter: exclude 'status' so all statuses show).
    const statusView = apply('status');
    const statusRows = STATUS_META
      .map((s) => ({ ...s, n: count(statusView, (l) => l.status === s.code) }))
      .filter((s) => s.n > 0)
      .sort((a, b) => b.n - a.n);

    // Owner / Region / Source cross-filtered views.
    const ownerRows = distinctAgg(apply('owner'), (l) => l.owner_name ?? '—');
    const regionRows = distinctAgg(apply('region'), (l) => l.region_name ?? '—');
    const sourceRows = distinctAgg(apply('source'), (l) => l.source_channel ?? 'unknown');

    // Creation trend by month (over the analytical scope).
    const monthMap = new Map<string, number>();
    for (const l of scope) { const k = monthKey(l.created_at); if (k) monthMap.set(k, (monthMap.get(k) ?? 0) + 1); }
    const monthRows = [...monthMap.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([key, n]) => ({ key, n }));

    // Conversion funnel (analytical scope) — reached-stage counts.
    const funnel = [
      { key: 'new', label: 'New', n: scope.length },
      { key: 'mql', label: 'MQL', n: count(scope, (l) => l.mql_status === 'approved') },
      { key: 'sql', label: 'SQL', n: count(scope, (l) => l.sql_status === 'approved') },
      { key: 'qualified', label: 'Qualified', n: count(scope, (l) => l.status === 'qualified' || l.status === 'converted') },
      { key: 'converted', label: 'Converted', n: converted },
    ];

    return {
      scope, total: scope.length, kpis, converted, lost, decided,
      statusRows, ownerRows, regionRows, sourceRows, monthRows, funnel,
      owners: distinct((l) => l.owner_name ?? '—'),
      regions: distinct((l) => l.region_name ?? '—'),
      sources: distinct((l) => l.source_channel ?? 'unknown'),
      baseTotal: base.length,
    };
  }, [rows, bounds, filters]);

  const activeChips = (Object.entries(filters) as [keyof typeof filters, string][])
    .filter(([, v]) => v)
    .map(([k, v]) => ({ k, label: k === 'month' ? monthLabel(v) : humanize(v), key: k }));

  if (!open) return null;

  const successPct = view.decided > 0 ? Math.round((view.converted / view.decided) * 100) : 0;
  const failedPct = view.decided > 0 ? 100 - successPct : 0;
  const maxOwner = Math.max(1, ...view.ownerRows.map((r) => r.n));
  const maxRegion = Math.max(1, ...view.regionRows.map((r) => r.n));
  const maxStatus = Math.max(1, ...view.statusRows.map((r) => r.n));
  const maxMonth = Math.max(1, ...view.monthRows.map((r) => r.n));
  const funnelMax = Math.max(1, ...view.funnel.map((r) => r.n));

  const copyLink = () => {
    navigator.clipboard?.writeText(window.location.href).then(
      () => toast.success('Link copied'),
      () => toast.error('Could not copy link'),
    );
  };

  return (
    <div className="rounded-xl border border-border bg-card shadow-card">
      {/* Header — inline (renders in place of the grid, in the same window). */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-4 py-3 lg:px-6">
        <div className="flex items-center gap-2">
          <BarChart3 className="h-5 w-5 text-primary" />
          <h2 className="text-lg font-semibold">Lead analytics</h2>
          <span className="hidden text-sm text-muted-foreground sm:inline">Filter a time or click any lead metric — the table below is filtered too</span>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" onClick={copyLink} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-accent">
            <Link2 className="h-4 w-4" /> Copy link
          </button>
          <button type="button" aria-label="Back to leads list" onClick={onClose} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-accent">
            <X className="h-4 w-4" /> Back to list
          </button>
        </div>
      </div>

      <div className="space-y-4 p-4 lg:p-6">
        {loading && <div className="flex items-center gap-2 py-16 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" /> Loading lead analytics…</div>}
        {error && !loading && <div className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">{error}</div>}

        {truncated !== null && (
          /* Honest at the boundary: the walk is capped, so when it stops early
             SAY the numbers cover part of the book. Silence here would let a
             partial figure read as a total — the very bug this file just
             fixed, reintroduced at a larger scale. */
          <div className="mx-4 mb-3 rounded-lg border border-warning/40 bg-warning/5 px-3 py-2 text-xs text-muted-foreground">
            Showing the most recent <span className="font-medium text-foreground">{rows?.length ?? 0}</span>
            {' '}of <span className="font-medium text-foreground">{truncated}</span> leads.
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

            {/* Facet dropdowns */}
            <div className="flex flex-wrap items-center gap-2">
              <FacetSelect label="Owner" value={filters.owner} options={view.owners} onChange={(v) => setF('owner', v)} />
              <FacetSelect label="Region" value={filters.region} options={view.regions} onChange={(v) => setF('region', v)} />
              <FacetSelect label="Source" value={filters.source} options={view.sources} render={humanize} onChange={(v) => setF('source', v)} />
              <FacetSelect label="Status" value={filters.status} options={STATUS_META.map((s) => s.code)} render={humanize} onChange={(v) => setF('status', v)} />
            </div>

            {/* Viewing context */}
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted-foreground">Viewing</span>
              {activeChips.length === 0 ? (
                <span className="font-medium text-foreground">All leads · company-wide</span>
              ) : (
                <>
                  {activeChips.map((c) => (
                    <button key={c.key} type="button" onClick={() => setF(c.k, '')}
                      className="inline-flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-xs font-medium text-primary">
                      {humanize(String(c.k))}: {c.label} <X className="h-3 w-3" />
                    </button>
                  ))}
                  <button type="button" onClick={() => setFilters({ owner: '', region: '', source: '', status: '' })}
                    className="text-xs text-muted-foreground hover:text-foreground hover:underline">Clear all</button>
                </>
              )}
              <span className="ml-auto text-xs text-muted-foreground">Showing analytics for {view.total} of {view.baseTotal} leads</span>
            </div>

            {/* KPI row — clicking a card filters the TABLE below (a drill); it
                does not recompute the cards, so the others never collapse. */}
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
              <KpiCard label="Total leads" value={view.total} active={!gridFacets.status} onClick={() => onFilterGrid({})} highlight />
              {view.kpis.map((k) => (
                <KpiCard key={k.code} label={k.kpi} value={k.n} active={gridFacets.status === k.code} onClick={() => toggleGridStatus(k.code)} />
              ))}
            </div>

            {/* Success / failed ratio */}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl border border-border bg-card px-4 py-2 text-sm shadow-card">
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-success" /> Success ratio <b className="tabular-nums">{successPct}%</b></span>
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full bg-destructive" /> Failed ratio <b className="tabular-nums">{failedPct}%</b></span>
              <span className="text-muted-foreground">of {view.decided} decided leads · {view.converted} won / {view.lost} lost</span>
            </div>

            {/* Charts grid */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <Panel title="Lead creation trend" hint="Click a month to filter">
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

              <Panel title="Owner performance" hint="Click an owner to filter">
                {view.ownerRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.ownerRows.map((r) => (
                      <HBar key={r.key} label={r.key} count={r.n} max={maxOwner} colorClass="bg-foreground/70"
                        active={filters.owner === r.key} onClick={() => toggleF('owner', r.key)} />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Region performance" hint="Click a region to filter">
                {view.regionRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.regionRows.map((r) => (
                      <HBar key={r.key} label={r.key} count={r.n} max={maxRegion} colorClass="bg-info"
                        active={filters.region === r.key} onClick={() => toggleF('region', r.key)} />
                    ))}
                  </div>
                )}
              </Panel>

              <Panel title="Lead source breakdown" hint="Share of created leads">
                <Donut segments={view.sourceRows.map((r, i) => ({
                  key: r.key, label: humanize(r.key), count: r.n, color: DONUT_COLORS[i % DONUT_COLORS.length],
                  active: filters.source === r.key, onClick: () => toggleF('source', r.key),
                }))} />
              </Panel>

              <Panel title="Conversion funnel" hint="Click a stage to filter the leads table below">
                {view.total === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.funnel.map((f) => {
                      // Each funnel stage drills the grid to the leads that
                      // reached it (New = clear). MQL/SQL map to their gate
                      // facets; Qualified spans qualified+converted (multi-value).
                      const drill = FUNNEL_DRILL[f.key];
                      const active = drill
                        ? gridFacets[drill.key] === drill.value
                        : Object.keys(gridFacets).length === 0;
                      const onClick = drill
                        ? () => onFilterGrid(gridFacets[drill.key] === drill.value ? {} : { [drill.key]: drill.value })
                        : () => onFilterGrid({});
                      return (
                        <HBar key={f.key} label={f.label} count={f.n} max={funnelMax} colorClass="bg-success"
                          active={active} onClick={onClick} />
                      );
                    })}
                  </div>
                )}
              </Panel>

              <Panel title="Status distribution" hint="Click a status to filter">
                {view.statusRows.length === 0 ? <Empty /> : (
                  <div className="space-y-1">
                    {view.statusRows.map((s) => (
                      <HBar key={s.code} label={s.label} count={s.n} max={maxStatus} colorClass={s.bar}
                        active={gridFacets.status === s.code} onClick={() => toggleGridStatus(s.code)} />
                    ))}
                  </div>
                )}
              </Panel>
            </div>

            {/* The tabular data is the REAL leads grid rendered BELOW this
                panel — a STATUS deck/count click filters it (via externalFacets),
                so there is no separate table here. */}
            <p className="rounded-lg border border-border bg-card px-3 py-2 text-xs text-muted-foreground">
              Click a <span className="font-medium text-foreground">status</span> deck or bar to filter the leads table below.
              Owner / region / source / month clicks narrow these charts.
            </p>

            <p className="text-xs text-muted-foreground">Computed from your {view.baseTotal} most recent leads. No estimates — every number is a direct count.</p>
          </>
        )}
      </div>
    </div>
  );
};

// Aggregate a list into { key, n } rows sorted desc, used by the owner/region/
// source bar charts.
function distinctAgg(list: LeadRow[], get: (l: LeadRow) => string) {
  const m = new Map<string, number>();
  for (const l of list) { const k = get(l) || '—'; m.set(k, (m.get(k) ?? 0) + 1); }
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
  label: string; value: number; active?: boolean; onClick?: () => void; highlight?: boolean;
}) => (
  <button type="button" onClick={onClick}
    className={`rounded-xl border p-3 text-left transition-colors ${
      active ? 'border-primary bg-primary/10' : highlight ? 'border-border bg-secondary' : 'border-border bg-card hover:bg-accent'
    }`}>
    <p className="truncate text-[11px] uppercase tracking-wide text-muted-foreground">{label}</p>
    <p className="mt-1 truncate text-2xl font-bold tabular-nums">{value}</p>
  </button>
);

const Empty = () => <p className="py-6 text-sm text-muted-foreground">No leads in this view.</p>;

export default LeadAnalyticsDrawer;
