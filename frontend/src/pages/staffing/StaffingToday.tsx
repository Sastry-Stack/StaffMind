/**
 * Today — the Staffing board (V1 screen 1). One snapshot of the whole staffing
 * business: your own work, six cards, the money row, requirements by type,
 * leads by status, the positions donut, and three top-N tables. Every chart
 * bar, card and name drills into the matching list.
 *
 * Every number is a count of real rows from GET /staffing/dashboard. Won /
 * lost and both people tables follow the period; the rest is "as of now".
 *
 * ARRANGEABLE (2026-12-01). The board is a sequence of BLOCKS, each with a key
 * matching the server-owned catalog in `today_layout_service.STAFFING_CATALOG`.
 * The user reorders and hides them from Customize, and the layout persists per
 * user PER DIVISION (migration 0106). The sheet is the SAME one the Services
 * cockpit uses (`CustomizeTodaySheet`) talking to the same endpoint — a second
 * drag-and-persist implementation for the same job is the rule-12 defect, and
 * the hard part is reconciling a saved layout against a catalog that ships new
 * widgets, which must not exist twice.
 *
 * A block is a SECTION, not a permission. Hiding one takes it off this page;
 * every number behind it is still reachable from the menu and still authorised
 * by its own endpoint.
 */
import { useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Building, CalendarCheck, CalendarClock, CheckCircle2, ChevronDown, ClipboardList, DollarSign, Upload, FileSignature, Loader2, Percent,
  PieChart as PieIcon, SlidersHorizontal, Sun, TrendingUp, Trophy, UserPlus, Zap,
} from 'lucide-react';
import { meetingsHref, periodWords, type MeetingsPeriod } from '@/components/staffing/meetingsLink';
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts';
import { toast } from 'sonner';
import { MetricCard } from '@/components/enterprise';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { api } from '@/lib/api/client';
import { saveBlobResponse, unpackBlobError } from '@/lib/api/download';
import { formatApiError } from '@/lib/api/formatError';
import { StaffingScreens, Today, type StaffingDashboard, type TodayWidget } from '@/lib/api/endpoints';
import { CustomizeTodaySheet } from '@/components/today/CustomizeTodaySheet';
import { cn } from '@/lib/utils';
import { SPAN_COLS, arrangeBoard } from './todayArrangement';
import { Avatar, Panel, StagePill } from '@/components/staffing/StaffingUI';
import { LeadOneTimeLines, MONEY_LABELS, fmtMoney, fmtPct, moneyNote } from '@/components/staffing/staffingMoney';
import { MyAccountsNews } from '@/components/research/MyAccountsNews';
import { useResearchEnabled } from '@/lib/useOrgSettings';
import { AeScorecardBlock } from '@/components/staffing/ramp/AeScorecardBlock';
import { RampPipelineBlock } from '@/components/staffing/ramp/RampPipelineBlock';
import { RampAttentionBlock } from '@/components/staffing/ramp/RampAttentionBlock';

const PERIODS = [
  // Week first: it is the comparison Srikanth named ("the others closed 5,
  // you closed zero... last week"), and the one a recruiter is measured on.
  { key: 'week', label: 'This week' },
  { key: 'month', label: 'This month' },
  { key: 'quarter', label: 'This quarter' },
  { key: 'year', label: 'This year' },
  { key: 'all', label: 'All time' },
];

// Keyed by the server's emitted lead status (staffingShared.LEAD_STATUSES).
const STATUS_BAR: Record<string, string> = {
  new: 'bg-blue-600', working: 'bg-blue-600', closed_won: 'bg-emerald-600', closed_lost: 'bg-slate-400',
};
const DONUT = { won: 'hsl(142 71% 36%)', lost: 'hsl(0 72% 45%)', open: 'hsl(221 83% 53%)' };

/**
 * The board's FALLBACK arrangement — the order and width a block starts at,
 * and what renders when the layout request fails.
 *
 * A board that blanked because a preference could not be read would be a
 * cosmetic feature taking the page down with it. On a failed layout the
 * arrangement is lost for that load; the numbers are not.
 *
 * Widths are the server's to decide (`today_layout_service.STAFFING_CATALOG`)
 * — this list only has to agree with it, and the tombstone test checks that
 * every key here exists there.
 */
const BLOCKS = [
  { key: 'my_work', span: 'full' },
  { key: 'pipeline_counts', span: 'full' },
  { key: 'money', span: 'full' },
  { key: 'requirements_by_type', span: 'third' },
  { key: 'leads_by_status', span: 'third' },
  { key: 'positions_donut', span: 'third' },
  { key: 'top_positions_won', span: 'third' },
  { key: 'top_starts', span: 'third' },
  { key: 'top_accounts_open', span: 'third' },
  { key: 'research_news', span: 'two_thirds' },
  { key: 'ae_scorecard', span: 'full' },
  { key: 'ramp_pipeline', span: 'full' },
  { key: 'ramp_attention', span: 'full' },
] as const;


const StaffingToday = () => {
  const [period, setPeriod] = useState('quarter');
  const [exporting, setExporting] = useState(false);
  const [customizing, setCustomizing] = useState(false);
  const state = useRemoteData(['staffing', 'dashboard', period], () => StaffingScreens.dashboard(period), {
    isEmpty: () => false,
  });
  // The arrangement rides ALONGSIDE the board rather than gating it: a layout
  // that fails to load leaves `widgets` empty and `Board` falls back to
  // BLOCKS, so the numbers still render. Keyed per division because the
  // Services cockpit answers the same endpoint with a different catalog.
  const layout = useRemoteData(['today', 'layout', 'staffing'], () => Today.layout(), {
    isEmpty: () => false,
    // No retry. This is a BEST-EFFORT request: the board has already decided
    // what to draw without it, so a second attempt buys a preference nobody
    // is waiting for — and the client's global 5xx toast fires per attempt,
    // so retrying tells the user twice that a page they can read is broken.
    //
    // It is not silenced, only asked once: a 500 here is a real server fault
    // and this product says so rather than swallowing it.
    retries: 0,
  });
  const widgets: TodayWidget[] = layout.status === 'ok' ? layout.data.widgets : [];
  // A recruiter's Today is their work + the leaderboard (the server decides);
  // the company snapshot and its export are not theirs.
  const recruiterView = state.status === 'ok' && !!state.data.recruiter_view;

  const exportFile = async () => {
    setExporting(true);
    try {
      const resp = await api.get('/staffing/dashboard/export.xlsx', { params: { period }, responseType: 'blob' });
      saveBlobResponse(resp, 'staffing_today.xlsx');
      toast.success('Today snapshot exported');
    } catch (err) {
      toast.error(formatApiError(await unpackBlobError(err), 'Export failed'));
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary"><Sun className="h-5 w-5" /></span>
        <div>
          <h1 className="text-lg font-semibold text-foreground">Today</h1>
          <p className="text-sm text-muted-foreground">
            {recruiterView ? 'Your work and the leaderboard' : 'Staffing leaderboard · snapshot across the organization'}
          </p>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <label className="relative inline-flex items-center">
            <span className="sr-only">Period</span>
            <select value={period} onChange={(e) => setPeriod(e.target.value)} data-testid="today-period"
              className="appearance-none rounded-lg border border-border bg-card py-1.5 pl-3 pr-8 text-sm font-medium outline-none hover:bg-accent focus:border-primary">
              {PERIODS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
            </select>
            <ChevronDown className="pointer-events-none absolute right-2 h-4 w-4 text-muted-foreground" />
          </label>
          {!recruiterView && (
            <button onClick={exportFile} disabled={exporting} data-testid="today-export"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium hover:bg-accent disabled:opacity-50">
              {exporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />} Export
            </button>
          )}
          {/* Only once the layout has loaded: the sheet edits what came back,
              and opening it on a failed request would offer an arrangement to
              save that nobody chose. */}
          {layout.status === 'ok' && (
            <button onClick={() => setCustomizing(true)} data-testid="today-customize"
              title="Reorder, resize or hide the sections of this board"
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium hover:bg-accent">
              <SlidersHorizontal className="h-4 w-4" /> Customize
            </button>
          )}
        </div>
      </div>
      <RemoteBoundary state={state}>{(d) => <Board d={d} widgets={widgets} />}</RemoteBoundary>

      <CustomizeTodaySheet
        open={customizing}
        onOpenChange={setCustomizing}
        widgets={widgets}
        onSaved={() => { setCustomizing(false); void layout.retry(); }}
      />
    </div>
  );
};

const Board = ({ d, widgets }: { d: StaffingDashboard; widgets: TodayWidget[] }) => {
  const nav = useNavigate();
  // Company research is not drawn at all while it is off for this viewer —
  // `arrangeBoard` skips a key with no block, so a saved layout that places it
  // simply leaves it out.
  const researchOn = useResearchEnabled();
  const c = d.cards;
  const pw = periodWords(d.period);  // "this month" - every top card says its period
  const m = d.money;
  // A recruiter's payload carries no company sections (2026-12-10), so
  // nothing here may read them before the branch that builds those blocks.
  const maxType = Math.max(1, ...(d.requirements_by_type?.rows ?? []).map((r) => r.count));
  const maxStatus = Math.max(1, ...(d.leads_by_status?.rows ?? []).map((r) => r.count));
  const donut = [
    { key: 'won', name: 'Won', value: d.positions?.won ?? 0 },
    { key: 'lost', name: 'Lost', value: d.positions?.lost ?? 0 },
    { key: 'open', name: 'Open', value: d.positions?.open ?? 0 },
  ];
  // The leaderboard. A recruiter's ranks the RECRUITERS (positions won on the
  // roles each works on), not the opportunity owners - 2026-12-10.
  const leaderboard = d.top_positions_won_by === 'recruiter' ? (
    <Panel title="Top recruiters by positions won" icon={Trophy}>
      <PeopleTable rows={d.top_positions_won} unit="Won" who="Recruiter" />
    </Panel>
  ) : (
    <Panel title="Top by positions won" icon={Trophy}>
      <PeopleTable rows={d.top_positions_won} unit="Won" money onOpen={(id) => nav(`/requirements?owner=${id}`)} />
    </Panel>
  );
  // Each slice / legend row opens the requirements holding those seats.
  const drillTo = (key: string) => (key === 'open' ? '/requirements?status=open' : `/requirements?outcome=${key}`);
  const tile = (to: string) => ({ role: 'link' as const, onClick: () => nav(to), className: 'cursor-pointer text-left' });

  // Each block, by the key the server catalog uses. Built here rather than
  // in its own module because every one of them closes over `d` and `nav`:
  // lifting them out would mean threading the whole dashboard through nine
  // component signatures to gain nothing.
  // 2026-12-10: a RECRUITER's board is "Your work" and the leaderboard - the
  // server sends nothing else (StaffingService.dashboard).
  const blocks: Record<string, ReactNode> = d.recruiter_view ? {
    my_work: <MyWork />,
    top_positions_won: leaderboard,
  } : {
    my_work: <MyWork />,
    pipeline_counts: (
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-testid="today-cards">
        {/* The work first, the account book after (Manny, 2026-12-11 review):
            leads, opportunities and placements are what staffing watches. */}
        {/* The Period dropdown drives the row (item 3, Manny + Sagar: one
            period per screen). Open leads / opportunities stay what is OPEN
            now - the line under them says what is NEW in the period. */}
        <button {...tile('/leads?status=open')} data-testid="card-open-leads"><MetricCard icon={Zap} tone="info" label="Open leads" value={c.open_leads}
          sublabel={[c.new_leads != null && `+${c.new_leads} new ${pw}`, `${c.unassigned_leads} not assigned`].filter(Boolean).join(' · ')} /></button>
        <button {...tile('/requirements?status=open')} data-testid="card-open-opportunities"><MetricCard icon={ClipboardList} tone="primary" label="Open opportunities" value={c.open_requirements}
          sublabel={[c.new_requirements != null && `+${c.new_requirements} new ${pw}`, `${c.open_positions} open positions`].filter(Boolean).join(' · ')} /></button>
        <button {...tile('/requirements')} data-testid="card-positions-won"><MetricCard icon={CheckCircle2} tone="success" label="Positions won" value={c.positions_won} sublabel={`${pw} · ${c.positions_lost} lost`} /></button>
        {/* Meetings held (Manny, 2026-12-11): the team's for the Head of
            Operations, an Account Executive's own. Each opens the Activities
            list of exactly those meetings for the same period (meetingsLink). */}
        <button {...tile(meetingsHref({ period: d.period as MeetingsPeriod, newOnly: false, mine: c.meetings_scope === 'mine' }))}
          title="Show these meetings" data-testid="card-meetings">
          <MetricCard icon={CalendarCheck} tone="info" label={c.meetings_scope === 'mine' ? 'Your meetings' : 'Meetings'}
            value={c.meetings} sublabel={`held ${pw}`} />
        </button>
        <button {...tile(meetingsHref({ period: d.period as MeetingsPeriod, newOnly: true, mine: c.meetings_scope === 'mine' }))}
          title="Show the net-new meetings" data-testid="card-new-meetings">
          <MetricCard icon={UserPlus} tone="info" label={c.meetings_scope === 'mine' ? 'Your new meetings' : 'New meetings'}
            value={c.new_meetings} sublabel={`net-new ${pw}`} />
        </button>
        <button {...tile('/accounts')}><MetricCard icon={Building} tone="primary" label="Accounts" value={c.accounts} sublabel="all companies" /></button>
        <button {...tile('/accounts?drill=agreement')}><MetricCard icon={FileSignature} tone="success" label="With agreement" value={c.with_agreement} sublabel="MSA in place" /></button>
        <button {...tile('/accounts?dormant=1')}><MetricCard icon={CalendarClock} tone="warning" label="Dormant" value={c.dormant} sublabel={`no contact in ${c.dormant_after_days} days`} /></button>
      </div>
    ),
    // Money (V2). "As of now", like the donut: every placed position, not just
    // this period. Each card opens the list whose rows add up to it.
    money: (
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4" data-testid="today-money">
        <button {...tile('/requirements?outcome=won')} title="Show the opportunities with placed positions">
          <MetricCard icon={DollarSign} tone="success" label={MONEY_LABELS.revenueRunRate} value={fmtMoney(m.monthly_billing)}
            sublabel="what clients pay each month for the people placed" />
        </button>
        <button {...tile('/requirements?outcome=won')} title="Show the opportunities with placed positions">
          <MetricCard icon={TrendingUp} tone="success" label={MONEY_LABELS.profitRunRate}
            value={<>{fmtMoney(m.monthly_profit)} <span className="text-sm font-normal text-muted-foreground">· {fmtPct(m.margin)} margin</span></>}
            sublabel={moneyNote(m.monthly_profit, m.roles_without_rates, 'revenue − consultant pay')} />
        </button>
        <button {...tile('/requirements?outcome=won&type=full_time')} title="Show the full-time hires">
          <MetricCard icon={Percent} tone="primary" label="One-time hiring fees" value={fmtMoney(m.hiring_fees)} sublabel="full-time hires · paid once" />
        </button>
        <div className="rounded-xl" data-testid="possible-monthly-profit">
          <MetricCard icon={PieIcon} tone="info" label={MONEY_LABELS.pipelineProfit}
            value={fmtMoney(m.possible_total)}
            sublabel={
              <span className="flex flex-wrap gap-x-3">
                <button type="button" onClick={() => nav('/requirements?outcome=open')} className="text-primary hover:underline"
                  title="Show the opportunities with open positions">Open positions {fmtMoney(m.possible_monthly_profit)}</button>
                <button type="button" onClick={() => nav('/leads?status=open&estimate=1')} className="text-primary hover:underline"
                  title="Show the open leads with an estimate">Open leads {fmtMoney(m.leads.est_monthly_profit)}</button>
                <LeadOneTimeLines leads={m.leads} />
              </span>
            } />
        </div>
      </div>
    ),
    requirements_by_type: (
      <Panel title="Opportunities by type">
        <ul className="space-y-2">
          {d.requirements_by_type.rows.map((r) => (
            <li key={r.staffing_type}>
              <button onClick={() => nav(`/requirements?type=${r.staffing_type}`)} className="grid w-full grid-cols-[9rem_1fr_1.5rem] items-center gap-2 text-left text-sm hover:opacity-80">
                <span className="truncate">{r.label}</span>
                <span className="h-2 rounded-full bg-muted"><span className="block h-2 rounded-full bg-blue-600" style={{ width: `${(r.count / maxType) * 100}%` }} /></span>
                <span className="text-right font-semibold tabular-nums">{r.count}</span>
              </button>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-muted-foreground">{d.requirements_by_type.requirements} opportunities · {d.requirements_by_type.positions} positions</p>
      </Panel>
    ),
    leads_by_status: (
      <Panel title="Leads by status">
        <ul className="space-y-2">
          {d.leads_by_status.rows.map((r) => (
            <li key={r.status}>
              <button onClick={() => nav(`/leads?status=${r.status}`)} className="grid w-full grid-cols-[9rem_1fr_1.5rem] items-center gap-2 text-left text-sm hover:opacity-80">
                <span>{r.label}</span>
                <span className="h-2 rounded-full bg-muted"><span className={cn('block h-2 rounded-full', STATUS_BAR[r.status])} style={{ width: `${(r.count / maxStatus) * 100}%` }} /></span>
                <span className="text-right font-semibold tabular-nums">{r.count}</span>
              </button>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-muted-foreground">{d.leads_by_status.leads} leads from {d.leads_by_status.accounts} accounts</p>
      </Panel>
    ),
    positions_donut: (
      <Panel title="Positions: won, lost, open">
        <div className="flex items-center gap-4">
          <div className="h-32 w-32 shrink-0">
            {d.positions.total > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={donut} dataKey="value" nameKey="name" innerRadius={38} outerRadius={60} paddingAngle={1} stroke="none"
                    className="cursor-pointer" onClick={(_e: unknown, i: number) => { const s = donut[i]; if (s) nav(drillTo(s.key)); }}>
                    {donut.map((s) => <Cell key={s.key} fill={DONUT[s.key as keyof typeof DONUT]} />)}
                  </Pie>
                  <Tooltip contentStyle={{ background: 'hsl(var(--card))', border: '1px solid hsl(var(--border))', borderRadius: 8, fontSize: 12 }} />
                </PieChart>
              </ResponsiveContainer>
            ) : <div className="flex h-full items-center justify-center text-xs text-muted-foreground">No positions yet</div>}
          </div>
          <ul className="space-y-1 text-sm">
            {donut.map((s) => (
              <li key={s.key}>
                <button type="button" onClick={() => nav(drillTo(s.key))} title={`Show opportunities with ${s.name.toLowerCase()} positions`}
                  className="flex items-center gap-2 rounded hover:opacity-80">
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: DONUT[s.key as keyof typeof DONUT] }} />
                  {s.name} <span className="font-semibold tabular-nums">{s.value}</span>
                </button>
              </li>
            ))}
            <li className="pt-1 text-xs text-muted-foreground">{d.positions.total} positions in total</li>
          </ul>
        </div>
      </Panel>
    ),
    top_positions_won: leaderboard,
    // Starts leaders (Manny, 2026-12-11: "who's making the most starts",
    // Full-Time too; SOW included). By the start date typed when a position
    // was won - the PLANNED start; a future start counts when its day comes.
    top_starts: (
      <Panel title="Starts leaders" icon={Zap}
        action={<span className="text-xs text-muted-foreground" data-testid="starts-basis">by start date</span>}>
        <PeopleTable rows={d.top_starts} unit="Starts" onOpen={(id) => nav(`/requirements?owner=${id}&outcome=won`)} />
      </Panel>
    ),
    top_accounts_open: (
      // Open reqs by account (Manny, 2026-12-11). A req is a job opening -
      // a role with an open position; Positions keeps the seat count beside
      // it, and the reqs' types sit under the account name.
      <Panel title="Open reqs by account" icon={Building}>
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs uppercase text-muted-foreground"><th className="py-1.5 font-medium">Account</th><th className="py-1.5 text-right font-medium" title="Job openings with at least one open position">Open reqs</th><th className="py-1.5 text-right font-medium" title="Open positions across those reqs">Positions</th><th className="py-1.5 text-right font-medium" title="Profit per month if the open positions are filled">Pipeline / mo</th></tr></thead>
          <tbody>
            {d.top_accounts_open.map((a) => (
              <tr key={a.account_id} className="cursor-pointer border-t border-border/60 hover:bg-accent/40" onClick={() => nav(`/accounts?account_id=${a.account_id}`)}>
                <td className="py-2">
                  {a.name}
                  {a.mix.length > 0 && (
                    <span className="mt-0.5 block text-xs text-muted-foreground" data-testid={`reqs-mix-${a.account_id}`}>
                      {a.mix.map((m) => `${m.count} ${m.label}`).join(' · ')}
                    </span>
                  )}
                </td>
                <td className="py-2 text-right font-semibold tabular-nums">{a.open_reqs}</td>
                <td className="py-2 text-right tabular-nums">{a.open}</td>
                <td className="py-2 text-right tabular-nums text-muted-foreground">{fmtMoney(a.possible_monthly_profit)}</td>
              </tr>
            ))}
            {!d.top_accounts_open.length && <tr><td colSpan={4} className="py-4 text-center text-muted-foreground">No open reqs.</td></tr>}
          </tbody>
        </table>
      </Panel>
    ),
    ...(researchOn ? { research_news: <MyAccountsNews /> } : {}),
    // AE ramp (2026-12). Each block owns its request and its filters. The
    // scorecard keeps its own Week / MTD / QTD columns side by side; Pipeline
    // by stage follows this page's Period (2026-12-14, one period per screen).
    // Recruiters are not offered these keys by the catalog, and the endpoints
    // refuse them.
    ae_scorecard: <AeScorecardBlock />,
    ramp_pipeline: <RampPipelineBlock period={d.period} />,
    ramp_attention: <RampAttentionBlock />,
  };

  // What to render, in what order, at what width (`todayArrangement`).
  const shown = arrangeBoard(widgets, BLOCKS, new Set(Object.keys(blocks)));

  if (!shown.length) {
    // Every block hidden is a thing a person can do, and it must not look
    // like a failure or an empty company. Say which it is, and offer the
    // way back — the only one, since Customize is the only thing that
    // could have caused it.
    return (
      <p className="rounded-xl border border-dashed border-border bg-card/50 p-6 text-center text-sm text-muted-foreground">
        Every section of this board is hidden. Use <span className="font-medium text-foreground">Customize</span> to bring one back.
      </p>
    );
  }

  return (
    <div className="grid gap-3 lg:grid-cols-3" data-testid="today-board">
      {shown.map((w) => (
        <div key={w.key} data-block={w.key} // Cards side by side in one row are the SAME height (2026-12-15): the grid
        // cell already stretches to the tallest card; the card fills its cell.
        className={cn('flex min-w-0 flex-col [&>*]:flex-1', SPAN_COLS[w.span] ?? SPAN_COLS.full)}>
          {blocks[w.key]}
        </div>
      ))}
    </div>
  );

};

/**
 * How this period compares with the one before it.
 *
 * Srikanth, 2026-11-30: "the others are closed 5, you only closed zero...
 * last week. That type of comparison."
 *
 * A COUNT, never a percentage. These bases are single digits, where a
 * percentage is noise dressed as a measurement — zero to one is not an
 * infinite improvement. `null` means there is no previous period (all time),
 * which is a different statement from "no change", so it renders as nothing
 * rather than as a flat zero.
 */
const Delta = ({ delta }: { delta: number | null | undefined }) => {
  if (delta === null || delta === undefined) return null;
  if (delta === 0) return <span className="text-xs text-muted-foreground">·</span>;
  const up = delta > 0;
  return (
    <span
      className={`text-xs tabular-nums ${up ? 'text-emerald-600' : 'text-destructive'}`}
      title={`${Math.abs(delta)} ${up ? 'more' : 'fewer'} than the previous period`}
    >
      {up ? '+' : '−'}{Math.abs(delta)}
    </span>
  );
};

/**
 * The signed-in person's OWN queue.
 *
 * This page is an org leaderboard — counts across the whole organisation,
 * nothing self-scoped. That is a scoreboard, and a scoreboard is not a to-do
 * list: a recruiter opening it saw how the team was doing and nothing about
 * their own morning.
 *
 * It sits ABOVE the scoreboard because that is the order of the question
 * people actually arrive with. The data is self-scoped server-side
 * (`/staffing/my-work`), so there is nothing to filter here.
 */
const MyWork = () => {
  const nav = useNavigate();
  const state = useRemoteData(['staffing', 'my-work'], () => StaffingScreens.myWork());

  if (state.status === 'loading') {
    return <div className="h-24 animate-pulse rounded-xl border border-border bg-card" />;
  }
  // A failure must not render as "you have nothing to do" — that is a claim
  // an unanswered request cannot support.
  if (state.status !== 'ok') {
    return (
      <Panel title="Your work">
        <div className="flex items-center gap-3 py-2 text-sm text-muted-foreground">
          <span>Couldn&apos;t load your work just now.</span>
          <button type="button" onClick={() => void state.retry()}
            className="rounded-lg border border-border px-2.5 py-1 text-sm font-medium hover:bg-accent">
            Retry
          </button>
        </div>
      </Panel>
    );
  }

  const w = state.data;
  const roles = w.assigned_roles ?? [];
  const nothing = roles.length === 0 && !w.owned_open_requirements;

  return (
    <Panel title="Your work">
      {nothing ? null : (
        <p className="mb-2 text-sm text-muted-foreground" data-testid="my-work-summary">
          {`${w.open_seats_assigned} open position${w.open_seats_assigned === 1 ? '' : 's'} on ${roles.length} requirement${roles.length === 1 ? '' : 's'} assigned to you`}
        </p>
      )}
      {nothing ? (
        <p className="py-2 text-sm text-muted-foreground">
          Nothing is assigned to you yet. The board below is the team&apos;s.
        </p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs uppercase text-muted-foreground">
              <th className="py-1.5 font-medium">Requirement</th>
              <th className="py-1.5 font-medium">Opportunity</th>
              <th className="py-1.5 font-medium">Stage</th>
              <th className="py-1.5 text-right font-medium">Open</th>
            </tr>
          </thead>
          <tbody>
            {roles.map((r) => (
              <tr key={r.role_id}
                className="cursor-pointer border-t border-border/60 hover:bg-accent/40"
                onClick={() => nav(`/requirements?requirement_id=${r.requirement_id}`)}>
                <td className="py-2 font-medium text-foreground">{r.role_title}</td>
                <td className="py-2 text-muted-foreground">
                  {r.requirement_title}
                  {r.account_name ? <span className="text-xs"> · {r.account_name}</span> : null}
                </td>
                <td className="py-2"><StagePill stage={r.stage} /></td>
                <td className="py-2 text-right font-semibold tabular-nums">{r.open_seats}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {w.owned_open_requirements ? (
        <button type="button" onClick={() => nav('/requirements?status=open&mine=1')}
          className="mt-2 text-xs text-primary hover:underline">
          {w.owned_open_requirements} open {w.owned_open_requirements === 1 ? 'opportunity' : 'opportunities'} you own
        </button>
      ) : null}
      {/* 2026-12-11 (Srikanth): no developer notes on the board - the
          "Not included: leads, activities" line is gone; the server still
          returns `honest_gaps` for anyone who needs it. */}
    </Panel>
  );
};

const PeopleTable = ({
  rows, unit, onOpen, money = false, who = 'Owner',
}: {
  rows: StaffingDashboard['top_positions_won']; unit: string;
  /** Omitted for the recruiter board: a recruiter owns no opportunities, so
   *  "their" list would be empty - the row is not a link there. */
  onOpen?: (id: string) => void; money?: boolean; who?: string;
}) => (
  <table className="w-full text-sm">
    <thead><tr className="text-left text-xs uppercase text-muted-foreground"><th className="w-8 py-1.5 font-medium">#</th><th className="py-1.5 font-medium">{who}</th><th className="py-1.5 text-right font-medium" title="This period, and the change from the one before it">{unit}</th>{money && <th className="py-1.5 text-right font-medium" title="Monthly profit of the positions won in this period">Profit / mo</th>}</tr></thead>
    <tbody>
      {rows.map((r) => (
        <tr key={r.user_id} data-you={r.is_you ? 'true' : undefined}
          className={cn('border-t border-border/60', onOpen && 'cursor-pointer hover:bg-accent/40', r.is_you && 'bg-primary/5 font-medium')}
          onClick={onOpen ? () => onOpen(r.user_id) : undefined}>
          <td className="py-2 text-muted-foreground">{r.rank}</td>
          <td className="py-2">
            <span className="inline-flex items-center gap-2"><Avatar name={r.name} />{r.name}{r.is_you && <span className="text-xs text-muted-foreground">(you)</span>}</span>
            {/* Starts leaders: the type mix behind the count, so one big SOW
                reads as one (2026-12-14). */}
            {r.mix && r.mix.length > 0 && (
              <span className="mt-0.5 block pl-8 text-xs text-muted-foreground" data-testid={`starts-mix-${r.user_id}`}>
                {r.mix.map((m) => `${m.count} ${m.label}`).join(' · ')}
              </span>
            )}
          </td>
          <td className="py-2 text-right tabular-nums">
            <span className="inline-flex items-baseline gap-1.5">
              <span className="font-semibold">{r.count}</span>
              <Delta delta={r.delta} />
            </span>
          </td>
          {money && <td className="py-2 text-right tabular-nums text-muted-foreground">{fmtMoney(r.monthly_profit)}</td>}
        </tr>
      ))}
      {!rows.length && <tr><td colSpan={money ? 4 : 3} className="py-4 text-center text-muted-foreground">Nothing in this period yet.</td></tr>}
    </tbody>
  </table>
);

export default StaffingToday;
