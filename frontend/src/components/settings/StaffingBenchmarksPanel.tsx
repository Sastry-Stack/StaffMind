/**
 * Settings → Staffing benchmarks — the organisation's AE ramp policy
 * (Talent Solutions).
 *
 * Three things the Today scorecard reads and nothing else defines: per-cohort
 * targets + red flags, the win % applied to each pipeline stage for every
 * weighted figure, and the alert limits. The SERVER owns the numbers
 * (`GET/PUT /staffing/benchmarks`): it validates, audits and returns the
 * saved config, and says whether this viewer may change it (`can_edit`).
 *
 * The form keeps every value as the TEXT the user typed, so "1.5" or "abc" can
 * be refused on the box that holds it instead of being coerced into something
 * the user did not write. Save sends the WHOLE config (the endpoint is a PUT).
 * Refusals — the client's checks and the server's 422 `details.field` — go
 * through useFieldGuard (CLAUDE.md rule 12), and Save never disables itself
 * because of a value; only while a save is in flight, or for a viewer who may
 * not save at all.
 */
import { useCallback, useEffect, useState } from 'react';
import { Loader2, RotateCcw, Save } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { formatApiError } from '@/lib/api/formatError';
import { cn } from '@/lib/utils';
import {
  Staffing,
  type StaffingBenchmarkConfig,
  type StaffingBenchmarksResponse,
  type StaffingCohort,
  type StaffingCohortBenchmark,
} from '@/lib/api/endpoints';

type RangeKey = 'net_new_meetings_per_week' | 'interviews_per_month' | 'deals_per_month';
type DayKey =
  | 'interviews_from_day'
  | 'flag_days_no_net_new'
  | 'flag_days_no_interview'
  | 'flag_interview_after_day'
  | 'flag_days_no_deal';
type WinKey = keyof StaffingBenchmarkConfig['win_pct'];
type AlertKey = keyof StaffingBenchmarkConfig['alerts'];
type TargetKey = keyof StaffingBenchmarkConfig['targets'];

const COHORT_KEYS: StaffingCohort[] = ['days_1_90', 'days_91_180', 'days_181_plus'];

const RANGE_COLUMNS: { key: RangeKey; label: string }[] = [
  { key: 'net_new_meetings_per_week', label: 'Net-new meetings / week' },
  { key: 'interviews_per_month', label: 'Client interviews / month' },
  { key: 'deals_per_month', label: 'Deals / month' },
];
const DAY_COLUMNS: { key: DayKey; label: string }[] = [
  { key: 'interviews_from_day', label: 'Interviews expected from day' },
  { key: 'flag_days_no_net_new', label: 'Flag: days with no net-new meeting' },
  { key: 'flag_days_no_interview', label: 'Flag: days with no client interview' },
  { key: 'flag_interview_after_day', label: 'Flag: no interview yet after day' },
  { key: 'flag_days_no_deal', label: 'Flag: days with no deal' },
];
const WIN_ROWS: { key: WinKey; label: string }[] = [
  { key: 'leads', label: 'Open leads (estimates)' },
  { key: 'released', label: 'Opportunity released' },
  { key: 'interviews', label: 'Client interviews' },
  { key: 'offer', label: 'Offer / start pending' },
];
/** Money targets: one per KIND of money, never added together. */
const TARGET_ROWS: { key: TargetKey; label: string; per: string }[] = [
  { key: 'weekly_gp_per_week', label: 'Weekly GP (T&M + Enterprise)', per: 'per week' },
  { key: 'hiring_fees_per_quarter', label: 'Hiring fees (Full-Time)', per: 'per quarter' },
  { key: 'sow_profit_per_quarter', label: 'SOW profit', per: 'per quarter' },
];
const TARGET_MAX = 100_000_000;
const ALERT_ROWS: { key: AlertKey; label: string }[] = [
  { key: 'role_aging_days', label: 'Req aging: days with no submittals' },
  { key: 'feedback_stall_days', label: 'Interview feedback: days after an interview' },
  { key: 'rolloff_days', label: 'Upcoming ends: days before an end date (not Full-Time)' },
];

const COHORT_FALLBACK_LABEL: Record<StaffingCohort, string> = {
  days_1_90: 'Days 1–90',
  days_91_180: 'Days 91–180',
  days_181_plus: 'Days 181+',
};

/** Form field ids. They match the server's `details.field` paths, plus a
 *  `.min` / `.max` suffix for the two halves of a range. */
type FieldKey = string;
type FormValues = Record<FieldKey, string>;

const str = (v: number | null | undefined): string => (v === null || v === undefined ? '' : String(v));

const toForm = (c: StaffingBenchmarkConfig): FormValues => {
  const out: FormValues = {};
  for (const ck of COHORT_KEYS) {
    const row = c.cohorts[ck];
    for (const { key } of RANGE_COLUMNS) {
      out[`${ck}.${key}.min`] = str(row?.[key]?.[0]);
      out[`${ck}.${key}.max`] = str(row?.[key]?.[1]);
    }
    for (const { key } of DAY_COLUMNS) out[`${ck}.${key}`] = str(row?.[key]);
  }
  for (const { key } of WIN_ROWS) out[`win_pct.${key}`] = str(c.win_pct[key]);
  for (const { key } of ALERT_ROWS) out[`alerts.${key}`] = str(c.alerts[key]);
  for (const { key } of TARGET_ROWS) out[`targets.${key}`] = str(c.targets?.[key]);
  return out;
};

type Refusal = { field: FieldKey; message: string };

const parseWhole = (
  raw: string,
  field: FieldKey,
  { lo, hi, optional }: { lo: number; hi: number; optional: boolean },
): number | null | Refusal => {
  const t = raw.trim();
  if (t === '') return optional ? null : { field, message: 'A number is needed here.' };
  if (!/^\d+$/.test(t)) return { field, message: 'A whole number is needed here.' };
  const n = Number(t);
  if (n < lo || n > hi) return { field, message: `Must be between ${lo} and ${hi}.` };
  return n;
};

const isRefusal = (v: unknown): v is Refusal =>
  typeof v === 'object' && v !== null && 'field' in v;

/** Form text → config, or the FIRST refusal in screen order. */
const fromForm = (f: FormValues): StaffingBenchmarkConfig | Refusal => {
  const cohorts = {} as Record<StaffingCohort, StaffingCohortBenchmark>;
  for (const ck of COHORT_KEYS) {
    const row: Partial<StaffingCohortBenchmark> = {};
    for (const { key } of RANGE_COLUMNS) {
      const lo = parseWhole(f[`${ck}.${key}.min`] ?? '', `${ck}.${key}.min`, { lo: 0, hi: 999, optional: false });
      if (isRefusal(lo)) return lo;
      const hi = parseWhole(f[`${ck}.${key}.max`] ?? '', `${ck}.${key}.max`, { lo: 0, hi: 999, optional: true });
      if (isRefusal(hi)) return hi;
      if (hi !== null && lo !== null && hi < lo) {
        return { field: `${ck}.${key}.max`, message: "The upper number can't be below the lower one." };
      }
      row[key] = [lo as number, hi];
    }
    for (const { key } of DAY_COLUMNS) {
      const v = parseWhole(f[`${ck}.${key}`] ?? '', `${ck}.${key}`, { lo: 0, hi: 999, optional: true });
      if (isRefusal(v)) return v;
      row[key] = v;
    }
    cohorts[ck] = row as StaffingCohortBenchmark;
  }
  const win_pct = {} as StaffingBenchmarkConfig['win_pct'];
  for (const { key } of WIN_ROWS) {
    const v = parseWhole(f[`win_pct.${key}`] ?? '', `win_pct.${key}`, { lo: 0, hi: 100, optional: false });
    if (isRefusal(v)) return v;
    win_pct[key] = v as number;
  }
  const alerts = {} as StaffingBenchmarkConfig['alerts'];
  for (const { key } of ALERT_ROWS) {
    const v = parseWhole(f[`alerts.${key}`] ?? '', `alerts.${key}`, { lo: 1, hi: 365, optional: false });
    if (isRefusal(v)) return v;
    alerts[key] = v as number;
  }
  const targets = {} as StaffingBenchmarkConfig['targets'];
  for (const { key } of TARGET_ROWS) {
    // Dollars may be typed with separators ("50,000"); an empty box = no target.
    const raw = (f[`targets.${key}`] ?? '').replace(/[,s$]/g, '');
    const v = parseWhole(raw, `targets.${key}`, { lo: 0, hi: TARGET_MAX, optional: true });
    if (isRefusal(v)) return v;
    targets[key] = v;
  }
  return { cohorts, win_pct, targets, alerts };
};

/** A server `details.field` names a range without saying which half; the
 *  "upper below lower" refusal belongs on the max box, anything else on min. */
const fieldForServer = (field: string, message: string, known: FormValues): FieldKey | null => {
  if (field in known) return field;
  if (`${field}.min` in known) return /upper/i.test(message) ? `${field}.max` : `${field}.min`;
  return null;
};

const formatWhen = (iso: string): string => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
};

const INPUT =
  'h-9 w-16 rounded-md border border-input bg-background px-2 text-sm tabular-nums outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:bg-muted/40';

export function StaffingBenchmarksPanel() {
  const [data, setData] = useState<StaffingBenchmarksResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [form, setForm] = useState<FormValues>({});
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<FieldKey>();

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const r = await Staffing.benchmarks();
      setData(r);
      setForm(toForm(r.config));
    } catch (e: unknown) {
      setLoadError(formatApiError(e, 'Could not load the staffing benchmarks.'));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (loadError) {
    return (
      <Card>
        <CardContent className="space-y-3 p-6">
          <p className="text-sm text-destructive" data-testid="benchmarks-load-error">{loadError}</p>
          <Button variant="outline" size="sm" onClick={() => void load()}>Try again</Button>
        </CardContent>
      </Card>
    );
  }
  if (!data) {
    return (
      <div className="flex items-center gap-2 p-6 text-sm text-muted-foreground" data-testid="benchmarks-loading">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading staffing benchmarks…
      </div>
    );
  }

  const readOnly = !data.can_edit;
  const cohortLabel = (ck: StaffingCohort) =>
    data.cohorts.find((c) => c.key === ck)?.label ?? COHORT_FALLBACK_LABEL[ck];
  const set = (field: FieldKey, value: string) => setForm((f) => ({ ...f, [field]: value }));

  const numberInput = (field: FieldKey, label: string, placeholder?: string, wide = false) => (
    <>
      <input
        type="text"
        inputMode="numeric"
        aria-label={label}
        value={form[field] ?? ''}
        placeholder={placeholder}
        onChange={(e) => set(field, e.target.value)}
        disabled={readOnly}
        data-testid={`bench-${field}`}
        {...guard.mark(field)}
        className={cn(INPUT, wide && 'w-32', guard.bad(field))}
      />
      <FieldError guard={guard} field={field} />
    </>
  );

  const handleSave = async () => {
    const parsed = fromForm(form);
    if (isRefusal(parsed)) return guard.block(parsed.field, parsed.message);
    guard.clear();
    setSaving(true);
    try {
      const r = await Staffing.saveBenchmarks(parsed);
      setData(r);
      setForm(toForm(r.config));
      toast.success('Staffing benchmarks saved.');
    } catch (e: unknown) {
      const env = (e as {
        response?: { data?: { error?: { message?: string; details?: { field?: string } } } };
      })?.response?.data?.error;
      const msg = env?.message ?? formatApiError(e, 'Save failed.');
      const target = env?.details?.field ? fieldForServer(env.details.field, msg, form) : null;
      if (target) guard.block(target, msg);
      else toast.error(formatApiError(e, 'Save failed.'));
    } finally {
      setSaving(false);
    }
  };

  const resetToDefaults = () => {
    guard.clear();
    setForm(toForm(data.defaults));
    toast.message('Default values filled in. Save to apply them.');
  };

  return (
    <div className="space-y-5" data-testid="staffing-benchmarks-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 className="text-xl font-semibold tracking-tight">Staffing benchmarks</h2>
          <p className="text-sm text-muted-foreground" data-testid="benchmarks-provenance">
            {data.is_default || !data.updated_at
              ? 'Using the default values.'
              : `Last changed by ${data.updated_by_name ?? 'an administrator'} on ${formatWhen(data.updated_at)}.`}
          </p>
          {readOnly && (
            <p className="text-sm text-muted-foreground" data-testid="benchmarks-read-only">
              Only the Head of Operations or an administrator can change these.
            </p>
          )}
        </div>
        {!readOnly && (
          <div className="flex gap-2">
            <Button variant="outline" onClick={resetToDefaults} disabled={saving} data-testid="btn-benchmarks-reset">
              <RotateCcw className="mr-1.5 h-4 w-4" /> Reset to defaults
            </Button>
            <Button onClick={() => void handleSave()} disabled={saving} data-testid="btn-benchmarks-save">
              {saving ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Save className="mr-1.5 h-4 w-4" />}
              Save
            </Button>
          </div>
        )}
      </div>

      <Card>
        <CardContent className="space-y-3 p-5">
          <div>
            <h3 className="text-base font-semibold">Cohort targets and red flags</h3>
            <p className="text-xs text-muted-foreground">
              An AE's cohort comes from their hire date. Targets are a range — leave the upper box empty for
              "or more". Leave a red-flag box empty to turn that flag off.
            </p>
          </div>
          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-sm">
              <thead className="bg-muted/40 text-xs text-muted-foreground">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Cohort</th>
                  {RANGE_COLUMNS.map((c) => (
                    <th key={c.key} className="px-3 py-2 text-left font-medium">{c.label}</th>
                  ))}
                  {DAY_COLUMNS.map((c) => (
                    <th key={c.key} className="px-3 py-2 text-left font-medium">{c.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {COHORT_KEYS.map((ck) => (
                  <tr key={ck} className="border-t border-border" data-testid={`bench-row-${ck}`}>
                    <td className="whitespace-nowrap px-3 py-2 font-medium">{cohortLabel(ck)}</td>
                    {RANGE_COLUMNS.map((c) => (
                      <td key={c.key} className="px-3 py-2">
                        <div className="flex items-center gap-1">
                          {numberInput(`${ck}.${c.key}.min`, `${cohortLabel(ck)} ${c.label} at least`)}
                          <span className="text-muted-foreground">–</span>
                          {numberInput(`${ck}.${c.key}.max`, `${cohortLabel(ck)} ${c.label} at most`, 'or more')}
                        </div>
                      </td>
                    ))}
                    {DAY_COLUMNS.map((c) => (
                      <td key={c.key} className="px-3 py-2">
                        {numberInput(`${ck}.${c.key}`, `${cohortLabel(ck)} ${c.label}`, 'off')}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      <Card data-testid="bench-money-targets">
        <CardContent className="space-y-3 p-5">
          <div>
            <h3 className="text-base font-semibold">Money targets</h3>
            <p className="text-xs text-muted-foreground">
              What Today's Pipeline by stage measures against: a week counts what was won in it; a quarter adds the
              projected pipeline. Each kind of money has its own target and they are never added together. A week is
              1/13 of a quarter. Leave a box empty for no target.
            </p>
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            {TARGET_ROWS.map((r) => (
              <div key={r.key} className="space-y-1">
                <span className="block text-sm">{r.label}</span>
                <span className="flex items-center gap-1.5">
                  <span className="text-sm text-muted-foreground">$</span>
                  {numberInput(`targets.${r.key}`, `Target — ${r.label} ${r.per}`, 'no target', true)}
                  <span className="text-sm text-muted-foreground">{r.per}</span>
                </span>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardContent className="space-y-3 p-5">
            <div>
              <h3 className="text-base font-semibold">Win % by stage</h3>
              <p className="text-xs text-muted-foreground">
                Used for every projected figure on Today (value × win %). These are your organisation's policy, not
                predictions.
              </p>
            </div>
            <div className="space-y-2">
              {WIN_ROWS.map((r) => (
                <div key={r.key} className="flex items-center justify-between gap-3">
                  <span className="text-sm">{r.label}</span>
                  <span className="flex items-center gap-1">
                    {numberInput(`win_pct.${r.key}`, `Win % — ${r.label}`)}
                    <span className="text-sm text-muted-foreground">%</span>
                  </span>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="space-y-3 p-5">
            <div>
              <h3 className="text-base font-semibold">Alert limits</h3>
              <p className="text-xs text-muted-foreground">Days, from 1 to 365.</p>
            </div>
            <div className="space-y-2">
              {ALERT_ROWS.map((r) => (
                <div key={r.key} className="flex items-center justify-between gap-3">
                  <span className="text-sm">{r.label}</span>
                  {numberInput(`alerts.${r.key}`, r.label)}
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
