/**
 * Staffing money — which rate fields each requirement TYPE has, how money is
 * shown, and the live profit preview for the forms.
 *
 * NO ARITHMETIC LIVES HERE. Every figure (profit per hour, margin, monthly
 * profit, hiring fee) is computed by the server's Formula Library
 * (src/services/revenue_formulas.py) and arrives on the row, or — while a
 * person is still typing — from POST /staffing/money/preview. This module only
 * decides which boxes to show and how to print the numbers it is given.
 *
 * The field lists mirror staffing_rules.TYPE_MONEY_FIELDS (the server keeps
 * only the fields a type uses, whatever the form sends).
 */
import { useEffect, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { DollarSign, Percent, PieChart as PieIcon, TrendingUp } from 'lucide-react';
import { MetricCard } from '@/components/enterprise';
import {
  Staffing,
  type StaffingLead,
  type StaffingMoneyPreview,
  type StaffingMoneyWorking,
  type StaffingMoneyPreviewRow,
  type StaffingLeadEstimate,
  type StaffingMoneyWithLeads,
  type StaffingRequirement,
} from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';
import { INPUT_CLS, LABEL_CLS } from './staffingShared';

export type MoneyKey =
  | 'bill_rate' | 'pay_rate' | 'vms_fee_pct' | 'salary' | 'fee_pct' | 'project_value' | 'project_cost';

export type MoneyInput = { key: MoneyKey; label: string; placeholder: string; required: boolean };

const BILL: MoneyInput = { key: 'bill_rate', label: 'Bill rate ($/hr)', placeholder: 'e.g. 95', required: true };
const PAY: MoneyInput = { key: 'pay_rate', label: 'Pay rate ($/hr)', placeholder: 'e.g. 70', required: true };
const VMS: MoneyInput = { key: 'vms_fee_pct', label: 'VMS fee %', placeholder: 'optional, e.g. 3', required: false };
const SALARY: MoneyInput = { key: 'salary', label: 'Salary ($/year)', placeholder: 'e.g. 150000', required: true };
const FEE: MoneyInput = { key: 'fee_pct', label: 'Fee %', placeholder: 'e.g. 20', required: true };
const VALUE: MoneyInput = { key: 'project_value', label: 'Project value ($)', placeholder: 'e.g. 640000', required: true };
const COST: MoneyInput = { key: 'project_cost', label: 'Estimated cost ($)', placeholder: 'e.g. 522000', required: true };

/** The rate fields of each requirement type. */
export const MONEY_INPUTS: Record<string, MoneyInput[]> = {
  tm_consulting: [BILL, PAY],
  enterprise_account: [BILL, PAY, VMS],
  full_time: [SALARY, FEE],
  sow_package: [VALUE, COST],
};

/** A lead's estimates: the same fields, all optional, no VMS fee. */
export const LEAD_MONEY_INPUTS: Record<string, MoneyInput[]> = Object.fromEntries(
  Object.entries(MONEY_INPUTS).map(([t, list]) => [
    t,
    list.filter((f) => f.key !== 'vms_fee_pct').map((f) => ({ ...f, label: `Est. ${f.label.charAt(0).toLowerCase()}${f.label.slice(1)}`, required: false })),
  ]),
);

export const ALL_MONEY_KEYS: MoneyKey[] = ['bill_rate', 'pay_rate', 'vms_fee_pct', 'salary', 'fee_pct', 'project_value', 'project_cost'];
export type MoneyValues = Partial<Record<MoneyKey, string>>;

/** Form strings → API numbers, keeping only the fields this type uses. */
export const moneyPayload = (type: string, values: MoneyValues, inputs = MONEY_INPUTS) => {
  const out: Record<string, number | null> = {};
  for (const f of inputs[type] ?? []) {
    const v = (values[f.key] ?? '').trim();
    out[f.key] = v === '' ? null : Number(v);
  }
  return out;
};

/** The first required field still blank, or null. */
export const firstMissing = (type: string, values: MoneyValues): MoneyInput | null =>
  (MONEY_INPUTS[type] ?? []).find((f) => f.required && !(values[f.key] ?? '').trim()) ?? null;

/** The first field holding something that is not a number ≥ 0, or null. */
export const firstInvalid = (type: string, values: MoneyValues, inputs = MONEY_INPUTS): MoneyInput | null =>
  (inputs[type] ?? []).find((f) => {
    const v = (values[f.key] ?? '').trim();
    return v !== '' && (!Number.isFinite(Number(v)) || Number(v) < 0);
  }) ?? null;

// ─── Formatting (printing numbers the server computed) ───────────────────────

export const fmtMoney = (n: number | null | undefined): string => {
  if (n === null || n === undefined) return '—';
  const sign = n < 0 ? '-' : '';
  const a = Math.abs(n);
  if (a >= 1_000_000) return `${sign}$${(a / 1_000_000).toFixed(2)}M`;
  if (a >= 10_000) return `${sign}$${(a / 1_000).toFixed(1)}K`;
  // Cents only matter on a rate ($15.60/hr), not on a monthly total.
  if (a >= 1_000) return `${sign}$${a.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
  const cents = !Number.isInteger(a);
  return `${sign}$${a.toLocaleString('en-US', { minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: 2 })}`;
};
export const fmtRate = (n: number | null | undefined): string =>
  n === null || n === undefined ? '—' : `${fmtMoney(n)} / hr`;
/**
 * The money words, ONCE (Manny's review, 2026-12-11: industry terms, no
 * interpretation). "Run rate" is what PLACED people earn each month - it is
 * running, not booked. An estimate on a lead or an open position is not
 * running yet, so it keeps "Est." and never says run rate. Pipeline = what
 * open work would add if it closed.
 */
export const MONEY_LABELS = {
  revenueRunRate: 'Monthly revenue run rate',
  profitRunRate: 'Monthly profit run rate',
  hiringFees: 'One-time hiring fees',
  pipelineProfit: 'Pipeline monthly profit',
} as const;

export const fmtPct = (ratio: number | null | undefined): string =>
  ratio === null || ratio === undefined ? '—' : `${Math.round(ratio * 100)}%`;

/** "What the client pays" for a requirement, in the unit its type uses. */
export const billLabel = (r: Pick<StaffingRequirement, 'staffing_type' | 'bill_rate' | 'project_value' | 'salary'>): string => {
  if (r.staffing_type === 'full_time') return r.salary != null ? `${fmtMoney(r.salary)} salary` : '—';
  if (r.staffing_type === 'sow_package') return r.project_value != null ? `${fmtMoney(r.project_value)} fixed` : '—';
  return r.bill_rate != null ? fmtMoney(r.bill_rate) : '—';
};

/** "What we keep", in the unit its type uses. */
export const profitLabel = (r: Pick<StaffingRequirement, 'staffing_type' | 'profit_per_hour' | 'margin' | 'hiring_fee' | 'project_profit'>): string => {
  if (r.staffing_type === 'full_time') return r.hiring_fee != null ? `${fmtMoney(r.hiring_fee)} one-time` : '—';
  if (r.staffing_type === 'sow_package') return r.project_profit != null ? `${fmtMoney(r.project_profit)} total · ${fmtPct(r.margin)}` : '—';
  return r.profit_per_hour != null ? `${fmtMoney(r.profit_per_hour)} · ${fmtPct(r.margin)}` : '—';
};

/** A lead's estimated worth, in the unit its type uses. */
export const leadWorthLabel = (l: Pick<StaffingLead, 'staffing_type' | 'est_monthly_profit' | 'est_hiring_fees' | 'est_hiring_fee' | 'est_project_profit'>): string => {
  if (l.staffing_type === 'full_time') {
    const v = l.est_hiring_fees ?? l.est_hiring_fee;
    return v != null ? `${fmtMoney(v)} fee` : '—';
  }
  if (l.staffing_type === 'sow_package') return l.est_project_profit != null ? `${fmtMoney(l.est_project_profit)} total` : '—';
  return l.est_monthly_profit != null ? `${fmtMoney(l.est_monthly_profit)} / mo` : '—';
};

/** A preview row in words: "$25/hr · 26%", "$30,000 fee", "$118K profit · 18%". */
export const previewLabel = (type: string, p: StaffingMoneyPreviewRow | null | undefined): string => {
  if (!p || !p.has_rates) return '—';
  if (type === 'full_time') return `${fmtMoney(p.hiring_fee)} fee`;
  if (type === 'sow_package') return `${fmtMoney(p.project_profit)} profit · ${fmtPct(p.margin)}`;
  return `${fmtMoney(p.profit_per_hour)}/hr · ${fmtPct(p.margin)}`;
};

// ─── Live preview ────────────────────────────────────────────────────────────

/** Ask the server what these rates earn, 300 ms after the last keystroke. */
export const useMoneyPreview = (rows: Record<string, unknown>[], enabled = true): StaffingMoneyPreview | null => {
  const key = JSON.stringify(rows);
  const [data, setData] = useState<StaffingMoneyPreview | null>(null);
  useEffect(() => {
    if (!enabled || !rows.length) { setData(null); return; }
    let live = true;
    const t = window.setTimeout(() => {
      Staffing.moneyPreview(rows).then((d) => { if (live) setData(d); }).catch(() => { if (live) setData(null); });
    }, 300);
    return () => { live = false; window.clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, enabled]);
  return data;
};

// ─── The rate fields of one form ─────────────────────────────────────────────

export const RateFields = ({
  type, values, onChange, inputs = MONEY_INPUTS, preview, fieldProps, note,
}: {
  type: string;
  values: MoneyValues;
  onChange: (key: MoneyKey, v: string) => void;
  inputs?: Record<string, MoneyInput[]>;
  preview: StaffingMoneyPreviewRow | null | undefined;
  /** Per-field props (the form's guard.mark) so a refusal highlights the box. */
  fieldProps?: (key: MoneyKey) => Record<string, unknown>;
  note?: string;
}) => {
  const fields = inputs[type] ?? [];
  if (!fields.length) {
    return <p className="text-xs text-muted-foreground">Pick the type first — the rate fields depend on it.</p>;
  }
  return (
    <div data-testid="rate-fields">
      <div className={cn('grid gap-3', fields.length === 3 ? 'grid-cols-4' : 'grid-cols-3')}>
        {fields.map((f) => (
          <div key={f.key}>
            <label className={LABEL_CLS} htmlFor={`money-${f.key}`}>{f.label}{f.required ? ' *' : ''}</label>
            <input id={`money-${f.key}`} type="number" min={0} step="any" inputMode="decimal"
              value={values[f.key] ?? ''} onChange={(e) => onChange(f.key, e.target.value)}
              placeholder={f.placeholder} className={INPUT_CLS} {...(fieldProps?.(f.key) ?? {})} />
          </div>
        ))}
        <div>
          <span className={LABEL_CLS}>{type === 'full_time' ? 'Hiring fee (auto)' : 'Profit (auto)'}</span>
          <div data-testid="profit-preview"
            className="rounded-lg border border-dashed border-border bg-muted/40 px-3 py-2 text-sm font-semibold text-emerald-700 dark:text-emerald-400">
            {previewLabel(type, preview)}
          </div>
        </div>
      </div>
      {note && <p className="mt-1 text-xs text-muted-foreground">{note}</p>}
    </div>
  );
};

// ─── The money cards of an Account or a Contact page ─────────────────────────

/**
 * What a card should say underneath its figure.
 *
 * Three states, and the card must not blur them:
 *   - nothing in scope could be priced -> the figure is `null` (a dash), and
 *     this explains the dash;
 *   - some of it could -> the figure is a real, PARTIAL total, and this says
 *     how much is missing from it rather than letting it read as complete;
 *   - everything is priced -> the ordinary description.
 *
 * Counts ROLES: a role is what carries rates (0104).
 *
 * Before this, three of the four cards printed `$0` for "no rates entered"
 * with no caveat at all, and the error only ran one way: understatement.
 */
export const moneyNote = (
  n: number | null | undefined,
  missing: number | undefined,
  whenComplete: string,
): string => {
  const k = missing ?? 0;
  if (!k) return whenComplete;
  const subject = `${k} req${k === 1 ? '' : 's'}`;
  return n === null || n === undefined
    ? `${subject} — no rates entered yet`
    : `${whenComplete} · ${subject} not priced yet`;
};

/**
 * Four cards — Monthly revenue run rate, Monthly profit run rate, One-time
 * hiring fees, Pipeline monthly profit (MONEY_LABELS) — each a link to the list whose rows add up to it. `scope` is
 * the drill's query string (`account=<id>` or `hm=<id>`).
 */
export const MoneyCards = ({ money, scope }: { money: StaffingMoneyWithLeads | undefined; scope: string }) => {
  const nav = useNavigate();
  if (!money) return null;
  const link = (to: string, title: string, node: ReactNode) => (
    <button type="button" onClick={() => nav(to)} title={title}
      className="rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-primary">{node}</button>
  );
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="money-cards">
      {link(`/requirements?outcome=won&${scope}`, 'Show the opportunities with placed positions',
        <MetricCard icon={DollarSign} tone="success" label={MONEY_LABELS.revenueRunRate} value={fmtMoney(money.monthly_billing)}
          sublabel={moneyNote(money.monthly_billing, money.unpriced?.monthly_billing_won,
            'what clients pay each month for the people placed')} />)}
      {link(`/requirements?outcome=won&${scope}`, 'Show the opportunities with placed positions',
        <MetricCard icon={TrendingUp} tone="success" label={MONEY_LABELS.profitRunRate}
          value={<>{fmtMoney(money.monthly_profit)} <span className="text-sm font-normal text-muted-foreground">· {fmtPct(money.margin)} margin</span></>}
          sublabel={moneyNote(money.monthly_profit, money.unpriced?.monthly_profit_won,
            'revenue − consultant pay')} />)}
      {link(`/requirements?outcome=won&type=full_time&${scope}`, 'Show the full-time hires',
        <MetricCard icon={Percent} tone="primary" label="One-time hiring fees" value={fmtMoney(money.hiring_fees)}
          sublabel={moneyNote(money.hiring_fees, money.unpriced?.hiring_fees_won,
            'full-time hires · paid once')} />)}
      <MetricCard icon={PieIcon} tone="info" label={MONEY_LABELS.pipelineProfit} value={fmtMoney(money.possible_total)}
        sublabel={
          <span className="flex flex-wrap gap-x-3">
            <button type="button" onClick={() => nav(`/requirements?outcome=open&${scope}`)} className="text-primary hover:underline"
              title="Show the opportunities with open positions">Open positions {fmtMoney(money.possible_monthly_profit)}</button>
            <button type="button" onClick={() => nav(`/leads?status=open&estimate=1&${scope}`)} className="text-primary hover:underline"
              title="Show the open leads with an estimate">Open leads {fmtMoney(money.leads.est_monthly_profit)}</button>
            <LeadOneTimeLines leads={money.leads} />
          </span>
        } />
    </div>
  );
};

/**
 * The open leads' ONE-TIME estimates — Full-Time hiring fees and SOW profit —
 * each a total over all open leads of that type. They are shown beside a
 * monthly figure, never added into it (a fee or a project total is not per
 * month). Nothing renders when both are zero.
 */
export const LeadOneTimeLines = ({ leads }: { leads: Pick<StaffingLeadEstimate, 'est_hiring_fees' | 'est_project_profit'> }) => {
  if (!leads.est_hiring_fees && !leads.est_project_profit) return null;
  return (
    <span className="flex basis-full flex-col" data-testid="lead-one-time">
      {leads.est_hiring_fees ? <span>+ {fmtMoney(leads.est_hiring_fees)} est. hiring fees (leads)</span> : null}
      {leads.est_project_profit ? <span>+ {fmtMoney(leads.est_project_profit)} est. SOW profit (leads, total)</span> : null}
    </span>
  );
};

/** Form values from a saved row (numbers → strings). */
export const moneyValuesFrom = (row: Partial<Record<MoneyKey, number | null>> | null | undefined): MoneyValues =>
  Object.fromEntries(ALL_MONEY_KEYS.map((k) => [k, row?.[k] != null ? String(row[k]) : ''])) as MoneyValues;

/** Form values from a lead's estimates (est_bill_rate → bill_rate). */
export const moneyValuesFromLead = (lead: Partial<StaffingLead> | null | undefined): MoneyValues =>
  Object.fromEntries(ALL_MONEY_KEYS.map((k) => {
    const v = (lead as Record<string, unknown> | null | undefined)?.[`est_${k}`];
    return [k, v != null ? String(v) : ''];
  })) as MoneyValues;

/**
 * The body of a money card's (i) popup — the step-by-step working the server
 * sends (`money_working`). Printed as is: every line, including each result,
 * is the server's own text, so the popup can never disagree with the card.
 */
export const MoneyWorking = ({ working }: { working: StaffingMoneyWorking }) => (
  <div data-testid="money-working">
    <p className="mb-2 text-sm font-semibold text-foreground">{working.title}</p>
    <ol className="divide-y divide-border/60">
      {working.steps.map((s) => (
        <li key={s.label} className="py-1.5 first:pt-0">
          <div className="flex items-baseline justify-between gap-3">
            <span className="font-medium text-foreground">{s.label}</span>
            <span className="shrink-0 font-semibold tabular-nums text-foreground">{s.result}</span>
          </div>
          <div className="text-muted-foreground tabular-nums">{s.how}</div>
        </li>
      ))}
    </ol>
    {working.note && <p className="mt-2 border-t border-border/60 pt-2 text-muted-foreground">{working.note}</p>}
  </div>
);
