/**
 * AE ramp & recency — one row per Account Executive, laid out like the
 * client's "AE Ramp & Recency Scorecard": activity counts as Week / MTD (deals
 * as MTD / QTD) pairs, how long since their last client interview and last
 * deal, what they are running at, and whether they are on track for their
 * cohort. The reporting period is stated once above the table, as the
 * client's dashboard does — QTD is the org's fiscal quarter.
 *
 * The status is a DETERMINISTIC RULE (the org's ramp benchmarks, Settings →
 * Staffing benchmarks), not a prediction — so its source pill says "rule" and
 * the misses render as the plain sentences the server wrote. Every number is
 * the server's (`GET /staffing/ramp/scorecard`); this file only prints them.
 */
import { Fragment, useState } from 'react';
import { ChevronDown, ChevronRight, Flag, Gauge } from 'lucide-react';
import { EvidencePill } from '@/components/enterprise';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { Staffing, type StaffingPeriodCounts, type StaffingScorecard, type StaffingScorecardRow } from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';
import { Panel, Pill, shortDate } from '@/components/staffing/StaffingUI';
import { fmtMoney } from '@/components/staffing/staffingMoney';
import { moneyColumnsFor, NotLoaded, RAMP_TYPES, Segmented, weeklyGpTypes } from './rampShared';

const TITLE = 'AE ramp & recency';

const TEAMS = [
  { value: 'all', label: 'Everyone' },
  { value: 'mine', label: 'My team' },
];

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** "2026-12-07" → Date parts, read as a calendar day (no time-zone shift). */
const ymd = (iso: string) => {
  const [y, m, d] = iso.split('-').map(Number);
  return { y, m, d };
};

/** The client's "Reporting Period" line: Week of Dec 7–13 · MTD: Dec 2026 · QTD: Q4 FY2026 (from Oct 1). */
export const reportingLine = (r: StaffingScorecard['reporting']) => {
  const ws = ymd(r.week_start);
  const we = ymd(r.week_end);
  const ms = ymd(r.month_start);
  const qs = ymd(r.quarter_start);
  const week = ws.m === we.m
    ? `${MONTHS[ws.m - 1]} ${ws.d}–${we.d}`
    : `${MONTHS[ws.m - 1]} ${ws.d} – ${MONTHS[we.m - 1]} ${we.d}`;
  return {
    week: `Week of ${week}, ${we.y}`,
    mtd: `${MONTHS[ms.m - 1]} ${ms.y}`,
    qtd: `${r.quarter_label} (from ${MONTHS[qs.m - 1]} ${qs.d})`,
  };
};

/** "4 / 4" — the first figure is the one the column leads with. */
const Pair = ({ a, b }: { a: number; b: number }) => (
  <span className="tabular-nums whitespace-nowrap"><span className="font-semibold text-foreground">{a}</span>
    <span className="text-muted-foreground"> / {b}</span></span>
);
const wkMtd = (c: StaffingPeriodCounts) => <Pair a={c.week} b={c.mtd} />;
const mtdQtd = (c: StaffingPeriodCounts) => <Pair a={c.mtd} b={c.qtd} />;

/** "Nov 20 (12d ago)" — red when the server flagged it past the org's limit. */
const Recency = ({ on, days, flagged, none }: { on: string | null; days: number | null; flagged: boolean; none: string }) => {
  if (!on) return <span className={cn(flagged ? 'text-destructive' : 'text-muted-foreground')}>{none}</span>;
  return (
    <span className={cn('tabular-nums', flagged && 'font-medium text-destructive')}>
      {shortDate(on)}{days !== null && <span className="text-xs"> ({days === 0 ? 'today' : `${days}d ago`})</span>}
    </span>
  );
};

/**
 * The verdict. "5 behind" read as "5 submissions behind" in the 2026-12-08
 * demo (Srikanth) — it means 5 targets missed — so a miss is shown as what it
 * is: a red flag, with how many. Click the row for each flag in words.
 */
export const StatusPill = ({ row }: { row: StaffingScorecardRow }) => {
  if (row.status === 'on_track') return <Pill tone="green">On track</Pill>;
  if (row.status === 'behind') {
    const n = row.misses.length;
    return (
      <span title={`${n} red flag${n === 1 ? '' : 's'} against the ${row.cohort_label ?? 'cohort'} benchmarks — click the row to see each one`}
        data-testid={`red-flags-${row.user_id}`}
        className="inline-flex items-center gap-1 rounded-full bg-red-500/10 px-2 py-0.5 text-sm font-semibold tabular-nums text-red-700 dark:text-red-300">
        <Flag className="h-3.5 w-3.5 fill-current" aria-hidden />
        {n}
        <span className="sr-only"> red flag{n === 1 ? '' : 's'}</span>
      </span>
    );
  }
  return <Pill>Cohort not set</Pill>;
};

const TH = ({ children, sub, right }: { children: string; sub?: string; right?: boolean }) => (
  <th className={cn('py-1.5 pr-2 align-bottom font-medium', right && 'text-right')}>
    {children}
    {sub && <span className="block text-xs font-normal normal-case text-muted-foreground">{sub}</span>}
  </th>
);

export const AeScorecardBlock = () => {
  const [team, setTeam] = useState<'all' | 'mine'>('all');
  const [type, setType] = useState('');
  const [open, setOpen] = useState<string | null>(null);

  const state = useRemoteData(
    ['staffing', 'ramp', 'scorecard', team, type],
    () => Staffing.rampScorecard({ period: 'week', team, staffing_type: type || null }),
    { isEmpty: () => false, keepPrevious: true },
  );

  const canSeeTeam = state.status === 'ok' || state.status === 'partial' ? state.data.can_see_team : false;


  const controls = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      {canSeeTeam && (
        <Segmented label="Team" testid="scorecard-team" options={TEAMS} value={team}
          onChange={(v) => setTeam(v as 'all' | 'mine')} />
      )}
      <Segmented label="Type" testid="scorecard-type" options={RAMP_TYPES} value={type} onChange={setType} />
    </div>
  );

  const notLoaded = NotLoaded({ state, title: TITLE, action: controls });
  if (notLoaded) return notLoaded;
  if (state.status !== 'ok' && state.status !== 'partial') {
    return (
      <Panel title={TITLE} icon={Gauge} action={controls}>
        <p className="py-2 text-sm text-muted-foreground">No Account Executives to show.</p>
      </Panel>
    );
  }

  const d = state.data;
  const rp = reportingLine(d.reporting);
  // Only the money columns that can hold the selected type (no SOW column here:
  // a SOW-only view shows no money column at all rather than a column of $0).
  const show = moneyColumnsFor(type);
  const cols = 10 + Number(show.weeklyGp) + Number(show.hiringFees);
  return (
    <Panel title={TITLE} icon={Gauge} action={controls}>
      <p className="mb-2 text-sm text-muted-foreground" data-testid="scorecard-reporting">
        <span className="font-medium text-foreground">Reporting period:</span> {rp.week}
        {' · '}<span className="font-medium text-foreground">Month-to-date (MTD):</span> {rp.mtd}
        {' · '}<span className="font-medium text-foreground">Quarter-to-date (QTD):</span> {rp.qtd}
      </p>
      <div className={cn('overflow-x-auto', state.refreshing && 'opacity-60')} data-testid="ae-scorecard">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs uppercase text-muted-foreground">
              <TH>Account Executive</TH>
              <TH>Tenure</TH>
              <TH>Ramp cohort</TH>
              <TH right sub="Wk / MTD">Net-new meetings</TH>
              <TH right sub="Wk / MTD">Total meetings</TH>
              <TH right sub="Wk / MTD">Client interviews</TH>
              <TH>Last interview date</TH>
              <TH right sub="MTD / QTD">Deals won</TH>
              <TH>Last deal date</TH>
              {show.weeklyGp && <TH right sub={weeklyGpTypes(type)}>Weekly GP run-rate</TH>}
              {show.hiringFees && <TH right sub="Full-Time · QTD">Hiring fees</TH>}
              <TH>vs. cohort</TH>
            </tr>
          </thead>
          <tbody>
            {d.rows.map((r) => {
              const expanded = open === r.user_id;
              const toggle = () => setOpen(expanded ? null : r.user_id);
              return (
                <Fragment key={r.user_id}>
                  <tr className="cursor-pointer border-t border-border/60 hover:bg-accent/40" onClick={toggle}
                    aria-expanded={expanded} data-testid={`scorecard-row-${r.user_id}`}>
                    <td className="py-2 pr-2 font-medium text-foreground">
                      <span className="inline-flex items-center gap-1">
                        {expanded ? <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" /> : <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />}
                        {r.name}
                      </span>
                    </td>
                    <td className="py-2 pr-2 tabular-nums text-muted-foreground">
                      {r.tenure_days === null ? 'Hire date not set' : `${r.tenure_days} days`}
                    </td>
                    <td className="py-2 pr-2">{r.cohort_label ? <Pill tone="blue">{r.cohort_label}</Pill> : <span className="text-muted-foreground">—</span>}</td>
                    <td className="py-2 pr-2 text-right" data-testid="cell-net-new">{wkMtd(r.counts.net_new_meetings)}</td>
                    <td className="py-2 pr-2 text-right" data-testid="cell-meetings">{wkMtd(r.counts.meetings)}</td>
                    <td className="py-2 pr-2 text-right" data-testid="cell-interviews">{wkMtd(r.counts.interviews)}</td>
                    <td className="py-2 pr-2" data-testid="last-interview">
                      <Recency on={r.last_interview_on} days={r.days_since_interview} flagged={r.flags.includes('interview')} none="None yet" />
                    </td>
                    <td className="py-2 pr-2 text-right" data-testid="cell-deals">{mtdQtd(r.counts.deals_won)}</td>
                    <td className="py-2 pr-2" data-testid="last-deal">
                      <Recency on={r.last_deal_on} days={r.days_since_deal} flagged={r.flags.includes('deal')} none="— (Pending)" />
                    </td>
                    {show.weeklyGp && <td className="py-2 pr-2 text-right tabular-nums" data-testid="cell-weekly-gp">{fmtMoney(r.weekly_gp_run_rate)}</td>}
                    {show.hiringFees && <td className="py-2 pr-2 text-right tabular-nums" data-testid="cell-hiring-fees">{fmtMoney(r.hiring_fees_qtd)}</td>}
                    <td className="py-2"><StatusPill row={r} /></td>
                  </tr>
                  {expanded && (
                    <tr className="bg-muted/30" data-testid={`scorecard-misses-${r.user_id}`}>
                      <td colSpan={cols} className="px-3 py-2">
                        <div className="flex items-start gap-2">
                          <EvidencePill source="heuristic" label="rule" />
                          {r.misses.length ? (
                            <ul className="list-disc space-y-0.5 pl-4 text-sm text-foreground">
                              {r.misses.map((m) => <li key={m.code}>{m.text}</li>)}
                            </ul>
                          ) : (
                            <p className="text-sm text-muted-foreground">
                              {r.status === 'not_set'
                                ? 'No cohort to measure against — set a hire date in Settings → Users.'
                                : 'Meeting every benchmark for their cohort.'}
                            </p>
                          )}
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
            {!d.rows.length && (
              <tr><td colSpan={cols} className="py-4 text-center text-muted-foreground">No Account Executives to show.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </Panel>
  );
};

export default AeScorecardBlock;
