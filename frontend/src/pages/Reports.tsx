import { useEffect, useState } from 'react';
import { PageHeader } from '@/components/enterprise';
import { motion } from 'framer-motion';
import {
  BarChart, Bar, AreaChart, Area, PieChart, Pie, Cell,
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend
} from 'recharts';
import { formatCurrency, formatDate, formatDateTime } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import { Download, Calendar, Filter, Sparkles, Loader2 } from 'lucide-react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Reports as ReportsApi,
  Exports,
  type ExportFormat,
  Agents as AgentsApi,
  Decisions as DecisionsApi,
} from '@/lib/api/endpoints';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import { saveBlobResponse, unpackBlobError } from '@/lib/api/download';
import { formatApiError } from '@/lib/api/formatError';
import { useAuth } from '@/contexts/AuthContext';
import { toast } from 'sonner';

const tooltipStyle = {
  background: 'hsl(var(--card))',
  border: '1px solid hsl(var(--border))',
  borderRadius: '8px',
  fontSize: '12px',
};

const asNum = (v: unknown): number => {
  if (typeof v === 'number') return v;
  if (typeof v === 'string') {
    const n = Number(v);
    return Number.isFinite(n) ? n : 0;
  }
  return 0;
};

// ─── Subsection: Pipeline trend (sourced from sales-leader-dashboard) ──────

type PipelineByMonthRow = { month?: string; expected?: string; weighted?: string };

const PipelineTrendPanel = ({ period }: { period: string }) => {
  // BUG-009 — include period in the queryKey so the MTD/QTD/YTD toggle
  // actually refetches. The backend doesn't honor a period param yet, but
  // when it does this is the call site that flips it on.
  const state = useRemoteData(
    ['reports', 'sales-leader-dashboard', 'trend', period],
    () => ReportsApi.salesLeaderDashboard(),
    {
      isEmpty: (d) => {
        const arr = (d as { pipeline_by_month?: PipelineByMonthRow[] })?.pipeline_by_month;
        if (!Array.isArray(arr) || arr.length === 0) return true;
        return arr.every((r) => asNum(r.expected) === 0 && asNum(r.weighted) === 0);
      },
    },
  );
  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-card">
      <h3 className="mb-4 text-sm font-semibold">Pipeline Trend (expected vs weighted, current FY)</h3>
      <RemoteBoundary
        state={state}
        emptyTitle="No trend data"
        emptyMessage="No pipeline movements recorded yet. Once deals start moving stages, the trend chart will populate."
      >
        {(d) => {
          const series = ((d as { pipeline_by_month?: PipelineByMonthRow[] }).pipeline_by_month ?? []).map((r) => ({
            month: r.month ?? '',
            expected: asNum(r.expected),
            weighted: asNum(r.weighted),
          }));
          return (
            <ResponsiveContainer width="100%" height={280}>
              <BarChart data={series}>
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                <XAxis dataKey="month" tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" />
                <YAxis tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" tickFormatter={(v) => `$${v / 1_000_000}M`} />
                <Tooltip contentStyle={tooltipStyle} formatter={(v: number) => [formatCurrency(v)]} />
                <Legend />
                <Bar dataKey="expected" fill="hsl(var(--chart-1))" radius={[4, 4, 0, 0]} barSize={16} name="Expected" />
                <Bar dataKey="weighted" fill="hsl(142,76%,36%)" radius={[4, 4, 0, 0]} barSize={16} name="Weighted" />
              </BarChart>
            </ResponsiveContainer>
          );
        }}
      </RemoteBoundary>
    </div>
  );
};

// ─── Subsection: Win/Loss reasons ──────────────────────────────────────────

type WinLossPayload = {
  by_win_reason?: Record<string, number>;
  by_loss_reason?: Record<string, number>;
  by_reason?: Record<string, number>; // legacy loss-only alias
};

const WinLossPanel = ({ period }: { period: string }) => {
  const state = useRemoteData(
    ['reports', 'win-loss', period],
    () => ReportsApi.winLoss(),
    {
      // Empty only when NEITHER side has reasons — the old check looked at
      // loss reasons alone and claimed "no data" beside real wins.
      isEmpty: (d) => {
        const r = d as WinLossPayload;
        const losses = Object.keys(r?.by_loss_reason ?? r?.by_reason ?? {});
        const wins = Object.keys(r?.by_win_reason ?? {});
        return losses.length === 0 && wins.length === 0;
      },
    },
  );
  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-card">
      <h3 className="mb-4 text-sm font-semibold">Win/Loss Reason Analysis</h3>
      <RemoteBoundary
        state={state}
        emptyTitle="No win/loss reasons yet"
        emptyMessage="Close deals with a win or loss reason and the analysis will populate here."
      >
        {(d) => {
          const r = d as WinLossPayload;
          const byLoss = r.by_loss_reason ?? r.by_reason ?? {};
          const byWin = r.by_win_reason ?? {};
          const reasons = new Set([...Object.keys(byLoss), ...Object.keys(byWin)]);
          const series = [...reasons].map((reason) => ({
            reason: reason.replace(/_/g, ' '),
            wins: asNum(byWin[reason] ?? 0),
            losses: asNum(byLoss[reason] ?? 0),
          }));
          return (
            <ResponsiveContainer width="100%" height={280}>
              <BarChart data={series} layout="vertical">
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                <XAxis type="number" tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" />
                <YAxis type="category" dataKey="reason" tick={{ fontSize: 11 }} stroke="hsl(var(--muted-foreground))" width={140} />
                <Tooltip contentStyle={tooltipStyle} />
                <Legend />
                <Bar dataKey="wins" fill="hsl(142,76%,36%)" radius={[0, 4, 4, 0]} barSize={10} name="Won deals" />
                <Bar dataKey="losses" fill="hsl(350,65%,55%)" radius={[0, 4, 4, 0]} barSize={10} name="Lost deals" />
              </BarChart>
            </ResponsiveContainer>
          );
        }}
      </RemoteBoundary>
    </div>
  );
};

// ─── Subsection: Goal rollup (per-goal target vs achieved) ─────────────────

type GoalRow = {
  id?: string;
  name?: string;
  fiscal_year?: number;
  target_tcv?: string | null;
  won_to_date?: string;
  provisional_won?: string;
  in_pipeline?: string;
  attainment_pct?: number | null;
};

// Pure view-model for one goal bar — exported for tests.
// H-8 / RD §I: `attainment_pct` comes from the SERVER (Formula Library,
// FIRM wins only) and is never recomputed here; provisional is labeled
// apart. `projectedPct` drives the lighter secondary bar — "if provisional
// + open pipeline all land" — a visual affordance, NOT the canonical §I #8
// coverage metric (weighted pipeline ÷ gap), so it must never be labeled
// "coverage".
export const goalBarModel = (row: GoalRow) => {
  const target = asNum(row.target_tcv);
  const won = asNum(row.won_to_date);
  const provisional = asNum(row.provisional_won);
  const pipeline = asNum(row.in_pipeline);
  const pct = row.attainment_pct ?? 0;
  const projectedPct =
    target > 0 ? Math.min(((won + provisional + pipeline) / target) * 100, 100) : 0;
  return { target, won, provisional, pct, projectedPct };
};

const GoalRollupPanel = ({ period }: { period: string }) => {
  const state = useRemoteData(
    ['reports', 'goal-rollup', period],
    () => ReportsApi.goalRollup(),
    {
      isEmpty: (d) => {
        const rows = (d as { goals?: GoalRow[] }).goals;
        return !Array.isArray(rows) || rows.length === 0;
      },
    },
  );
  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-card">
      <h3 className="mb-4 text-sm font-semibold">Goal Attainment</h3>
      <RemoteBoundary
        state={state}
        emptyTitle="No goals defined"
        emptyMessage="Define regional or team goals and progress will appear here as deals close."
      >
        {(d) => {
          const rows = (d as { goals: GoalRow[] }).goals;
          return (
            <div className="space-y-4">
              {rows.map((row, i) => {
                // Server-computed attainment (Formula Library, firm-only);
                // provisional labeled apart (H-8) — see goalBarModel.
                const m = goalBarModel(row);
                return (
                  <div key={row.id ?? i}>
                    <div className="mb-1 flex items-center justify-between text-xs">
                      <span className="font-medium">{row.name ?? `Goal ${i + 1}`}</span>
                      <span className="text-muted-foreground">
                        {formatCurrency(m.won)} won
                        {m.provisional > 0 ? ` (+${formatCurrency(m.provisional)} provisional)` : ''}
                        {' / '}{formatCurrency(m.target)}
                      </span>
                    </div>
                    <div className="relative h-6 overflow-hidden rounded-lg bg-secondary">
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${m.pct}%` }}
                        transition={{ duration: 0.8, delay: i * 0.1 }}
                        className="absolute inset-y-0 left-0 gradient-primary rounded-lg"
                      />
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${m.projectedPct}%` }}
                        transition={{ duration: 0.8, delay: i * 0.1 + 0.2 }}
                        className="absolute inset-y-0 left-0 bg-primary/20 rounded-lg"
                      />
                      <span className="absolute inset-0 flex items-center justify-center text-xs font-medium">{m.pct.toFixed(0)}%</span>
                    </div>
                  </div>
                );
              })}
            </div>
          );
        }}
      </RemoteBoundary>
    </div>
  );
};

// ─── Subsection: Team leaderboard (sourced from /reports/leaderboard) ──────

type LeaderboardRow = {
  id: string;
  name: string;
  region: string | null;
  revenue: string;
  closed_won_count: number;
  closed_lost_count: number;
  win_rate: number;
  avatar: string;
};

const TeamLeaderboardPanel = ({ period }: { period: string }) => {
  const state = useRemoteData(
    ['reports', 'leaderboard', period],
    () => ReportsApi.leaderboard(),
    {
      isEmpty: (d) => {
        const rows = (d as { leaderboard?: LeaderboardRow[] }).leaderboard;
        return !Array.isArray(rows) || rows.length === 0;
      },
    },
  );
  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-card">
      <h3 className="mb-4 text-sm font-semibold">Team Leaderboard (FY-to-date)</h3>
      <RemoteBoundary
        state={state}
        emptyTitle="No team data"
        emptyMessage="Once you have multiple sellers closing deals, the leaderboard will rank them by revenue."
      >
        {(d) => {
          const rows = (d as { leaderboard: LeaderboardRow[] }).leaderboard;
          return (
            <div className="space-y-3">
              {rows.map((member, i) => (
                <div key={member.id} className="flex items-center gap-3 rounded-lg border border-border p-3">
                  <span className={`flex h-7 w-7 items-center justify-center rounded-full text-xs font-bold ${
                    i === 0 ? 'bg-warning/10 text-warning' :
                    i === 1 ? 'bg-muted text-muted-foreground' :
                    i === 2 ? 'bg-warning/5 text-warning/70' :
                    'bg-secondary text-muted-foreground'
                  }`}>{i + 1}</span>
                  <div className="flex h-8 w-8 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">{member.avatar || member.name.slice(0, 2).toUpperCase()}</div>
                  <div className="flex-1">
                    <p className="text-sm font-medium">{member.name}</p>
                    <p className="text-xs text-muted-foreground">{member.region ?? '—'}</p>
                  </div>
                  <div className="text-right">
                    <p className="text-sm font-bold">{formatCurrency(asNum(member.revenue))}</p>
                    <p className="text-xs text-muted-foreground">{member.win_rate}% win rate · {member.closed_won_count}W / {member.closed_lost_count}L</p>
                  </div>
                </div>
              ))}
            </div>
          );
        }}
      </RemoteBoundary>
    </div>
  );
};

// ─── Main page ──────────────────────────────────────────────────────────────

const Reports = () => {
  const [period, setPeriod] = useState('QTD');
  const periods = ['MTD', 'QTD', 'YTD', 'Custom'];

  // The pipeline report, in whichever format the user picks. Goes through the
  // shared blob saver so the file keeps the server's timestamped name instead
  // of a hardcoded "pipeline.csv" that overwrites the previous download.
  const handleExport = async (fmt: ExportFormat) => {
    try {
      saveBlobResponse(await Exports.report('pipeline', fmt), `pipeline.${fmt}`);
      toast.success('Pipeline report exported');
    } catch (err) {
      toast.error(formatApiError(await unpackBlobError(err), 'Export failed'));
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Reports"
        description="Deep insights into sales performance"
        actions={
          <>
            <div className="flex rounded-lg border border-border bg-card p-0.5">
              {periods.map(p => (
                <button key={p} onClick={() => setPeriod(p)}
                  className={`rounded-md px-2.5 py-1 text-xs font-medium transition-all ${period === p ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground'}`}>
                  {p}
                </button>
              ))}
            </div>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:bg-accent">
                  <Download className="h-3 w-3" /> Export
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={(e) => { e.preventDefault(); void handleExport('csv'); }}>CSV (.csv)</DropdownMenuItem>
                <DropdownMenuItem onSelect={(e) => { e.preventDefault(); void handleExport('xlsx'); }}>Excel (.xlsx)</DropdownMenuItem>
                <DropdownMenuItem onSelect={(e) => { e.preventDefault(); void handleExport('pdf'); }}>PDF (.pdf)</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />

      <div className="grid gap-6 lg:grid-cols-2">
        <PipelineTrendPanel period={period} />
        <WinLossPanel period={period} />
        <GoalRollupPanel period={period} />
        <TeamLeaderboardPanel period={period} />
      </div>

      {/* AI-generated reports — Win/Loss themes + Closed-Lost QBR brief.
          Both are on-demand: user clicks the run button, agent calls
          Claude, structured result renders below. Useful for QBR prep
          and quarterly leadership reviews where the raw bar charts above
          don't tell the "why" behind the numbers. */}
      <div className="grid gap-6 lg:grid-cols-2">
        <WinLossThemesPanel />
        <ClosedLostBriefPanel />
      </div>
    </div>
  );
};

// ─── AGT-08 Win/Loss Mining panel ─────────────────────────────────────────
// Aggregates closed-won + closed-lost deals across the org and asks the
// LLM to synthesise themes, recommended actions, and an exec narrative.
// Window is selectable: 30 / 90 / 180 / 365 days.

type WinLossOutput = {
  themes_won?: Array<{ theme?: string; n_opps?: number; why?: string; opportunity_short_ids?: string[] }>;
  themes_lost?: Array<{ theme?: string; closed_lost_reasons?: string[]; competitors?: string[]; why?: string; opportunity_short_ids?: string[] }>;
  recommended_actions?: Array<{ action?: string; evidence?: string }>;
  narrative_md?: string;
};

const WinLossThemesPanel = () => {
  const { user } = useAuth();
  const [windowDays, setWindowDays] = useState(90);
  const [loading, setLoading] = useState(false);
  const [out, setOut] = useState<WinLossOutput | null>(null);
  const [ranAt, setRanAt] = useState<string | null>(null);
  const [loadingCached, setLoadingCached] = useState(false);
  const [expanded, setExpanded] = useState(false);
  // Auto-load the org's last AGT-08 result on mount so users see what
  // the previous run produced (the typical case: leadership ran it on
  // Monday morning, the rest of the team views the result throughout
  // the week without re-paying the LLM cost).
  useEffect(() => {
    if (!user?.org_id) return;
    let cancelled = false;
    setLoadingCached(true);
    (async () => {
      try {
        const dec = await DecisionsApi.latest('AGT-08', 'organizations', user.org_id) as
          | { output?: WinLossOutput & { _meta?: { window_days?: number } }; created_at?: string }
          | null;
        if (cancelled) return;
        if (dec && dec.output) {
          setOut(dec.output);
          setRanAt(dec.created_at ?? null);
          // Pre-set the window selector to whatever the cached run used so
          // the user can see the input context AND click Run with the same
          // window to refresh in one click.
          const w = dec.output._meta?.window_days;
          if (typeof w === 'number') setWindowDays(w);
        }
      } catch { /* leave empty state */ }
      finally { if (!cancelled) setLoadingCached(false); }
    })();
    return () => { cancelled = true; };
  }, [user?.org_id]);
  const run = async () => {
    setLoading(true);
    setOut(null);
    setExpanded(false);
    try {
      const resp = await AgentsApi.winlossMining({ window_days: windowDays }) as { output?: WinLossOutput };
      setOut(resp.output ?? {});
      setRanAt(new Date().toISOString());
      toast.success('Win/loss themes ready — saved automatically');
    } catch (err) {
      toast.error(formatApiError(err, 'Win/Loss analysis failed'));
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="rounded-xl border border-primary/20 bg-card dark:bg-primary/5 p-5">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold">Win/Loss Themes</h3>
        </div>
        <div className="flex items-center gap-1.5">
          <select
            value={windowDays}
            onChange={(e) => setWindowDays(Number(e.target.value))}
            disabled={loading}
            className="rounded-md border border-input bg-background px-2 py-1 text-xs outline-none disabled:opacity-50"
          >
            {[30, 90, 180, 365].map((d) => <option key={d} value={d}>{d}d window</option>)}
          </select>
          <button
            onClick={run}
            disabled={loading}
            className="inline-flex items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary hover:bg-primary/20 disabled:opacity-50"
          >
            {loading ? <><Loader2 className="h-3 w-3 animate-spin" /> Running…</> : <>{out ? 'Rerun analysis' : 'Run analysis'}</>}
          </button>
        </div>
      </div>
      {!out && !loading && loadingCached && (
        <p className="text-xs italic text-muted-foreground inline-flex items-center gap-1.5">
          <Loader2 className="h-3 w-3 animate-spin" /> Loading saved win/loss themes…
        </p>
      )}
      {!out && !loading && !loadingCached && (
        <p className="text-xs italic text-muted-foreground">
          Click <span className="font-medium">Run analysis</span> to mine the last {windowDays} days of closed deals and surface win/loss themes, competitive patterns, and recommended actions. Result auto-saves.
        </p>
      )}
      {loading && (
        <p className="text-xs italic text-muted-foreground">
          Reading {windowDays}-day closed deals + asking Claude to synthesize themes. Typically 30-60 seconds for rich datasets.
        </p>
      )}
      {out && (
        <div className="space-y-2">
          {/* Collapsible result body — clamp to ~5rem (4 lines of text-xs)
              by default; user clicks Show more for the full themes list. */}
          <div className="relative rounded-lg border border-border bg-card overflow-hidden">
            <div
              className={`p-3 space-y-3 text-xs text-foreground/90 transition-[max-height] duration-200 ${
                expanded ? 'max-h-none' : 'max-h-[5rem] overflow-hidden'
              }`}
            >
          {out.narrative_md && (
            <Markdown text={out.narrative_md} className="leading-relaxed" />
          )}
          {Array.isArray(out.themes_won) && out.themes_won.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-success">Why we won ({out.themes_won.length})</p>
              <ul className="space-y-1.5">
                {out.themes_won.map((t, i) => (
                  <li key={i} className="rounded-md border border-success/30 bg-success/5 p-2">
                    <p className="font-medium">{t.theme} {typeof t.n_opps === 'number' && <span className="text-muted-foreground">— {t.n_opps} deal{t.n_opps === 1 ? '' : 's'}</span>}</p>
                    {t.why && <p className="text-muted-foreground mt-0.5">{t.why}</p>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {Array.isArray(out.themes_lost) && out.themes_lost.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-destructive">Why we lost ({out.themes_lost.length})</p>
              <ul className="space-y-1.5">
                {out.themes_lost.map((t, i) => (
                  <li key={i} className="rounded-md border border-destructive/30 bg-destructive/5 p-2">
                    <p className="font-medium">{t.theme}</p>
                    {t.why && <p className="text-muted-foreground mt-0.5">{t.why}</p>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {Array.isArray(out.recommended_actions) && out.recommended_actions.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-primary">Recommended actions</p>
              <ul className="ml-4 list-disc space-y-1 text-foreground/90">
                {out.recommended_actions.map((a, i) => (
                  <li key={i}><span className="font-medium">{a.action}</span>{a.evidence && <span className="text-muted-foreground"> — {a.evidence}</span>}</li>
                ))}
              </ul>
            </div>
          )}
            </div>
            {!expanded && (
              <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-card to-transparent" />
            )}
          </div>
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            className="text-xs font-medium text-primary hover:underline"
          >
            {expanded ? 'Show less' : 'Show more'}
          </button>
          {ranAt && (
            <p className="border-t border-primary/20 pt-2 text-xs italic text-muted-foreground">
              Last refreshed <span className="font-medium not-italic text-foreground/80">{formatDateTime(ranAt)}</span> · click <span className="font-medium not-italic">Rerun analysis</span> to refresh with the current window
            </p>
          )}
        </div>
      )}
    </div>
  );
};

// ─── AGT-15 Closed-Lost Brief panel ───────────────────────────────────────
// Groups closed-lost deals by reason + competitor and produces talking
// points for the next QBR. Different framing from AGT-08 (which covers
// both win and loss together).

type ClosedLostOutput = {
  reasons_breakdown?: Array<{ reason?: string; count?: number; sample_short_ids?: string[] }>;
  competitor_patterns?: Array<{ competitor?: string; count?: number; common_objections?: string[] }>;
  qbr_talking_points?: string[];
  narrative_md?: string;
};

const ClosedLostBriefPanel = () => {
  const { user } = useAuth();
  const [windowDays, setWindowDays] = useState(90);
  const [loading, setLoading] = useState(false);
  const [out, setOut] = useState<ClosedLostOutput | null>(null);
  const [ranAt, setRanAt] = useState<string | null>(null);
  const [loadingCached, setLoadingCached] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (!user?.org_id) return;
    let cancelled = false;
    setLoadingCached(true);
    (async () => {
      try {
        const dec = await DecisionsApi.latest('AGT-15', 'organizations', user.org_id) as
          | { output?: ClosedLostOutput & { _meta?: { window_days?: number } }; created_at?: string }
          | null;
        if (cancelled) return;
        if (dec && dec.output) {
          setOut(dec.output);
          setRanAt(dec.created_at ?? null);
          const w = dec.output._meta?.window_days;
          if (typeof w === 'number') setWindowDays(w);
        }
      } catch { /* leave empty */ }
      finally { if (!cancelled) setLoadingCached(false); }
    })();
    return () => { cancelled = true; };
  }, [user?.org_id]);
  const run = async () => {
    setLoading(true);
    setOut(null);
    setExpanded(false);
    try {
      const resp = await AgentsApi.closedLostBrief({ window_days: windowDays }) as { output?: ClosedLostOutput };
      setOut(resp.output ?? {});
      setRanAt(new Date().toISOString());
      toast.success('Closed-lost brief ready — saved automatically');
    } catch (err) {
      toast.error(formatApiError(err, 'Closed-lost brief failed'));
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="rounded-xl border border-destructive/20 bg-card dark:bg-destructive/5 p-5">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-destructive" />
          <h3 className="text-sm font-semibold">Closed-Lost QBR Brief</h3>
        </div>
        <div className="flex items-center gap-1.5">
          <select
            value={windowDays}
            onChange={(e) => setWindowDays(Number(e.target.value))}
            disabled={loading}
            className="rounded-md border border-input bg-background px-2 py-1 text-xs outline-none disabled:opacity-50"
          >
            {[30, 90, 180, 365].map((d) => <option key={d} value={d}>{d}d window</option>)}
          </select>
          <button
            onClick={run}
            disabled={loading}
            className="inline-flex items-center gap-1 rounded-md border border-destructive/40 bg-destructive/10 px-2.5 py-1 text-xs font-medium text-destructive hover:bg-destructive/20 disabled:opacity-50"
          >
            {loading ? <><Loader2 className="h-3 w-3 animate-spin" /> Running…</> : <>{out ? 'Rerun brief' : 'Run brief'}</>}
          </button>
        </div>
      </div>
      {!out && !loading && loadingCached && (
        <p className="text-xs italic text-muted-foreground inline-flex items-center gap-1.5">
          <Loader2 className="h-3 w-3 animate-spin" /> Loading saved QBR brief…
        </p>
      )}
      {!out && !loading && !loadingCached && (
        <p className="text-xs italic text-muted-foreground">
          Pre-QBR exercise: click <span className="font-medium">Run brief</span> to group the last {windowDays} days of closed-lost deals by reason + competitor and get QBR talking points. Result auto-saves.
        </p>
      )}
      {loading && (
        <p className="text-xs italic text-muted-foreground">
          Asking the agent to cluster {windowDays}-day losses and draft a QBR narrative. Usually 30-90 seconds.
        </p>
      )}
      {out && (
        <div className="space-y-2">
          <div className="relative rounded-lg border border-border bg-card overflow-hidden">
            <div
              className={`p-3 space-y-3 text-xs text-foreground/90 transition-[max-height] duration-200 ${
                expanded ? 'max-h-none' : 'max-h-[5rem] overflow-hidden'
              }`}
            >
          {out.narrative_md && (
            <Markdown text={out.narrative_md} className="leading-relaxed" />
          )}
          {Array.isArray(out.reasons_breakdown) && out.reasons_breakdown.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-destructive">Loss reasons</p>
              <ul className="space-y-1.5">
                {out.reasons_breakdown.map((r, i) => (
                  <li key={i} className="rounded-md border border-border bg-card p-2">
                    <span className="font-medium">{r.reason}</span>{' '}
                    <span className="text-muted-foreground">— {r.count} deal{r.count === 1 ? '' : 's'}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {Array.isArray(out.competitor_patterns) && out.competitor_patterns.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-warning">Competitor patterns</p>
              <ul className="space-y-1.5">
                {out.competitor_patterns.map((c, i) => (
                  <li key={i} className="rounded-md border border-warning/30 bg-warning/5 p-2">
                    <p className="font-medium">{c.competitor} <span className="text-muted-foreground">({c.count} loss{c.count === 1 ? '' : 'es'})</span></p>
                    {Array.isArray(c.common_objections) && c.common_objections.length > 0 && (
                      <p className="text-muted-foreground mt-0.5">Common objections: {c.common_objections.join(', ')}</p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {Array.isArray(out.qbr_talking_points) && out.qbr_talking_points.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-primary">QBR talking points</p>
              <ul className="ml-4 list-disc space-y-1 text-foreground/90">
                {out.qbr_talking_points.map((p, i) => <li key={i}>{p}</li>)}
              </ul>
            </div>
          )}
            </div>
            {!expanded && (
              <div className="pointer-events-none absolute inset-x-0 bottom-0 h-10 bg-gradient-to-t from-card to-transparent" />
            )}
          </div>
          <button
            type="button"
            onClick={() => setExpanded((e) => !e)}
            className="text-xs font-medium text-destructive hover:underline"
          >
            {expanded ? 'Show less' : 'Show more'}
          </button>
          {ranAt && (
            <p className="border-t border-destructive/20 pt-2 text-xs italic text-muted-foreground">
              Last refreshed <span className="font-medium not-italic text-foreground/80">{formatDateTime(ranAt)}</span> · click <span className="font-medium not-italic">Rerun brief</span> to refresh
            </p>
          )}
        </div>
      )}
    </div>
  );
};

export default Reports;
