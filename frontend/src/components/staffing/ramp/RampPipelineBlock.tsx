/**
 * Pipeline by stage — open leads (their estimates), then released roles,
 * interviews and offers, each with the positions in it, the money it would
 * make and that money PROJECTED by the stage's win % (value × win %).
 *
 * 2026-12-09 (Srikanth & Narahari, point 5): the Win % column is gone from
 * the table — it stays a setting (Settings → Staffing benchmarks) — and the
 * block leads with what they asked to SEE:
 *   - target cards, one per kind of money (never added together): won in
 *     the period + projected against the org's target, This week / This quarter;
 *   - a funnel, one bar per stage, its length the open positions in it, its
 *     label the projected money; a bar opens the same rows its Positions
 *     number does.
 *
 * Every Positions count (and funnel bar) is a link to the rows it counts: the
 * open leads, or the opportunities holding an open role at that row's stages —
 * with the same type filter, and the same owner when an Account Executive
 * sees their own.
 *
 * 2026-12-14 (Sagar: one period per screen): the block has NO period control
 * of its own - the Today page's Period dropdown drives its target cards
 * (`period` prop). Targets exist per week, month and quarter only; for This
 * year / All time the cards are not drawn and the block says why, rather than
 * measuring a year against a quarter's target. The funnel is what is OPEN now
 * whatever the period, and says so.
 *
 * Every figure — projected, won, target, gap, percent — is the server's
 * (`GET /staffing/ramp/pipeline`, Formula Library); this file prints and
 * sizes bars, it never computes money.
 */
import { useState } from 'react';
import { ChevronDown, Layers } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { PipelineRolesSheet } from './PipelineRolesSheet';
import {
  Staffing,
  type StaffingPipelineRoleStage,
  type StaffingPipelinePeriod,
  type StaffingPipelineTarget,
  type StaffingRampPipeline,
  type StaffingRampPipelineRow,
} from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';
import { Panel } from '@/components/staffing/StaffingUI';
import { fmtMoney } from '@/components/staffing/staffingMoney';
import { moneyColumnsFor, NotLoaded, RAMP_TYPES, Segmented, totalWeighted, weeklyGpTypes } from './rampShared';

const TITLE = 'Pipeline by stage';
const TYPES = RAMP_TYPES.map((t) => (t.value ? t : { ...t, label: 'All' }));
const TARGET_PERIODS: StaffingPipelinePeriod[] = ['week', 'month', 'quarter'];
const PERIOD_WORDS: Record<StaffingPipelinePeriod, string> = {
  week: 'this week', month: 'this month', quarter: 'this quarter',
};

/** Slot 1 of the validated categorical palette — won solid, projected a tint. */
const BAR = 'bg-[#2a78d6] dark:bg-[#3987e5]';
const BAR_LIGHT = 'bg-[#2a78d6]/35 dark:bg-[#3987e5]/40';

/** Where a row's Positions count leads. */
export const positionsHref = (r: StaffingRampPipelineRow, d: StaffingRampPipeline): string => {
  const p = new URLSearchParams();
  if (d.staffing_type) p.set('type', d.staffing_type);
  if (d.owner_user_id) p.set('owner', d.owner_user_id);
  if (r.key === 'leads') {
    p.set('status', 'open');
    return `/leads?${p.toString()}`;
  }
  p.set('stage', r.stages.join(','));
  return `/requirements?${p.toString()}`;
};

const fmtDay = (iso: string): string => {
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
};

/** Which target cards a type filter shows — the same rule as the columns. */
const showsTarget = (t: StaffingPipelineTarget, type: string): boolean => {
  const show = moneyColumnsFor(type);
  return t.key === 'weekly_gp' ? show.weeklyGp : t.key === 'hiring_fees' ? show.hiringFees : show.sowProfit;
};

const pct = (part: number, whole: number) => (whole > 0 ? Math.max(0, Math.min(100, (part / whole) * 100)) : 0);

export const TargetCard = ({ t, type, period }: { t: StaffingPipelineTarget; type: string; period: StaffingPipelinePeriod }) => {
  const label = t.key === 'weekly_gp' ? `Weekly GP (${weeklyGpTypes(type)})` : t.label;
  const won = t.won ?? 0;
  const projected = t.projected ?? 0;
  const withProjected = t.counts_projected;
  const covered = t.covered ?? (withProjected ? won + projected : won);
  // The bar's scale: the target, or what is covered when that is more — so a
  // target beaten still draws the target as a mark inside the bar.
  const scale = Math.max(t.target ?? 0, covered);
  const covers = t.target_set && t.gap === 0;
  return (
    <div className="rounded-lg bg-muted/40 p-3" data-testid={`pipeline-target-${t.key}`}>
      <div className="text-xs text-muted-foreground">
        {label} · {PERIOD_WORDS[period] ?? period}
      </div>
      <div className="mt-0.5 text-lg font-semibold tabular-nums">
        {fmtMoney(covered)}{' '}
        <span className="text-xs font-normal text-muted-foreground">
          {t.target_set ? `of ${fmtMoney(t.target)} target` : withProjected ? 'won + projected' : 'won'}
        </span>
      </div>
      <div
        className="relative mt-1.5 flex h-2 overflow-hidden rounded bg-muted"
        role="img"
        aria-label={`Won ${fmtMoney(won)}${withProjected ? `, projected ${fmtMoney(projected)}` : ''}${t.target_set ? `, target ${fmtMoney(t.target)}` : ''}`}
      >
        {scale > 0 && (
          <>
            <div className={BAR} style={{ width: `${pct(won, scale)}%` }} data-testid={`pipeline-target-${t.key}-won`} />
            {withProjected && won > 0 && projected > 0 && <div className="w-0.5 bg-background" />}
            {withProjected && <div className={BAR_LIGHT} style={{ width: `${pct(projected, scale)}%` }} />}
            {t.target_set && covered > (t.target ?? 0) && (
              <div className="absolute inset-y-0 w-0.5 bg-foreground" style={{ left: `${pct(t.target ?? 0, scale)}%` }} />
            )}
          </>
        )}
      </div>
      {/* 2026-12-11 (Srikanth): the figures only - no explanation on the board. */}
      <div className="mt-1.5 text-xs text-muted-foreground" data-testid={`pipeline-target-${t.key}-text`}>
        Won {fmtMoney(won)} · {fmtMoney(projected)} projected
        {t.target_set ? (
          covers ? (
            <span className="font-medium text-emerald-700 dark:text-emerald-400"> · target met ({t.pct}%)</span>
          ) : (
            <span className="font-medium text-amber-700 dark:text-amber-400"> · gap {fmtMoney(t.gap)} ({t.pct}%)</span>
          )
        ) : (
          <span> · no target</span>
        )}
      </div>
    </div>
  );
};

const MoneyTH = ({ title, hint }: { title: string; hint: string }) => (
  <th className="py-1.5 pr-2 text-right align-bottom font-medium" title={hint}>
    {title}
    <span className="block text-xs font-normal normal-case text-muted-foreground">total → projected</span>
  </th>
);

/** The line under a stage name: what its bar counts, in the words of the rows
 *  its click opens - leads for the leads bar, roles for an opportunity bar. */
export const funnelCountLabel = (r: StaffingRampPipelineRow): string => {
  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  return r.key === 'leads'
    ? `${plural(r.count, 'lead', 'leads')} · ${plural(r.seats, 'est. position', 'est. positions')}`
    : `${plural(r.count, 'req', 'reqs')} · ${plural(r.seats, 'position', 'positions')}`;
};

/** One funnel bar per stage — length = open positions, label = projected money.
 *  The leads bar opens the open leads; an opportunity bar opens the ROLES at
 *  that stage (`onRoles`), whose rows add up to the bar. */
const Funnel = ({ d, type, onRoles }: { d: StaffingRampPipeline; type: string; onRoles: (k: StaffingPipelineRoleStage) => void }) => {
  const show = moneyColumnsFor(type);
  const max = Math.max(1, ...d.rows.map((r) => r.seats));
  return (
    <div className="space-y-1.5" data-testid="pipeline-funnel">
      {d.rows.map((r) => {
        const money = [
          show.weeklyGp && `GP ${fmtMoney(r.weighted_weekly_gp)}/wk`,
          show.hiringFees && `Fees ${fmtMoney(r.weighted_hiring_fees)}`,
          show.sowProfit && `SOW ${fmtMoney(r.weighted_sow_profit)}`,
        ].filter(Boolean).join(' · ');
        const width = r.seats > 0 ? Math.max(4, (r.seats / max) * 100) : 0;
        const bar = (
          <>
            <span
              className={cn('flex h-full items-center justify-center rounded text-xs font-semibold text-white transition-opacity group-hover:opacity-85', BAR)}
              style={{ width: `${width}%`, minWidth: r.seats > 0 ? '2rem' : 0 }}
            >
              {r.seats > 0 ? r.seats : ''}
            </span>
            {r.seats === 0 && <span className="text-xs text-muted-foreground">0</span>}
          </>
        );
        const barCls = 'group flex h-7 w-full items-center justify-center rounded bg-muted/50';
        return (
          <div key={r.key} className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] items-center gap-3 sm:grid-cols-[11rem_minmax(0,1fr)_minmax(0,16rem)]">
            <span className="min-w-0">
              <span className="block truncate text-sm text-foreground" title={r.label}>{r.label.replace(/ \(.*\)$/, '')}</span>
              <span className="block truncate text-xs text-muted-foreground" data-testid={`pipeline-funnel-${r.key}-count`}>
                {funnelCountLabel(r)}
              </span>
            </span>
            {r.key === 'leads' ? (
              <Link to={positionsHref(r, d)} data-testid={`pipeline-funnel-${r.key}`}
                title={`${funnelCountLabel(r)} — open these leads`} className={barCls}>
                {bar}
              </Link>
            ) : (
              <button type="button" onClick={() => onRoles(r.key as StaffingPipelineRoleStage)}
                data-testid={`pipeline-funnel-${r.key}`}
                title={`${funnelCountLabel(r)} — see the requirements at this stage`} className={barCls}>
                {bar}
              </button>
            )}
            <span className="col-span-2 text-xs tabular-nums text-muted-foreground sm:col-span-1" data-testid={`pipeline-funnel-${r.key}-money`}>
              {money || '—'}
            </span>
          </div>
        );
      })}
    </div>
  );
};

export const RampPipelineBlock = ({ period: pagePeriod = 'week' }: { period?: string }) => {
  const [type, setType] = useState('');
  // The page's period, when targets exist for it; otherwise the funnel is
  // still asked for (it is open-now) and the target cards are withheld.
  const hasTargets = (TARGET_PERIODS as string[]).includes(pagePeriod);
  const period: StaffingPipelinePeriod = hasTargets ? (pagePeriod as StaffingPipelinePeriod) : 'quarter';
  // The table repeats the funnel's stages with the detail (totals before
  // win %, days in stage, the total row) — it opens on demand.
  const [details, setDetails] = useState(false);
  const [rolesFor, setRolesFor] = useState<StaffingPipelineRoleStage | null>(null);
  const state = useRemoteData(
    ['staffing', 'ramp', 'pipeline', type, period],
    () => Staffing.rampPipeline(type || null, period),
    { isEmpty: () => false, keepPrevious: true },
  );

  const controls = (
    <div className="flex flex-wrap items-center gap-3">
      <Segmented label="Type" testid="pipeline-type" options={TYPES} value={type} onChange={setType} />
    </div>
  );

  const notLoaded = NotLoaded({ state, title: TITLE, action: controls });
  if (notLoaded) return notLoaded;
  if (state.status !== 'ok' && state.status !== 'partial') {
    return (
      <Panel title={TITLE} icon={Layers} action={controls}>
        <p className="py-2 text-sm text-muted-foreground">No pipeline to show.</p>
      </Panel>
    );
  }

  const d = state.data;
  const t = d.total;
  // Only the money columns (and target cards) that can hold the selected type.
  const show = moneyColumnsFor(type);
  const targets = hasTargets ? (d.targets ?? []).filter((x) => showsTarget(x, type)) : [];
  return (
    <Panel title={TITLE} icon={Layers} action={controls}>
      <div className={cn('space-y-4', state.refreshing && 'opacity-60')} data-testid="ramp-pipeline">
        {targets.length > 0 && (
          <div>
            <div className={cn('grid gap-3', targets.length > 1 && 'md:grid-cols-3')} data-testid="pipeline-targets">
              {targets.map((x) => <TargetCard key={x.key} t={x} type={type} period={d.period ?? period} />)}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1.5"><span className={cn('h-2.5 w-2.5 rounded-sm', BAR)} /> Won</span>
              <span className="inline-flex items-center gap-1.5"><span className={cn('h-2.5 w-2.5 rounded-sm', BAR_LIGHT)} /> Projected</span>
              {d.period_start && (
                <span data-testid="pipeline-period-text">Since {fmtDay(d.period_start)}</span>
              )}
            </div>
          </div>
        )}

        {!hasTargets && (
          <p className="text-xs text-muted-foreground" data-testid="pipeline-no-target-period">
            Targets are set per week, month and quarter - pick one of those in Period to compare.
          </p>
        )}

        <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground" data-testid="pipeline-funnel-caption">
          Open now
        </div>
        <Funnel d={d} type={type} onRoles={setRolesFor} />

        <button
          type="button"
          onClick={() => setDetails((v) => !v)}
          aria-expanded={details}
          aria-controls="pipeline-details"
          data-testid="pipeline-details-toggle"
          className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline"
        >
          <ChevronDown className={cn('h-4 w-4 transition-transform', details && 'rotate-180')} aria-hidden />
          {details ? 'Hide details' : 'Show details'}
        </button>

        {details && (
        <div className="overflow-x-auto" id="pipeline-details" data-testid="pipeline-details">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase text-muted-foreground">
                <th className="py-1.5 pr-2 align-bottom font-medium">Pipeline stage</th>
                <th className="py-1.5 pr-2 text-right align-bottom font-medium">
                  Positions
                  <span className="block text-xs font-normal normal-case text-muted-foreground">open</span>
                </th>
                {show.weeklyGp && (
                  <MoneyTH title={`Weekly GP (${weeklyGpTypes(type, true)})`} hint="T&M and Enterprise: gross profit per week, total and projected by the stage's win %" />
                )}
                {show.hiringFees && (
                  <MoneyTH title="Hiring fees (Full-Time)" hint="Full-Time: one-time hiring fees, total and projected by the stage's win %" />
                )}
                {show.sowProfit && (
                  <MoneyTH title="SOW profit" hint="SOW: project profit, total and projected by the stage's win %" />
                )}
                <th className="py-1.5 text-right align-bottom font-medium">Avg. days in stage</th>
              </tr>
            </thead>
            <tbody>
              {d.rows.map((r) => (
                <tr key={r.key} className="border-t border-border/60" data-testid={`pipeline-row-${r.key}`}>
                  <td className="py-2 pr-2 font-medium text-foreground">{r.label}</td>
                  <td className="py-2 pr-2 text-right tabular-nums">
                    {r.key === 'leads' ? (
                      <Link to={positionsHref(r, d)} data-testid={`pipeline-positions-${r.key}`}
                        title="Open these leads" className="font-medium text-primary hover:underline">
                        {r.seats}
                      </Link>
                    ) : (
                      <button type="button" onClick={() => setRolesFor(r.key as StaffingPipelineRoleStage)}
                        data-testid={`pipeline-positions-${r.key}`} title="See the requirements at this stage"
                        className="font-medium text-primary hover:underline">
                        {r.seats}
                      </button>
                    )}
                  </td>
                  {show.weeklyGp && <td className="py-2 pr-2 text-right tabular-nums">{totalWeighted(r.weekly_gp, r.weighted_weekly_gp)}</td>}
                  {show.hiringFees && <td className="py-2 pr-2 text-right tabular-nums">{totalWeighted(r.hiring_fees, r.weighted_hiring_fees)}</td>}
                  {show.sowProfit && <td className="py-2 pr-2 text-right tabular-nums">{totalWeighted(r.sow_profit, r.weighted_sow_profit)}</td>}
                  <td className="py-2 text-right tabular-nums text-muted-foreground">{r.avg_days_in_stage ?? '—'}</td>
                </tr>
              ))}
              <tr className="border-t-2 border-border font-semibold" data-testid="pipeline-total">
                <td className="py-2 pr-2">Total active pipeline</td>
                <td className="py-2 pr-2 text-right tabular-nums">{t.seats}</td>
                {show.weeklyGp && <td className="py-2 pr-2 text-right tabular-nums">{totalWeighted(t.weekly_gp, t.weighted_weekly_gp)}</td>}
                {show.hiringFees && <td className="py-2 pr-2 text-right tabular-nums">{totalWeighted(t.hiring_fees, t.weighted_hiring_fees)}</td>}
                {show.sowProfit && <td className="py-2 pr-2 text-right tabular-nums">{totalWeighted(t.sow_profit, t.weighted_sow_profit)}</td>}
                <td className="py-2 text-right">—</td>
              </tr>
            </tbody>
          </table>
        </div>
        )}
      </div>
      <PipelineRolesSheet stage={rolesFor} staffingType={type || null} onClose={() => setRolesFor(null)} />
    </Panel>
  );
};

export default RampPipelineBlock;
