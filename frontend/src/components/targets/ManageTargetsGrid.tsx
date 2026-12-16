/**
 * ManageTargetsGrid — Phase-1 target management grid for /book-of-business.
 *
 * A real editable grid over the raw GtmTarget rows (GET /targets?fiscal_year).
 * Annual rows have quarter=null; quarterly rows carry quarter 1..4 and an
 * optional region_id (Phase-2 dimensions). Resolves ids→names against the
 * ServiceOfferings / Regions / Users reference lookups.
 *
 * Row actions:
 *   • Edit    → PATCH /targets/{id} (Targets.update). Surfaces the server's
 *               "Executive Sponsor approval required" 403 via toast.
 *   • Delete  → DELETE /targets/{id} (Targets.remove), behind ConfirmDialog.
 *   • Re-plan → POST /targets/{id}/new-version (Targets.createNewVersion).
 *
 * Styling matches the standardized deck vocabulary: cards use
 * `rounded-xl border-2 border-foreground/15 dark:border-border bg-card
 * shadow-md`; section headers use a colored lucide icon + tiny uppercase
 * label with a bottom divider. Tinted backgrounds are dark-mode-only.
 */
import { useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import {
  Table2,
  Filter as FilterIcon,
  Search as SearchIcon,
  Pencil,
  Trash2,
  History,
  RotateCcw,
  ArrowUpNarrowWide,
  X,
  AlertTriangle,
} from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { formatCurrency, type Currency } from '@/lib/format';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Targets as TargetsApi,
  ServiceOfferings,
  Regions,
  Users as UsersApi,
  type UserDirectoryItem,
  type RegionRow,
  type ServiceOfferingRow,
} from '@/lib/api/endpoints';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { toast as sonnerToast } from 'sonner';

// ─── Row shape (raw /targets rows) ───────────────────────────────────────────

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
  pre_sales_user_id?: string | null;
  pre_sales_user_name?: string | null;
};

const SUPPORTED_CURRENCIES: Currency[] = ['USD', 'EUR', 'GBP', 'INR', 'AUD'];
const isSupportedCurrency = (c: string): c is Currency =>
  (SUPPORTED_CURRENCIES as string[]).includes(c);

const num = (v: string | number | null | undefined): number => {
  if (v == null) return 0;
  const n = typeof v === 'number' ? v : parseFloat(v);
  return Number.isFinite(n) ? n : 0;
};

const fmtMoney = (raw: string | number, currency: string): string =>
  formatCurrency(num(raw), isSupportedCurrency(currency) ? currency : 'USD');

const errMessage = (err: unknown, fallback: string): string =>
  err && typeof err === 'object' && 'message' in err
    ? String((err as { message?: string }).message)
    : fallback;

// ─── Filter / sort types ─────────────────────────────────────────────────────

type CadenceFilter = 'all' | 'annual' | 'quarterly';
type SortKey = 'scope' | 'amount';

const CADENCE_OPTIONS: { key: CadenceFilter; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'annual', label: 'Annual' },
  { key: 'quarterly', label: 'Quarterly' },
];

// ─── Grid ────────────────────────────────────────────────────────────────────

export const ManageTargetsGrid = ({ fiscalYear }: { fiscalYear: number }) => {
  // Reference lookups — used to resolve ids→names for the grid + filter
  // dropdowns. Failures degrade gracefully to "Unknown"/"—".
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

  const targets = useRemoteData<TargetRow[]>(
    ['targets', fiscalYear],
    async () => (await TargetsApi.list({ fiscal_year: fiscalYear })) as unknown as TargetRow[],
    { isEmpty: (d) => !d || d.length === 0 },
  );

  const offeringRows =
    offerings.status === 'ok' || offerings.status === 'partial' ? offerings.data : [];
  const regionRows =
    regions.status === 'ok' || regions.status === 'partial' ? regions.data : [];
  const directoryRows =
    directory.status === 'ok' || directory.status === 'partial' ? directory.data : [];

  // id → name maps.
  const soMap = useMemo(
    () => new Map(offeringRows.map((o) => [o.id, `${o.name} (${o.code})`])),
    [offeringRows],
  );
  const regionMap = useMemo(
    () => new Map(regionRows.map((r) => [r.id, r.name])),
    [regionRows],
  );
  const userMap = useMemo(() => {
    // Disambiguate same-named people (two active users can share a display
    // name — dev/test accounts, or one person seeded under two emails). When
    // a name collides, append the email so Scope column + filter are unique.
    const nameOf = (u: UserDirectoryItem) =>
      u.full_name || `${u.first_name} ${u.last_name}`.trim();
    const counts = directoryRows.reduce<Record<string, number>>((acc, u) => {
      const n = nameOf(u);
      acc[n] = (acc[n] ?? 0) + 1;
      return acc;
    }, {});
    return new Map(
      directoryRows.map((u) => {
        const n = nameOf(u);
        return [u.id, counts[n] > 1 ? `${n} · ${u.email}` : n];
      }),
    );
  }, [directoryRows]);

  const soName = (id: string) => soMap.get(id) ?? 'Unknown offering';
  const regionName = (id: string | null) => (id ? regionMap.get(id) ?? 'Unknown region' : '—');
  const scopeName = (id: string | null) =>
    id ? userMap.get(id) ?? 'Unknown' : 'Company-wide';

  // ─── Filter state ──────────────────────────────────────────────────────────
  const [cadence, setCadence] = useState<CadenceFilter>('all');
  const [salespersonId, setSalespersonId] = useState('');
  const [offeringId, setOfferingId] = useState('');
  const [regionId, setRegionId] = useState('');
  const [search, setSearch] = useState('');
  const [sortKey, setSortKey] = useState<SortKey>('amount');
  const [sortDesc, setSortDesc] = useState(true);

  const filterActive =
    cadence !== 'all' ||
    salespersonId !== '' ||
    offeringId !== '' ||
    regionId !== '' ||
    search !== '';
  const resetFilters = () => {
    setCadence('all');
    setSalespersonId('');
    setOfferingId('');
    setRegionId('');
    setSearch('');
  };

  return (
    <div className="rounded-xl border-2 border-foreground/15 dark:border-border bg-card shadow-md">
      <div className="border-b border-border px-4 py-3">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
          <Table2 className="h-3.5 w-3.5 text-primary" />
          Manage targets · FY {fiscalYear}
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Edit, delete, or re-plan every target row for the fiscal year — annual and
          quarterly, per salesperson, service offering, and region.
        </p>
      </div>

      <RemoteBoundary
        state={targets}
        emptyTitle={`No targets set for FY ${fiscalYear} yet`}
        emptyMessage='Use "Set Targets" above to add the first target for this fiscal year.'
      >
        {(rows) => (
          <ManageTargetsBody
            rows={rows}
            fiscalYear={fiscalYear}
            soName={soName}
            regionName={regionName}
            scopeName={scopeName}
            offeringRows={offeringRows}
            regionRows={regionRows}
            directoryRows={directoryRows}
            cadence={cadence}
            setCadence={setCadence}
            salespersonId={salespersonId}
            setSalespersonId={setSalespersonId}
            offeringId={offeringId}
            setOfferingId={setOfferingId}
            regionId={regionId}
            setRegionId={setRegionId}
            search={search}
            setSearch={setSearch}
            sortKey={sortKey}
            sortDesc={sortDesc}
            setSort={(k, d) => {
              setSortKey(k);
              setSortDesc(d);
            }}
            filterActive={filterActive}
            resetFilters={resetFilters}
          />
        )}
      </RemoteBoundary>
    </div>
  );
};

// ─── Body (filter bar + table) ───────────────────────────────────────────────

const ManageTargetsBody = ({
  rows,
  fiscalYear,
  soName,
  regionName,
  scopeName,
  offeringRows,
  regionRows,
  directoryRows,
  cadence,
  setCadence,
  salespersonId,
  setSalespersonId,
  offeringId,
  setOfferingId,
  regionId,
  setRegionId,
  search,
  setSearch,
  sortKey,
  sortDesc,
  setSort,
  filterActive,
  resetFilters,
}: {
  rows: TargetRow[];
  fiscalYear: number;
  soName: (id: string) => string;
  regionName: (id: string | null) => string;
  scopeName: (id: string | null) => string;
  offeringRows: ServiceOfferingRow[];
  regionRows: RegionRow[];
  directoryRows: UserDirectoryItem[];
  cadence: CadenceFilter;
  setCadence: (c: CadenceFilter) => void;
  salespersonId: string;
  setSalespersonId: (s: string) => void;
  offeringId: string;
  setOfferingId: (s: string) => void;
  regionId: string;
  setRegionId: (s: string) => void;
  search: string;
  setSearch: (s: string) => void;
  sortKey: SortKey;
  sortDesc: boolean;
  setSort: (k: SortKey, desc: boolean) => void;
  filterActive: boolean;
  resetFilters: () => void;
}) => {
  // Salespeople actually referenced by targets (plus directory names) for the
  // scope filter dropdown.
  const salespeopleInUse = useMemo(() => {
    const ids = new Set(rows.map((r) => r.salesperson_user_id).filter(Boolean) as string[]);
    return Array.from(ids)
      .map((id) => ({ id, name: scopeName(id) }))
      .sort((a, b) => a.name.localeCompare(b.name));
  }, [rows, scopeName]);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    return rows.filter((r) => {
      if (cadence === 'annual' && r.quarter != null) return false;
      if (cadence === 'quarterly' && r.quarter == null) return false;
      if (salespersonId && r.salesperson_user_id !== salespersonId) return false;
      if (offeringId && r.service_offering_id !== offeringId) return false;
      if (regionId && r.region_id !== regionId) return false;
      if (term) {
        const hay = [
          scopeName(r.salesperson_user_id),
          soName(r.service_offering_id),
          regionName(r.region_id),
          r.version_label ?? '',
        ]
          .join(' ')
          .toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
  }, [rows, cadence, salespersonId, offeringId, regionId, search, scopeName, soName, regionName]);

  const displayed = useMemo(() => {
    const keyOf = (r: TargetRow): number | string =>
      sortKey === 'amount' ? num(r.target_amount) : scopeName(r.salesperson_user_id).toLowerCase();
    return [...filtered].sort((a, b) => {
      const ka = keyOf(a);
      const kb = keyOf(b);
      if (typeof ka === 'string' && typeof kb === 'string') {
        return sortDesc ? kb.localeCompare(ka) : ka.localeCompare(kb);
      }
      return sortDesc ? (kb as number) - (ka as number) : (ka as number) - (kb as number);
    });
  }, [filtered, sortKey, sortDesc, scopeName]);

  const selectCls =
    'h-8 rounded-md border border-input bg-background px-2 text-xs outline-none focus:ring-2 focus:ring-ring';

  return (
    <div className="p-4">
      {/* ─── Filter bar ─────────────────────────────────────────────────── */}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="hidden items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-muted-foreground lg:flex">
          <FilterIcon className="h-3.5 w-3.5" /> Filters
        </span>

        {/* Cadence segmented control */}
        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          {CADENCE_OPTIONS.map((o) => {
            const active = cadence === o.key;
            return (
              <button
                key={o.key}
                type="button"
                onClick={() => setCadence(o.key)}
                className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                }`}
              >
                {o.label}
              </button>
            );
          })}
        </div>

        <select
          aria-label="Filter by salesperson"
          value={salespersonId}
          onChange={(e) => setSalespersonId(e.target.value)}
          className={selectCls}
        >
          <option value="">All scopes</option>
          {salespeopleInUse.map((u) => (
            <option key={u.id} value={u.id}>
              {u.name}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by service offering"
          value={offeringId}
          onChange={(e) => setOfferingId(e.target.value)}
          className={selectCls}
        >
          <option value="">All offerings</option>
          {offeringRows.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter by region"
          value={regionId}
          onChange={(e) => setRegionId(e.target.value)}
          className={selectCls}
        >
          <option value="">All regions</option>
          {regionRows.map((r) => (
            <option key={r.id} value={r.id}>
              {r.name}
            </option>
          ))}
        </select>

        <div className="relative min-w-[150px] flex-1 lg:max-w-[240px]">
          <SearchIcon className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search targets…"
            className="h-8 w-full rounded-md border border-input bg-background pl-7 pr-6 text-xs outline-none focus:ring-2 focus:ring-ring"
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch('')}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-accent"
              aria-label="Clear search"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        <div className="ml-auto flex items-center gap-2">
          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <ArrowUpNarrowWide className="h-3 w-3" />
            <select
              aria-label="Sort by"
              value={sortKey}
              onChange={(e) => setSort(e.target.value as SortKey, sortDesc)}
              className="h-6 rounded border border-input bg-background px-1.5 text-xs outline-none"
            >
              <option value="amount">Amount</option>
              <option value="scope">Scope name</option>
            </select>
            <button
              type="button"
              onClick={() => setSort(sortKey, !sortDesc)}
              title={sortDesc ? 'Descending — click for ascending' : 'Ascending — click for descending'}
              className="rounded border border-input bg-background px-1.5 py-0.5 text-xs hover:bg-accent"
            >
              {sortDesc ? '↓' : '↑'}
            </button>
          </div>
          <span className="text-xs text-muted-foreground">
            {filterActive ? (
              <>
                <span className="font-semibold text-foreground">{displayed.length}</span> of{' '}
                {rows.length}
              </>
            ) : (
              <>
                {rows.length} target{rows.length === 1 ? '' : 's'}
              </>
            )}
          </span>
          {filterActive && (
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-accent"
            >
              <RotateCcw className="h-3 w-3" /> Reset
            </button>
          )}
        </div>
      </div>

      {/* ─── Table ──────────────────────────────────────────────────────── */}
      {displayed.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border p-6 text-center text-sm text-muted-foreground">
          No targets match the current filters.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border bg-accent/30 text-left text-xs font-medium text-muted-foreground">
                <th className="px-3 py-2.5">Scope</th>
                <th className="px-3 py-2.5">Service offering</th>
                <th className="px-3 py-2.5">Region</th>
                <th className="px-3 py-2.5">Cadence</th>
                <th className="px-3 py-2.5 text-right">Target amount</th>
                <th className="px-3 py-2.5">Version</th>
                <th className="px-3 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {displayed.map((row, i) => (
                <TargetGridRow
                  key={row.id}
                  row={row}
                  index={i}
                  scope={scopeName(row.salesperson_user_id)}
                  offering={soName(row.service_offering_id)}
                  region={regionName(row.region_id)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

// ─── Cadence badge ───────────────────────────────────────────────────────────

const CadenceBadge = ({ quarter }: { quarter: number | null }) =>
  quarter == null ? (
    <span className="rounded-full bg-card dark:bg-primary/15 border border-primary/30 px-2 py-0.5 text-xs font-medium text-primary">
      Annual
    </span>
  ) : (
    <span className="rounded-full bg-card dark:bg-info/15 border border-info/30 px-2 py-0.5 text-xs font-medium text-info">
      Q{quarter}
    </span>
  );

// ─── Row ─────────────────────────────────────────────────────────────────────

const TargetGridRow = ({
  row,
  index,
  scope,
  offering,
  region,
}: {
  row: TargetRow;
  index: number;
  scope: string;
  offering: string;
  region: string;
}) => {
  const qc = useQueryClient();

  const [mode, setMode] = useState<'view' | 'edit' | 'replan'>('view');
  const [amount, setAmount] = useState(String(num(row.target_amount)));
  const [label, setLabel] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['reports', 'bob-cockpit'] });
    qc.invalidateQueries({ queryKey: ['targets'] });
  };

  const resetForm = () => {
    setMode('view');
    setAmount(String(num(row.target_amount)));
    setLabel('');
  };

  const editMutation = useMutation({
    mutationFn: async () => TargetsApi.update(row.id, Number(amount), label || undefined),
    onSuccess: () => {
      sonnerToast.success('Target updated', { description: `New amount: ${fmtMoney(amount, row.currency)}.` });
      invalidate();
      setMode('view');
      setLabel('');
    },
    onError: (err: unknown) =>
      sonnerToast.error('Update failed', { description: errMessage(err, 'Could not update the target.') }),
  });

  const replanMutation = useMutation({
    mutationFn: async () =>
      TargetsApi.createNewVersion(row.id, Number(amount), label || undefined),
    onSuccess: () => {
      sonnerToast.success('Target re-planned', { description: `${fmtMoney(amount, row.currency)} captured as a new version.` });
      invalidate();
      setMode('view');
      setLabel('');
    },
    onError: (err: unknown) =>
      sonnerToast.error('Re-plan failed', { description: errMessage(err, 'Could not re-plan the target.') }),
  });

  const deleteMutation = useMutation({
    mutationFn: async () => TargetsApi.remove(row.id),
    onSuccess: () => {
      sonnerToast.success('Target deleted', { description: `${offering} target removed.` });
      invalidate();
      setConfirmDelete(false);
    },
    onError: (err: unknown) => {
      sonnerToast.error('Delete failed', { description: errMessage(err, 'Could not delete the target.') });
      setConfirmDelete(false);
    },
  });

  const pending = editMutation.isPending || replanMutation.isPending;
  const canSubmit = amount.length > 0 && Number(amount) >= 0 && !pending;

  return (
    <>
      <motion.tr
        initial={{ opacity: 0, y: 4 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ delay: Math.min(index * 0.02, 0.3) }}
        className="border-b border-border/50 align-top last:border-0 hover:bg-accent/20"
      >
        <td className="px-3 py-2.5 font-medium">{scope}</td>
        <td className="px-3 py-2.5">{offering}</td>
        <td className="px-3 py-2.5 text-muted-foreground">{region}</td>
        <td className="px-3 py-2.5">
          <CadenceBadge quarter={row.quarter} />
        </td>
        <td className="px-3 py-2.5 text-right tabular-nums">{fmtMoney(row.target_amount, row.currency)}</td>
        <td className="px-3 py-2.5 text-xs text-muted-foreground">
          v{row.version}
          {row.version_label ? ` · ${row.version_label}` : ''}
        </td>
        <td className="px-3 py-2.5">
          <div className="flex items-center justify-end gap-1">
            <button
              type="button"
              onClick={() => setMode(mode === 'edit' ? 'view' : 'edit')}
              title="Edit amount in place"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setMode(mode === 'replan' ? 'view' : 'replan')}
              title="Re-plan as a new version"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <History className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              title="Delete target"
              className="rounded-md p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </td>
      </motion.tr>

      {mode !== 'view' && (
        <tr className="border-b border-border/50 bg-accent/10">
          <td colSpan={7} className="px-3 py-3">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!canSubmit) return;
                if (mode === 'edit') editMutation.mutate();
                else replanMutation.mutate();
              }}
              className="flex flex-wrap items-end gap-3"
            >
              <div className="space-y-1">
                <label
                  className="text-xs font-medium text-muted-foreground"
                  htmlFor={`amt-${row.id}`}
                >
                  {mode === 'edit' ? 'New amount' : 'New version amount'} ({row.currency})
                </label>
                <input
                  id={`amt-${row.id}`}
                  required
                  type="number"
                  min={0}
                  step="1000"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  className="w-40 rounded-md border border-border bg-background px-2 py-1.5 text-sm"
                />
              </div>
              <div className="min-w-[160px] flex-1 space-y-1">
                <label
                  className="text-xs font-medium text-muted-foreground"
                  htmlFor={`lbl-${row.id}`}
                >
                  {mode === 'edit' ? 'Version label (optional)' : 'Reason / label'}
                </label>
                <input
                  id={`lbl-${row.id}`}
                  type="text"
                  value={label}
                  onChange={(e) => setLabel(e.target.value)}
                  placeholder={mode === 'edit' ? 'e.g. Corrected figure' : 'e.g. Mid-year re-forecast'}
                  className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
                />
              </div>
              <div className="flex items-center gap-2">
                <Button type="button" variant="ghost" size="sm" onClick={resetForm} disabled={pending}>
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={!canSubmit}>
                  {pending
                    ? 'Saving…'
                    : mode === 'edit'
                    ? 'Save'
                    : 'Save new version'}
                </Button>
              </div>
            </form>
            {mode === 'edit' && (
              <p className="mt-2 text-xs text-muted-foreground">
                Reducing a target beyond the org threshold may require Executive Sponsor
                approval — the server will flag it if so.
              </p>
            )}
          </td>
        </tr>
      )}

      <ConfirmDialog
        open={confirmDelete}
        destructive
        busy={deleteMutation.isPending}
        icon={<AlertTriangle className="h-5 w-5 text-destructive" />}
        title="Delete target?"
        confirmLabel="Delete"
        message={
          <>
            <p>
              Delete the {fmtMoney(row.target_amount, row.currency)} target for{' '}
              <span className="font-medium">{scope}</span> · {offering}
              {row.quarter != null ? ` (Q${row.quarter})` : ' (Annual)'}?
            </p>
            <p className="text-muted-foreground">This cannot be undone.</p>
          </>
        }
        onConfirm={() => deleteMutation.mutate()}
        onClose={() => !deleteMutation.isPending && setConfirmDelete(false)}
      />
    </>
  );
};
