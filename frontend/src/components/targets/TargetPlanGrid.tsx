/**
 * TargetPlanGrid — bulk "Plan Grid" matrix editor for /book-of-business.
 *
 * A spreadsheet-style matrix where a sales leader fills target amounts for many
 * rows at once and saves them all in a single transactional POST /targets/bulk
 * (Targets.bulkUpsert). Rows are either salespeople or regions; columns are
 * either a single Annual amount (quarter=null) or four quarterly amounts
 * (Q1..Q4). Cells pre-fill from the existing GtmTarget rows for the offering.
 *
 * Styling matches the standardized deck vocabulary used by ManageTargetsGrid:
 * cards use `rounded-xl border-2 border-foreground/15 dark:border-border
 * bg-card shadow-md`; the section header is a colored lucide icon + a tiny
 * uppercase label with a bottom divider; segmented toggles + selects reuse the
 * same classes. Tinted backgrounds are dark-mode-only.
 */
import { useEffect, useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import { Grid3x3, Save, Users2, Globe2, CalendarRange } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { formatCurrency, formatCurrencyShort, type Currency } from '@/lib/format';
import { useRemoteData } from '@/lib/api/useRemoteData';
import {
  Targets as TargetsApi,
  ServiceOfferings,
  Regions,
  Users as UsersApi,
  type TargetUpsertBody,
  type UserDirectoryItem,
  type RegionRow,
  type ServiceOfferingRow,
} from '@/lib/api/endpoints';
import { Button } from '@/components/ui/button';
import { toast as sonnerToast } from 'sonner';

// ─── Raw /targets row shape (pre-fill source) ────────────────────────────────

type TargetRow = {
  id: string;
  fiscal_year: number;
  quarter: number | null;
  service_offering_id: string;
  salesperson_user_id: string | null;
  region_id: string | null;
  target_amount: string;
  currency: string;
  version: number;
  version_label: string | null;
};

const SUPPORTED_CURRENCIES: Currency[] = ['USD', 'EUR', 'GBP', 'INR', 'AUD'];
const isSupportedCurrency = (c: string): c is Currency =>
  (SUPPORTED_CURRENCIES as string[]).includes(c);

const num = (v: string | number | null | undefined): number => {
  if (v == null) return 0;
  const n = typeof v === 'number' ? v : parseFloat(v);
  return Number.isFinite(n) ? n : 0;
};

const errMessage = (err: unknown, fallback: string): string =>
  err && typeof err === 'object' && 'message' in err
    ? String((err as { message?: string }).message)
    : fallback;

type Dimension = 'salesperson' | 'region';
type Cadence = 'annual' | 'quarterly';

// The four quarterly slots + the annual slot. `null` = annual (quarter=null).
const QUARTERS = [1, 2, 3, 4] as const;

// Company-wide pseudo row (salesperson_user_id=null, region_id=null).
const COMPANY_ROW_ID = '__company__';

// A grid row: an id (salesperson/region id, or COMPANY_ROW_ID) + a label.
type GridRow = { id: string; label: string };

// Edited-cell state is keyed `${rowId}::${quarter}` where quarter is 'A' for
// annual or '1'..'4' for quarterly.
const cellKey = (rowId: string, q: number | null): string =>
  `${rowId}::${q == null ? 'A' : q}`;

// ─── Component ────────────────────────────────────────────────────────────────

export const TargetPlanGrid = ({ fiscalYear }: { fiscalYear: number }) => {
  const qc = useQueryClient();

  // Reference lookups.
  const offerings = useRemoteData<ServiceOfferingRow[]>(
    ['service-offerings'],
    async () => (await ServiceOfferings.list()) as ServiceOfferingRow[],
    { isEmpty: (d) => !d || d.length === 0 },
  );
  const regions = useRemoteData<RegionRow[]>(
    ['regions'],
    async () => (await Regions.list()) as RegionRow[],
    { isEmpty: (d) => !d || d.length === 0 },
  );
  const directory = useRemoteData<UserDirectoryItem[]>(
    ['users-directory', 'all'],
    async () => (await UsersApi.directory()) as UserDirectoryItem[],
    { isEmpty: (d) => !d || d.length === 0 },
  );

  const offeringRows =
    offerings.status === 'ok' || offerings.status === 'partial' ? offerings.data : [];
  const regionRows =
    regions.status === 'ok' || regions.status === 'partial' ? regions.data : [];
  const directoryRows =
    directory.status === 'ok' || directory.status === 'partial' ? directory.data : [];

  // ─── Toolbar state ─────────────────────────────────────────────────────────
  const [offeringId, setOfferingId] = useState('');
  const [currency, setCurrency] = useState<Currency>('USD');
  const [dimension, setDimension] = useState<Dimension>('salesperson');
  const [cadence, setCadence] = useState<Cadence>('annual');

  // Default to the first offering once loaded.
  useEffect(() => {
    if (!offeringId && offeringRows.length > 0) setOfferingId(offeringRows[0].id);
  }, [offeringId, offeringRows]);

  // Pre-fill query — existing targets for the chosen offering + FY. Own key so
  // Save-All can invalidate exactly this query.
  const prefillKey = useMemo(
    () => ['targets', 'plan-grid', fiscalYear, offeringId] as const,
    [fiscalYear, offeringId],
  );
  const prefill = useRemoteData<TargetRow[]>(
    prefillKey,
    async () =>
      (await TargetsApi.list({
        fiscal_year: fiscalYear,
        service_offering_id: offeringId,
      })) as unknown as TargetRow[],
    { enabled: offeringId.length > 0, isEmpty: () => false },
  );
  const prefillRows =
    prefill.status === 'ok' || prefill.status === 'partial' ? prefill.data : [];

  // ─── Salesperson label map (email-disambiguated) ─────────────────────────────
  const salespeople = useMemo(() => {
    const eligible = directoryRows.filter(
      (u) => u.is_active && (u.role === 'sales_rep' || u.role === 'sales_manager'),
    );
    const nameOf = (u: UserDirectoryItem) =>
      u.full_name || `${u.first_name} ${u.last_name}`.trim();
    const counts = eligible.reduce<Record<string, number>>((acc, u) => {
      const n = nameOf(u);
      acc[n] = (acc[n] ?? 0) + 1;
      return acc;
    }, {});
    return eligible
      .map((u) => {
        const n = nameOf(u);
        return { id: u.id, label: counts[n] > 1 ? `${n} · ${u.email}` : n };
      })
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [directoryRows]);

  // ─── Grid rows for the current dimension ─────────────────────────────────────
  const gridRows: GridRow[] = useMemo(() => {
    if (dimension === 'salesperson') {
      return [{ id: COMPANY_ROW_ID, label: 'Company-wide' }, ...salespeople];
    }
    return regionRows.map((r) => ({ id: r.id, label: r.name }));
  }, [dimension, salespeople, regionRows]);

  // ─── Pre-fill lookup: (rowId, quarter) → existing amount string ──────────────
  // Match on service_offering_id (query already scoped) + the row's identity +
  // quarter. Annual cell ← quarter=null row; quarterly cells ← matching quarter.
  const prefillMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of prefillRows) {
      const isCompany = r.salesperson_user_id == null && r.region_id == null;
      const rowId =
        dimension === 'salesperson'
          ? isCompany
            ? COMPANY_ROW_ID
            : r.salesperson_user_id ?? ''
          : r.region_id ?? '';
      if (dimension === 'salesperson' && r.region_id != null) continue; // region-only rows aren't salesperson rows
      if (dimension === 'region' && r.region_id == null) continue;
      if (!rowId) continue;
      m.set(cellKey(rowId, r.quarter), String(num(r.target_amount)));
    }
    return m;
  }, [prefillRows, dimension]);

  // ─── Edited cells (uncontrolled deltas over the pre-fill baseline) ───────────
  // Cleared whenever the effective baseline changes (offering / dimension /
  // cadence / currency / FY), so switching context starts from the server data.
  const [edits, setEdits] = useState<Record<string, string>>({});
  useEffect(() => {
    setEdits({});
  }, [offeringId, dimension, cadence, currency, fiscalYear]);

  const activeQuarters: (number | null)[] = cadence === 'annual' ? [null] : [...QUARTERS];

  // The displayed value for a cell = edit if present, else pre-fill baseline.
  const cellValue = (rowId: string, q: number | null): string => {
    const k = cellKey(rowId, q);
    if (k in edits) return edits[k];
    return prefillMap.get(k) ?? '';
  };
  const isChanged = (rowId: string, q: number | null): boolean => {
    const k = cellKey(rowId, q);
    if (!(k in edits)) return false;
    return (edits[k] ?? '') !== (prefillMap.get(k) ?? '');
  };
  const setCell = (rowId: string, q: number | null, raw: string) =>
    setEdits((prev) => ({ ...prev, [cellKey(rowId, q)]: raw }));

  // Row total (quarterly only) — sum of the four displayed values.
  const rowTotal = (rowId: string): number =>
    QUARTERS.reduce((sum, q) => sum + num(cellValue(rowId, q)), 0);

  // ─── Build the bulk payload (every non-empty cell) ───────────────────────────
  const buildBodies = (): TargetUpsertBody[] => {
    const bodies: TargetUpsertBody[] = [];
    for (const row of gridRows) {
      for (const q of activeQuarters) {
        const raw = cellValue(row.id, q).trim();
        if (raw === '') continue; // empty = no target for that slot
        const amount = num(raw);
        if (!Number.isFinite(amount) || amount < 0) continue;
        const isCompany = dimension === 'salesperson' && row.id === COMPANY_ROW_ID;
        bodies.push({
          fiscal_year: fiscalYear,
          quarter: q,
          service_offering_id: offeringId,
          salesperson_user_id:
            dimension === 'salesperson' ? (isCompany ? null : row.id) : null,
          region_id: dimension === 'region' ? row.id : null,
          target_amount: amount,
          currency,
          version: 1,
          version_label: 'plan-grid',
        });
      }
    }
    return bodies;
  };

  // How many cells the user actually changed (drives the Save-All button label
  // + disabled state — no changed cells means nothing to save).
  const changedCount = useMemo(() => {
    let n = 0;
    for (const row of gridRows) {
      for (const q of activeQuarters) {
        if (isChanged(row.id, q)) n += 1;
      }
    }
    return n;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [edits, prefillMap, gridRows, cadence]);

  const saveMutation = useMutation({
    mutationFn: async () => TargetsApi.bulkUpsert(buildBodies()),
    onSuccess: (res) => {
      const n = (res as { upserted?: number })?.upserted ?? 0;
      sonnerToast.success('Targets saved', { description: `${n} target${n === 1 ? '' : 's'} saved for FY ${fiscalYear}.` });
      setEdits({});
      qc.invalidateQueries({ queryKey: ['targets'] });
      qc.invalidateQueries({ queryKey: prefillKey });
      qc.invalidateQueries({ queryKey: ['reports', 'bob-cockpit'] });
    },
    onError: (err: unknown) =>
      sonnerToast.error('Save failed', { description: errMessage(err, 'Could not save the target plan.') }),
  });

  const refLoading =
    offerings.status === 'loading' ||
    directory.status === 'loading' ||
    (dimension === 'region' && regions.status === 'loading');

  const canSave = changedCount > 0 && !saveMutation.isPending && offeringId.length > 0;

  // ─── Shared control classes (match ManageTargetsGrid) ────────────────────────
  const selectCls =
    'h-8 rounded-md border border-input bg-background px-2 text-xs outline-none focus:ring-2 focus:ring-ring';
  const inputCls = 'rounded-md border border-border bg-background px-2 py-1.5 text-sm';

  const dimOptions: { key: Dimension; label: string; icon: typeof Users2 }[] = [
    { key: 'salesperson', label: 'By Salesperson', icon: Users2 },
    { key: 'region', label: 'By Region', icon: Globe2 },
  ];
  const cadenceOptions: { key: Cadence; label: string }[] = [
    { key: 'annual', label: 'Annual' },
    { key: 'quarterly', label: 'Quarterly' },
  ];

  return (
    <div className="rounded-xl border-2 border-foreground/15 dark:border-border bg-card shadow-md p-5">
      {/* ─── Section header ──────────────────────────────────────────────── */}
      <div className="mb-4 border-b border-border pb-3">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
          <Grid3x3 className="h-3.5 w-3.5 text-primary" />
          Plan Grid · FY {fiscalYear}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Fill target amounts across many {dimension === 'salesperson' ? 'salespeople' : 'regions'} at
          once, then save the whole plan in a single click.
        </p>
      </div>

      {/* ─── Toolbar ─────────────────────────────────────────────────────── */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <select
          aria-label="Service offering"
          value={offeringId}
          onChange={(e) => setOfferingId(e.target.value)}
          className={selectCls}
        >
          {offeringRows.length === 0 && <option value="">No offerings</option>}
          {offeringRows.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name} ({o.code})
            </option>
          ))}
        </select>

        <select
          aria-label="Currency"
          value={currency}
          onChange={(e) => setCurrency(e.target.value as Currency)}
          className={selectCls}
        >
          {SUPPORTED_CURRENCIES.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>

        {/* Dimension segmented control */}
        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          {dimOptions.map((o) => {
            const active = dimension === o.key;
            const Icon = o.icon;
            return (
              <button
                key={o.key}
                type="button"
                onClick={() => setDimension(o.key)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-primary text-primary-foreground'
                    : 'text-muted-foreground hover:bg-accent'
                }`}
              >
                <Icon className="h-3 w-3" />
                {o.label}
              </button>
            );
          })}
        </div>

        {/* Cadence segmented control */}
        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          {cadenceOptions.map((o) => {
            const active = cadence === o.key;
            return (
              <button
                key={o.key}
                type="button"
                onClick={() => setCadence(o.key)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-primary text-primary-foreground'
                    : 'text-muted-foreground hover:bg-accent'
                }`}
              >
                {o.key === 'quarterly' && <CalendarRange className="h-3 w-3" />}
                {o.label}
              </button>
            );
          })}
        </div>

        <div className="ml-auto flex items-center gap-2">
          <span className="text-xs text-muted-foreground">
            {changedCount > 0 ? (
              <>
                <span className="font-semibold text-foreground">{changedCount}</span> cell
                {changedCount === 1 ? '' : 's'} changed
              </>
            ) : (
              'No changes'
            )}
          </span>
          <Button
            type="button"
            size="sm"
            disabled={!canSave}
            onClick={() => saveMutation.mutate()}
          >
            <Save className="mr-1.5 h-3.5 w-3.5" />
            {saveMutation.isPending ? 'Saving…' : 'Save All'}
          </Button>
        </div>
      </div>

      {/* ─── Body ────────────────────────────────────────────────────────── */}
      {refLoading ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Loading…</p>
      ) : offeringRows.length === 0 ? (
        <p className="py-6 text-center text-sm text-muted-foreground">
          No service offerings are configured yet.
        </p>
      ) : dimension === 'region' && regionRows.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
          No regions are configured yet. Add regions in Settings to plan targets by region.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border bg-accent/30 text-left text-xs font-medium text-muted-foreground">
                <th className="px-3 py-2.5">
                  {dimension === 'salesperson' ? 'Salesperson' : 'Region'}
                </th>
                {cadence === 'annual' ? (
                  <th className="px-3 py-2.5 text-right">Annual ({currency})</th>
                ) : (
                  <>
                    {QUARTERS.map((q) => (
                      <th key={q} className="px-3 py-2.5 text-right">
                        Q{q}
                      </th>
                    ))}
                    <th className="px-3 py-2.5 text-right">Total</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {gridRows.map((row, i) => {
                const isCompany =
                  dimension === 'salesperson' && row.id === COMPANY_ROW_ID;
                return (
                  <motion.tr
                    key={row.id}
                    initial={{ opacity: 0, y: 4 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: Math.min(i * 0.02, 0.3) }}
                    className="border-b border-border/50 last:border-0 hover:bg-accent/20"
                  >
                    <td
                      className={`px-3 py-2 font-medium ${
                        isCompany ? 'text-primary' : ''
                      }`}
                    >
                      {row.label}
                    </td>
                    {activeQuarters.map((q) => {
                      const changed = isChanged(row.id, q);
                      return (
                        <td key={q ?? 'A'} className="px-3 py-2 text-right">
                          <input
                            type="number"
                            min={0}
                            step={1000}
                            inputMode="numeric"
                            aria-label={`${row.label} ${q == null ? 'annual' : `Q${q}`} target`}
                            placeholder="0"
                            value={cellValue(row.id, q)}
                            onChange={(e) => setCell(row.id, q, e.target.value)}
                            className={`w-28 text-right tabular-nums ${inputCls} ${
                              changed
                                ? 'bg-card dark:bg-primary/15 ring-2 ring-primary/40'
                                : ''
                            }`}
                          />
                        </td>
                      );
                    })}
                    {cadence === 'quarterly' && (
                      <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                        {formatCurrency(rowTotal(row.id), currency)}
                      </td>
                    )}
                  </motion.tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Footer hint — quarterly grand total across all rows. */}
      {cadence === 'quarterly' &&
        gridRows.length > 0 &&
        !refLoading &&
        !(dimension === 'region' && regionRows.length === 0) && (
          <p className="mt-2 text-right text-xs text-muted-foreground">
            Plan total:{' '}
            <span className="font-semibold text-foreground">
              {formatCurrencyShort(
                gridRows.reduce((sum, r) => sum + rowTotal(r.id), 0),
                currency,
              )}
            </span>
          </p>
        )}
    </div>
  );
};
