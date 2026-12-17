import { useEffect, useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import {
  PageHeader, SectionPanel, MetricCard, AIActivityCard, EvidencePill, AiInsightsDrawer, InfoHint, InfoList,
} from '@/components/enterprise';
import {
  RevenueIntelligence, type RevenueBriefing,
} from '@/lib/api/endpoints';
import { describeActuals } from '@/lib/actualsState';
import { describeFreshness } from '@/lib/freshness';
import { Markdown } from '@/lib/markdown';
import {
  Target,
  TrendingUp,
  Users,
  BarChart3,
  Briefcase,
  Globe,
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  Settings2,
  RotateCcw,
  SlidersHorizontal,
  Search as SearchIcon,
  Trophy,
  ArrowUpNarrowWide,
  X,
  MapPin,
  ExternalLink,
  DollarSign,
  Flag,
  Table2,
  Grid3x3,
  Clock,
  RefreshCw, ArrowUpRight,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { formatCurrency, formatCurrencyShort, formatDate, formatDateTime, type Currency } from '@/lib/format';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { opportunitiesHref } from '@/lib/opportunityDrill';
import { CURRENCY_OPTIONS } from '@/lib/currencies';
import { RemoteBoundary, EmptyStateCard } from '@/lib/api/RemoteBoundary';
import {
  Reports as ReportsApi,
  Targets as TargetsApi,
  Opportunities as OpportunitiesApi,
  ServiceOfferings,
  Regions,
  Users as UsersApi,
  type RemoteRecord,
  type TargetUpsertBody,
  type UserDirectoryItem,
  type RegionRow,
} from '@/lib/api/endpoints';
import { toOpportunity, unwrapList } from '@/lib/api/adapters';
import { ManageTargetsGrid } from '@/components/targets/ManageTargetsGrid';
import { TargetPlanGrid } from '@/components/targets/TargetPlanGrid';
import { useAuth } from '@/contexts/AuthContext';
import { canAddCatalogEntry, isManagerPlus } from '@/lib/roles';
import { OfferingQuickCreateModal } from '@/components/shared/OfferingQuickCreateModal';
import { FiscalPeriodPicker } from '@/components/shared/FiscalPeriodPicker';
import { ExportMenu } from '@/components/shared/ExportMenu';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet';
import { Button } from '@/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { toast as sonnerToast } from 'sonner';

type BobAxisRow = {
  salesperson_user_id?: string;
  service_offering_id?: string;
  region_id?: string;
  name: string;
  target: string;
  bob: string;
  forecast: string;
  won: string;
  won_provisional?: string;
  gap: string;
  currency?: string;
  pre_sales_pair_name?: string | null;
};

type MonthlyRunratePoint = { month: string; won: string };

type BobCockpitPayload = {
  fiscal_year: number;
  currency: string;
  period_start?: string | null;
  period_end?: string | null;
  target_total: string | null;
  bob_total: string;
  forecast_total: string;
  won_to_date_total: string;
  actuals_total: string;
  actuals_variance: string;
  actuals_attainment_pct: number | null;
  actuals_is_indicative: boolean;
  target_scope_note?: string | null;
  gap: string | null;
  attainment_pct: number | null;
  coverage_x: string | null;
  won_provisional_total: string;
  forecast_basis: string;
  fx_indicative: boolean;
  is_indicative: boolean;
  bob_snapshot_at: string | null;
  bob_source_note: string;
  monthly_runrate: MonthlyRunratePoint[];
  by_salesperson: BobAxisRow[];
  by_service_offering: BobAxisRow[];
  by_region: BobAxisRow[];
};

const num = (v: string | number | null | undefined): number => {
  if (v == null) return 0;
  const n = typeof v === 'number' ? v : parseFloat(v);
  return Number.isFinite(n) ? n : 0;
};

const SUPPORTED_CURRENCIES: Currency[] = ['USD', 'EUR', 'GBP', 'INR', 'AUD'];

const isSupportedCurrency = (c: string): c is Currency =>
  (SUPPORTED_CURRENCIES as string[]).includes(c);

const fmtMoney = (raw: string | number, currency: string): string => {
  const n = num(raw);
  const c: Currency = isSupportedCurrency(currency) ? currency : 'USD';
  return formatCurrency(n, c);
};

const fmtMoneyShort = (raw: string | number, currency: string): string => {
  const n = num(raw);
  const c: Currency = isSupportedCurrency(currency) ? currency : 'USD';
  return formatCurrencyShort(n, c);
};

const currentFY = new Date().getFullYear();

const RevenueAttainment = () => {
  const [fiscalYear, setFiscalYear] = useState<number>(currentFY);
  const [regionId, setRegionId] = useState<string | null>(null);
  const [regionOptions, setRegionOptions] = useState<{ id: string; name: string }[]>([]);
  const [offeringId, setOfferingId] = useState<string | null>(null);
  const [offeringOptions, setOfferingOptions] = useState<{ id: string; name: string }[]>([]);
  const { user } = useAuth();

  const canSetTargets = !!user && (
    ['sales_manager', 'exec', 'org_admin', 'super_admin']
      .includes(user.role)
  );

  const state = useRemoteData<BobCockpitPayload>(
    ['reports', 'bob-cockpit', fiscalYear, regionId ?? 'all', offeringId ?? 'all'],
    async () =>
      (await ReportsApi.bobCockpit(
        fiscalYear, regionId ?? undefined, offeringId ?? undefined,
      )) as unknown as BobCockpitPayload,
    {
      keepPrevious: true,
      isEmpty: (d) =>
        !d ||
        (num(d.target_total) === 0 &&
          num(d.bob_total) === 0 &&
          num(d.forecast_total) === 0 &&
          num(d.won_to_date_total) === 0 &&
          d.by_salesperson.length === 0 &&
          d.by_service_offering.length === 0 &&
          d.by_region.length === 0),
      isPartial: (d) => {
        if (!d) return null;
        const fxBackedShown = num(d.actuals_total) > 0;
        return d.is_indicative && fxBackedShown ? 'indicative values' : null;
      },
    },
  );

  const handleFiscalYearChange = (fy: number) => {
    setFiscalYear(fy);
    setRegionId(null);
    setOfferingId(null);
  };

  const unfilteredRegions = regionId === null ? state.data?.by_region : undefined;
  useEffect(() => {
    if (!unfilteredRegions) return;
    setRegionOptions(
      unfilteredRegions.map((r) => ({ id: r.region_id ?? "", name: r.name })),
    );
  }, [unfilteredRegions]);

  const unfilteredOfferings =
    offeringId === null ? state.data?.by_service_offering : undefined;
  useEffect(() => {
    if (!unfilteredOfferings) return;
    setOfferingOptions(
      unfilteredOfferings.map((o) => ({ id: o.service_offering_id ?? "", name: o.name })),
    );
  }, [unfilteredOfferings]);

  return (
    <div className="space-y-6">
      <RevenueAttainmentHeader
        fiscalYear={fiscalYear}
        onFiscalYearChange={handleFiscalYearChange}
        canSetTargets={canSetTargets}
      />

      <div
        className={
          state.refreshing
            ? 'pointer-events-none opacity-60 transition-opacity'
            : 'transition-opacity'
        }
        aria-busy={state.refreshing}
      >
      <RemoteBoundary
        state={state}
        emptyTitle="No Revenue Attainment data yet"
        emptyMessage={
          'No GTM targets, won business, or qualified pipeline have been ' +
          'captured for this fiscal year. A sales leader can capture the ' +
          'annual plan via "Set Targets" — once targets exist and deals ' +
          'begin to close, this page will come alive.'
        }
      >
        {(payload) => (
          <AttainmentBody
            payload={payload}
            canManageTargets={isManagerPlus(user?.role)}
            regionId={regionId}
            onRegionChange={setRegionId}
            regionOptions={regionOptions}
            offeringId={offeringId}
            onOfferingChange={setOfferingId}
            offeringOptions={offeringOptions}
          />
        )}
      </RemoteBoundary>
      </div>
    </div>
  );
};

export const TargetManagementSection = ({ fiscalYear }: { fiscalYear: number }) => {
  const [mode, setMode] = useState<'manage' | 'plan'>('manage');
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          <button
            type="button"
            onClick={() => setMode('manage')}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              mode === 'manage' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
            }`}
          >
            <Table2 className="h-3.5 w-3.5" /> Manage targets
          </button>
          <button
            type="button"
            onClick={() => setMode('plan')}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              mode === 'plan' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
            }`}
          >
            <Grid3x3 className="h-3.5 w-3.5" /> Plan grid (bulk)
          </button>
        </div>
        <p className="hidden text-xs text-muted-foreground sm:block">
          {mode === 'manage'
            ? 'View, edit, re-plan or delete individual targets.'
            : 'Set many salespeople or regions across quarters, then Save All.'}
        </p>
      </div>
      {mode === 'manage'
        ? <ManageTargetsGrid fiscalYear={fiscalYear} />
        : <TargetPlanGrid fiscalYear={fiscalYear} />}
    </div>
  );
};

export default RevenueAttainment;

const RevenueAttainmentHeader = ({
  fiscalYear,
  onFiscalYearChange,
  canSetTargets,
}: {
  fiscalYear: number;
  onFiscalYearChange: (fy: number) => void;
  canSetTargets: boolean;
}) => (
  <PageHeader
    title="Revenue Attainment"
    className="mb-0"
    description="Are we on track to achieve the FY revenue target — and where is the risk?"
    actions={
      <>
        <FiscalPeriodPicker fiscalYear={fiscalYear} onFiscalYearChange={onFiscalYearChange} />
        <AiInsightsDrawer
          title="Executive briefing"
          triggerLabel="AI Briefing"
          description="CRO-level narrative, forecast intelligence, and ranked recommendations over the numbers on this page."
        >
          <RevenueBriefingPanel />
        </AiInsightsDrawer>
        {canSetTargets && (
          <Link
            to="/revenue-attainment/targets"
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <Table2 className="h-4 w-4" /> Manage Targets
          </Link>
        )}
      </>
    }
  />
);

const RevenueBriefingPanel = () => {
  const qc = useQueryClient();
  const state = useRemoteData<RevenueBriefing>(
    ['revenue-intelligence', 'briefing'],
    RevenueIntelligence.briefing,
    { isEmpty: () => false },
  );

  const regenerate = useMutation({
    mutationFn: RevenueIntelligence.refreshBriefing,
    onSuccess: (fresh: RevenueBriefing) => {
      qc.setQueryData(['revenue-intelligence', 'briefing'], fresh);
      qc.invalidateQueries({ queryKey: ['revenue-controller'] });
      sonnerToast.success('Briefing regenerated', {
        description: 'The Revenue Controller re-read the book and rewrote the narrative.',
      });
    },
    onError: (err: unknown) => {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message)
          : 'Could not regenerate the briefing.';
      sonnerToast.error('Regenerate failed', { description: msg });
    },
  });

  if (state.status === 'forbidden') return null;
  return (
    <RemoteBoundary
      state={state}
      loadingRows={3}
      emptyTitle="No revenue briefing yet"
      emptyMessage="The executive briefing composes the Revenue Controller and Deal Coach — it appears once there is revenue data for this fiscal year."
    >
      {(b) => {
        const h = b.revenue_health ?? {};
        const cur = (b.reporting_currency as Currency) ?? 'USD';
        const pct = (v?: number) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`);
        const recs = b.recommendations ?? [];
        const fresh = describeFreshness(b.review_age_seconds);
        const busy = regenerate.isPending;
        return (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-muted/30 px-3 py-2">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                <Clock className="h-3.5 w-3.5 shrink-0" />
                {b.generated_at && <span>Written {formatDateTime(b.generated_at)}</span>}
                <span aria-hidden>·</span>
                <span
                  className={
                    fresh.stale ? 'font-medium text-amber-600 dark:text-amber-500' : undefined
                  }
                  title={b.review_as_of ? formatDateTime(b.review_as_of) : undefined}
                >
                  {fresh.unknown ? 'data freshness unknown' : `from data ${fresh.label}`}
                </span>
              </div>
              <Button
                size="sm"
                variant={fresh.stale ? 'default' : 'outline'}
                onClick={() => regenerate.mutate()}
                disabled={busy}
                className="h-7 shrink-0 gap-1.5 text-xs"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
                {busy ? 'Regenerating…' : 'Regenerate'}
              </Button>
            </div>
            {fresh.stale && !busy && (
              <p className="text-xs text-amber-600 dark:text-amber-500">
                These numbers are {fresh.label.replace(' ago', ' old')} — the KPIs above are
                live, so regenerate before quoting this narrative.
              </p>
            )}
            {busy && (
              <p className="text-xs text-muted-foreground">
                Re-reading the book and rewriting the narrative — this takes a few seconds.
              </p>
            )}
            <div className="grid gap-3 sm:grid-cols-4">
              <MetricCard label="Attainment" icon={Target} tone="primary"
                value={pct(h.attainment)} sublabel={b.fiscal_year ? `FY${b.fiscal_year}` : undefined}
                info="Won to date ÷ Target × 100 — firm bookings only, level-selected target. The server-authoritative figure; never recomputed for this briefing." />
              <MetricCard label="Won to date" icon={CheckCircle2} tone="success"
                href={opportunitiesHref({
                  filter: 'closed_won',
                  outcomeFrom: b.period_start,
                  outcomeTo: b.period_end,
                })}
                value={formatCurrencyShort(h.won_to_date ?? 0, cur)}
                info="Sum of deal value for opportunities Closed-Won this fiscal year — firm bookings only." />
              <MetricCard label="Gap to target" icon={AlertTriangle}
                tone={(h.gap ?? 0) > 0 ? 'warning' : 'success'}
                href={opportunitiesHref({
                  open: true,
                  closeFrom: b.period_start,
                  closeTo: b.period_end,
                })}
                value={formatCurrencyShort(h.gap ?? 0, cur)}
                info="Target − Won to date (firm bookings only), floored at 0." />
              <MetricCard label="Coverage" icon={BarChart3} tone="neutral"
                href={opportunitiesHref({
                  open: true,
                  hasPromise: true,
                  closeFrom: b.period_start,
                  closeTo: b.period_end,
                })}
                value={h.coverage != null ? `${h.coverage.toFixed(2)}x` : '—'}
                info="Weighted open pipeline ÷ remaining gap — how many times over the shortfall your probability-weighted pipeline covers. Shown as '—' when there's no gap to divide by." />
            </div>

            <SectionPanel
              title="Executive briefing"
              icon={TrendingUp}
              actions={b.fx_indicative ? <EvidencePill source="heuristic" label="fx indicative" /> : undefined}
            >
              {b.executive_summary ? (
                <Markdown
                  text={b.executive_summary}
                  className="text-sm leading-relaxed text-foreground/90"
                />
              ) : (
                <p className="text-sm text-muted-foreground">No summary for this period.</p>
              )}
              {(b.evidence_refs ?? []).length > 0 && (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {(b.evidence_refs ?? []).slice(0, 6).map((r) => (
                    <EvidencePill key={r} source="citation" cite={r} />
                  ))}
                </div>
              )}
            </SectionPanel>

            {recs.length > 0 && (
              <SectionPanel title={`Recommendations (${recs.length})`} icon={AlertTriangle}>
                <div className="space-y-2">
                  {recs.map((r, i) => (
                    <AIActivityCard
                      key={i}
                      agentName="Revenue Controller"
                      title={r.why ?? r.action ?? r.code ?? 'Recommendation'}
                      detail={[r.business_impact, r.expected_outcome, r.action].filter(Boolean).join(' — ') || undefined}
                      evidence={
                        <>
                          {r.source && <EvidencePill source="agent" label={String(r.source)} />}
                          {(r.evidence ?? []).slice(0, 4).map((e) => (
                            <EvidencePill key={e} source="citation" cite={e} />
                          ))}
                        </>
                      }
                    />
                  ))}
                </div>
              </SectionPanel>
            )}
          </div>
        );
      }}
    </RemoteBoundary>
  );
};

export const CloneFromPriorFiscalDialog = ({ fiscalYear }: { fiscalYear: number }) => {
  const priorFy = fiscalYear - 1;
  const [open, setOpen] = useState(false);
  const [versionLabel, setVersionLabel] = useState('');
  const qc = useQueryClient();

  const mutation = useMutation({
    mutationFn: async () =>
      TargetsApi.cloneFromPriorFiscal(
        priorFy,
        fiscalYear,
        versionLabel || `Cloned from FY${priorFy}`,
      ),
    onSuccess: (data: unknown) => {
      const count =
        data && typeof data === 'object' && 'cloned_count' in data
          ? Number((data as { cloned_count: number }).cloned_count)
          : 0;
      sonnerToast.success(count > 0 ? 'Prior-year targets cloned' : 'Nothing to clone', { description: count > 0
            ? `${count} target row${count === 1 ? '' : 's'} from FY ${priorFy} were cloned into FY ${fiscalYear}. You can now edit them.`
            : `No FY ${priorFy} targets were found to clone.` });
      qc.invalidateQueries({ queryKey: ['reports', 'bob-cockpit'] });
      qc.invalidateQueries({ queryKey: ['targets'] });
      setOpen(false);
      setVersionLabel('');
    },
    onError: (err: unknown) => {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message)
          : 'Could not clone targets.';
      sonnerToast.error('Clone failed', { description: msg });
    },
  });

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline" className="gap-1.5">
          <ClipboardList className="h-3.5 w-3.5" /> Clone from prior FY
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Clone targets from FY {priorFy}</DialogTitle>
          <DialogDescription>
            Clone all FY {priorFy} targets into FY {fiscalYear}? You will be
            able to edit them afterwards. (V&amp;R FR-T-11 — GTM-meeting
            carry-over.)
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!mutation.isPending) mutation.mutate();
          }}
          className="space-y-4"
        >
          <div className="space-y-1.5">
            <label className="text-xs font-medium" htmlFor="bob-clone-label">
              Version label (audit trail)
            </label>
            <input
              id="bob-clone-label"
              type="text"
              value={versionLabel}
              onChange={(e) => setVersionLabel(e.target.value)}
              placeholder={`Cloned from FY${priorFy}`}
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
            />
            <p className="text-xs text-muted-foreground">
              Defaults to &quot;Cloned from FY{priorFy}&quot; if left blank.
            </p>
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="ghost"
              onClick={() => setOpen(false)}
              disabled={mutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {mutation.isPending ? 'Cloning…' : `Clone FY${priorFy} → FY${fiscalYear}`}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
};

type AttainmentGroupBy = 'salesperson' | 'service' | 'region';
type AttainmentCoverageBand = 'all' | 'under' | 'ontrack' | 'over';
type AttainmentSortKey = 'name' | 'target' | 'forecast' | 'won' | 'gap' | 'coverage';

const GROUP_META: Record<AttainmentGroupBy, { label: string; header: string; idKey: 'salesperson_user_id' | 'service_offering_id' | 'region_id'; icon: typeof Users }> = {
  salesperson: { label: 'Salesperson',       header: 'Salesperson',       idKey: 'salesperson_user_id',    icon: Users },
  service:     { label: 'Service offering',  header: 'Service offering',  idKey: 'service_offering_id',    icon: Briefcase },
  region:      { label: 'Region',            header: 'Region',            idKey: 'region_id',              icon: Globe },
};

export const attainmentOf = (r: BobAxisRow): number => {
  const t = num(r.target);
  if (t === 0) return 0;
  return (num(r.won) / t) * 100;
};

export const RevenueRiskPanel = ({
  rows, currency, groupLabel, orgAttainment, onRowClick,
}: {
  rows: BobAxisRow[];
  currency: string;
  groupLabel: string;
  orgAttainment: number | null;
  onRowClick?: (row: BobAxisRow) => void;
}) => {
  const orgAttain = orgAttainment;
  const status =
    orgAttain == null ? { label: 'No target set', cls: 'bg-muted text-muted-foreground' }
    : orgAttain >= 100 ? { label: 'On track', cls: 'bg-success/10 text-success' }
    : orgAttain >= 70 ? { label: 'Needs attention', cls: 'bg-warning/10 text-warning' }
    : { label: 'High risk', cls: 'bg-destructive/10 text-destructive' };
  const risks = rows
    .filter((r) => num(r.target) > 0 && attainmentOf(r) < 70)
    .sort((a, b) => num(b.gap) - num(a.gap))
    .slice(0, 3);
  const contributors = [...rows]
    .sort((a, b) => num(b.won) - num(a.won))
    .filter((r) => num(r.won) > 0)
    .slice(0, 3);

  const rowBtn = (r: BobAxisRow, right: React.ReactNode, key: string) => (
    <li key={key}>
      <button
        type="button"
        onClick={onRowClick ? () => onRowClick(r) : undefined}
        className="flex w-full items-center justify-between gap-3 rounded-lg border border-border bg-background px-3 py-2 text-left text-sm transition-colors hover:border-primary/40"
      >
        <span className="min-w-0 truncate font-medium">{r.name}</span>
        <span className="shrink-0 tabular-nums">{right}</span>
      </button>
    </li>
  );

  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold">
          Revenue Risk &amp; Performance
          <InfoHint contentClassName="max-w-80">
            <InfoList rows={[
              { label: 'Status pill', info: 'On track ≥100% attained · Needs attention 70–99% · High risk <70% · No target set when there is nothing to divide by. Attainment = Won ÷ Target × 100 — the SAME figure the Gap KPI card above uses, never recomputed here.' },
              { label: 'Where to intervene · largest gaps', info: `Rows with Target > 0 and attainment below 70%, sorted by gap (Target − Won) descending, top 3 shown.` },
              { label: 'Top contributors · firm Won', info: 'Rows with firm Won > 0, sorted by Won descending, top 3 shown.' },
            ]} />
          </InfoHint>
        </h3>
        <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold ${status.cls}`}>
          {status.label}{orgAttain != null ? ` · ${orgAttain.toFixed(1)}% attained` : ''}
        </span>
      </div>
      <div className="grid gap-6 md:grid-cols-2">
        <div>
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Where to intervene · largest gaps
          </p>
          {risks.length === 0 ? (
            <p className="text-sm text-muted-foreground">No {groupLabel.toLowerCase()} is below 70% attainment.</p>
          ) : (
            <ul className="space-y-1.5">
              {risks.map((r) => rowBtn(
                r,
                <>
                  <span className="text-destructive">{attainmentOf(r).toFixed(0)}%</span>
                  <span className="ml-2 text-muted-foreground">gap {fmtMoneyShort(num(r.gap), currency)}</span>
                </>,
                `risk-${r.name}`,
              ))}
            </ul>
          )}
        </div>
        <div>
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Top contributors · firm Won
          </p>
          {contributors.length === 0 ? (
            <p className="text-sm text-muted-foreground">No firm Won recorded yet this year.</p>
          ) : (
            <ul className="space-y-1.5">
              {contributors.map((r, i) => rowBtn(
                r,
                <span className="text-success">{fmtMoneyShort(num(r.won), currency)}</span>,
                `contrib-${r.name}-${i}`,
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
};

type MultiCurrencyRollup = {
  base_currency: string;
  cumulative: string;
  by_currency: Record<string, string>;
  fx_snapshot_date?: string;
  is_indicative?: boolean;
  is_mock_rates?: boolean;
  error?: string;
};

const MultiCurrencyPanel = ({ defaultCurrency }: { defaultCurrency: string }) => {
  const [base, setBase] = useState<string>(
    /^[A-Z]{3}$/.test(defaultCurrency) ? defaultCurrency : 'USD',
  );
  const state = useRemoteData<MultiCurrencyRollup>(
    ['reports', 'multi-currency-rollup', base],
    async () => (await ReportsApi.multiCurrencyRollup(base)) as unknown as MultiCurrencyRollup,
    { isEmpty: () => false, isPartial: () => null },
  );
  return (
    <div className="rounded-xl border border-border bg-card p-3.5 shadow-card">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-2">
        <p className="text-xs font-semibold uppercase tracking-wider text-primary">Open pipeline · view in any currency</p>
        <select
          value={base}
          onChange={(e) => setBase(e.target.value)}
          aria-label="Convert open pipeline to currency"
          className="rounded-md border border-input bg-background px-2 py-1 text-xs outline-none focus:ring-2 focus:ring-ring"
        >
          {CURRENCY_OPTIONS.map((o) => (
            <option key={o.code} value={o.code}>{o.code} — {o.name}</option>
          ))}
        </select>
      </div>
      <RemoteBoundary state={state} emptyTitle="" emptyMessage="">
        {(d) => (
          d.error ? (
            <p className="text-xs text-muted-foreground">{d.error}</p>
          ) : (
            <div>
              <div className="text-2xl font-bold leading-tight tabular-nums break-words text-foreground">{fmtMoney(d.cumulative, d.base_currency)}</div>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Total open pipeline (TCV) converted to {d.base_currency}
                {d.is_indicative ? <span className="font-medium text-warning"> · indicative rates</span> : null}
              </p>
              {Object.keys(d.by_currency || {}).length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {Object.entries(d.by_currency).map(([ccy, amt]) => (
                    <span key={ccy} className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-xs">
                      <span className="font-semibold">{ccy}</span> {fmtMoney(amt, ccy)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )
        )}
      </RemoteBoundary>
    </div>
  );
};

export const AttainmentBody = ({
  payload, canManageTargets = false,
  regionId = null, onRegionChange, regionOptions = [],
  offeringId = null, onOfferingChange, offeringOptions = [],
}: {
  payload: BobCockpitPayload;
  regionId?: string | null;
  onRegionChange?: (id: string | null) => void;
  regionOptions?: { id: string; name: string }[];
  offeringId?: string | null;
  onOfferingChange?: (id: string | null) => void;
  offeringOptions?: { id: string; name: string }[];
  canManageTargets?: boolean;
}) => {
  const currency = payload.currency || 'USD';

  const [groupBy, setGroupBy]               = useState<AttainmentGroupBy>('salesperson');
  const [coverageBand, setCoverageBand]     = useState<AttainmentCoverageBand>('all');
  const [search, setSearch]                 = useState('');
  const [topN, setTopN]                     = useState<number | 'all'>('all');
  const [sortKey, setSortKey]               = useState<AttainmentSortKey>('coverage');
  const [sortDesc, setSortDesc]             = useState<boolean>(true);
  const [selectedRep, setSelectedRep] = useState<RepDrawerMember | null>(null);

  const handleAxisRowClick = (row: BobAxisRow) => {
    if (row.salesperson_user_id) {
      setSelectedRep({
        id: row.salesperson_user_id,
        name: row.name,
        target: row.target,
        won: row.won,
        won_provisional: row.won_provisional,
        gap: row.gap,
        forecast: row.forecast,
        currency: row.currency,
      });
    } else if (groupBy === 'service' && row.service_offering_id && onOfferingChange) {
      onOfferingChange(row.service_offering_id);
    } else if (groupBy === 'region' && row.region_id && onRegionChange) {
      onRegionChange(row.region_id);
    } else {
      setSearch(row.name);
    }
  };

  const rawRows: BobAxisRow[] =
    groupBy === 'salesperson' ? payload.by_salesperson
    : groupBy === 'service'   ? payload.by_service_offering
    :                           payload.by_region;

  const filteredRows = useMemo(() => {
    const term = search.trim().toLowerCase();
    const bandMatch = (cov: number, t: number): boolean => {
      if (coverageBand === 'all') return true;
      if (coverageBand === 'under')   return t > 0 && cov < 70;
      if (coverageBand === 'ontrack') return t > 0 && cov >= 70 && cov <= 100;
      if (coverageBand === 'over')    return t > 0 && cov > 100;
      return true;
    };
    return rawRows.filter((r) => {
      if (term && !r.name.toLowerCase().includes(term)) return false;
      return bandMatch(attainmentOf(r), num(r.target));
    });
  }, [rawRows, search, coverageBand]);

  const displayRows = useMemo(() => {
    const keyOf = (r: BobAxisRow): number | string => {
      switch (sortKey) {
        case 'name':     return r.name.toLowerCase();
        case 'target':   return num(r.target);
        case 'forecast': return num(r.forecast);
        case 'won':      return num(r.won);
        case 'gap':      return num(r.gap);
        case 'coverage': return attainmentOf(r);
      }
    };
    const sorted = [...filteredRows].sort((a, b) => {
      const ka = keyOf(a); const kb = keyOf(b);
      if (typeof ka === 'string' && typeof kb === 'string') {
        return sortDesc ? kb.localeCompare(ka) : ka.localeCompare(kb);
      }
      return sortDesc ? (kb as number) - (ka as number) : (ka as number) - (kb as number);
    });
    return topN === 'all' ? sorted : sorted.slice(0, topN);
  }, [filteredRows, sortKey, sortDesc, topN]);

  const filterActive = search !== '' || coverageBand !== 'all' || topN !== 'all';
  const drillCaveat = filterActive
    ? ' Note: the list opens the whole fiscal year for the selected region — '
      + 'the table’s search / attainment / Top-N filters cannot be applied '
      + 'to it.'
    : '';
  const filteredTotals = useMemo(() => {
    const sum = (get: (r: BobAxisRow) => string) =>
      displayRows.reduce((a, r) => a + num(get(r)), 0);
    return {
      target: sum(r => r.target),
      bob:    sum(r => r.bob),
      forecast: sum(r => r.forecast),
      won:    sum(r => r.won),
      gap:    sum(r => r.gap),
    };
  }, [displayRows]);

  const shownTarget   = filterActive ? filteredTotals.target   : num(payload.target_total);
  const shownForecast = filterActive ? filteredTotals.forecast : num(payload.forecast_total);
  const shownWon      = filterActive ? filteredTotals.won      : num(payload.won_to_date_total);
  const shownGap      = filterActive ? filteredTotals.gap      : num(payload.gap);
  const shownAttainment: number | null = filterActive
    ? (shownTarget > 0 ? (shownWon / shownTarget) * 100 : null)
    : payload.attainment_pct;

  const narrowing = { regionId, serviceOfferingId: offeringId };

  const scopeNote = payload.target_scope_note ?? null;
  const noTarget = !filterActive && shownTarget <= 0;
  const overage = !filterActive && shownTarget > 0 ? shownWon - shownTarget : 0;
  const isOver = overage > 0;

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        All amounts in <span className="font-semibold text-foreground">{currency}</span> — deals in other currencies are FX-converted into {currency}
        {payload.fx_indicative ? <span className="font-medium text-warning"> (indicative rates)</span> : null}.
      </p>

      <AttainmentFilterBar
        groupBy={groupBy}       onGroupByChange={setGroupBy}
        coverageBand={coverageBand} onCoverageBandChange={setCoverageBand}
        search={search}         onSearchChange={setSearch}
        topN={topN}             onTopNChange={setTopN}
        totalRows={rawRows.length}
        filteredCount={displayRows.length}
        filterActive={filterActive}
        regionId={regionId}
        onRegionChange={onRegionChange}
        regionOptions={regionOptions}
        offeringId={offeringId}
        onOfferingChange={onOfferingChange}
        offeringOptions={offeringOptions}
        onReset={() => {
          setSearch(''); setCoverageBand('all'); setTopN('all');
          onRegionChange?.(null);
          onOfferingChange?.(null);
        }}
      />

      <div className={`grid grid-cols-2 gap-3 lg:grid-cols-4`}>
        <KpiCard
          label={filterActive ? 'Target (filtered)' : 'Annual Target'}
          value={scopeNote && !filterActive ? '—' : fmtMoney(shownTarget, currency)}
          icon={Target}
          tone="primary"
          sub={`FY ${payload.fiscal_year} · ${currency}`}
          href={canManageTargets ? '/revenue-attainment/targets' : undefined}
          delay={0}
          info={scopeNote && !filterActive ? scopeNote : `The FY${payload.fiscal_year} target — company-level plus any per-salesperson/region/offering targets, level-selected (never summed across levels). While a filter or search is active, this becomes the sum of Target across only the matching rows below.`}
        />
        <KpiCard
          label="Sales Forecast"
          value={fmtMoney(shownForecast, currency)}
          icon={TrendingUp}
          tone="warning"
          sub="Probability-weighted open pipeline"
          href={opportunitiesHref({
            open: true,
            hasPromise: true,
            closeFrom: payload.period_start,
            closeTo: payload.period_end,
            ...narrowing,
          })}
          delay={0.1}
          info={
            'Sum of (deal value × win probability) across every OPEN promised ' +
            'opportunity closing this fiscal year — the probability-weighted ' +
            'pipeline, not the raw open-pipeline total. Opens those deals; the ' +
            'list shows their RAW contract value, so it totals more than this ' +
            'weighted figure.' + drillCaveat
          }
        />
        <KpiCard
          label="Won to Date"
          value={fmtMoney(shownWon, currency)}
          icon={CheckCircle2}
          tone="success"
          sub={
            num(payload.won_provisional_total) > 0
              ? `Firm · + ${fmtMoneyShort(num(payload.won_provisional_total), currency)} provisional`
              : 'Firm Closed-Won value'
          }
          href={opportunitiesHref({
            filter: 'closed_won',
            outcomeFrom: payload.period_start,
            outcomeTo: payload.period_end,
            ...narrowing,
          })}
          delay={0.15}
          info={
            'Sum of deal value for opportunities Closed-Won this fiscal year ' +
            '— FIRM bookings only. Provisional (verbally won, unsigned) deals ' +
            'are tracked separately and shown as the "+ provisional" note, ' +
            'never included in this figure.' + drillCaveat
          }
        />
        <KpiCard
          label={
            filterActive
              ? 'Σ Row Gaps (filtered)'
              : noTarget || shownGap > 0
                ? 'Gap to Target'
                : isOver ? 'Target Exceeded' : 'Target Met'
          }
          value={
            noTarget ? '—'
              : isOver ? `+${fmtMoney(overage, currency)}`
                : fmtMoney(shownGap, currency)
          }
          icon={AlertTriangle}
          tone={
            noTarget ? 'info' : shownGap > 0 ? 'destructive' : 'success'
          }
          sub={
            shownAttainment != null
              ? `${shownAttainment.toFixed(1)}% attained`
              : 'No target set'
          }
          href={opportunitiesHref({
            open: true,
            closeFrom: payload.period_start,
            closeTo: payload.period_end,
            ...narrowing,
          })}
          delay={0.2}
          info={
            'Target − Won to date (firm bookings only), floored at 0. Positive ' +
            '= short of target ("Gap to Target"). Clear the plan and this ' +
            'shows how far PAST it you are ("Target Exceeded"); land exactly ' +
            'on it and it reads "Target Met". With no target set there is ' +
            'nothing to subtract from, so it shows "—" rather than a zero ' +
            'that would look like an achievement. ' +
            'Opens every OPEN deal closing this fiscal year — any deal ' +
            'can close the gap, promised or not, so this is a wider list than ' +
            'Sales Forecast. While filtered, shown as "Σ Row Gaps" — the sum of ' +
            'each matching row’s own floored gap, not one org-wide ' +
            'subtraction.' + drillCaveat
          }
        />
      </div>

      <RevenueRiskPanel
        rows={filteredRows}
        currency={currency}
        groupLabel={GROUP_META[groupBy].header}
        orgAttainment={shownAttainment}
        onRowClick={handleAxisRowClick}
      />

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
        <div className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
          <h3 className="text-sm font-semibold flex items-center gap-1.5">
            <BarChart3 className="h-3.5 w-3.5 text-muted-foreground" />
            Sales Performance · by {GROUP_META[groupBy].header.toLowerCase()}
            {filterActive && (
              <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
                {displayRows.length} of {rawRows.length}
              </span>
            )}
            <InfoHint contentClassName="max-w-80">
              <InfoList rows={[
                { label: 'Target', info: `This ${GROUP_META[groupBy].header.toLowerCase()}'s target for the fiscal year — level-selected, never summed.` },
                { label: 'Forecast', info: 'Sum of (deal value × win probability) across this row\'s OPEN opportunities — probability-weighted.' },
                { label: 'Won', info: 'Sum of deal value for this row\'s Closed-Won opportunities — firm bookings only.' },
                { label: 'Gap', info: 'Target − Won, floored at 0. Red when positive (short of target); green at 0 (met or exceeded).' },
                { label: 'Attainment', info: 'Won ÷ Target × 100, capped at 150% for the bar — the bar fills green at 100%+, amber below it.' },
              ]} />
            </InfoHint>
          </h3>
          <div className="flex items-center gap-2">
            <SortToggle sortKey={sortKey} sortDesc={sortDesc} onChange={(k, d) => { setSortKey(k); setSortDesc(d); }} />
            <ExportMenu
              dataset="revenue-attainment"
              formats={['csv', 'xlsx', 'pdf']}
              noun={`${GROUP_META[groupBy].label.toLowerCase()} rows`}
              count={displayRows.length}
              params={{
                fiscal_year: payload.fiscal_year,
                group_by: groupBy,
                coverage_band: coverageBand,
                q: search || undefined,
                top_n: topN === 'all' ? undefined : topN,
                sort: sortKey,
                order: sortDesc ? 'desc' : 'asc',
                region_id: regionId ?? undefined,
                service_offering_id: offeringId ?? undefined,
              }}
            />
          </div>
        </div>
        <AxisTable
          bare
          rows={displayRows}
          currency={currency}
          axisHeader={GROUP_META[groupBy].header}
          idKey={GROUP_META[groupBy].idKey}
          showPresalesPair={false}
          onRowClick={handleAxisRowClick}
        />
        {groupBy === 'salesperson' && num(payload.target_total) === 0 && displayRows.length > 0 && (
          <p className="border-t border-border px-4 py-3 text-xs text-muted-foreground">
            Salespeople are listed because they have won business or pipeline; no targets
            have been set for this FY yet. Use &quot;Manage Targets&quot; to capture quotas (FR-T-02).
          </p>
        )}
      </div>

      <RunrateChart
        points={payload.monthly_runrate}
        currency={currency}
        fiscalYear={payload.fiscal_year}
        regionLabel={
          [
            regionId ? regionOptions.find((r) => r.id === regionId)?.name : null,
            offeringId ? offeringOptions.find((o) => o.id === offeringId)?.name : null,
          ].filter(Boolean).join(' · ') || null
        }
        tableFiltersActive={filterActive}
      />

      <ActualsSection
        total={num(payload.actuals_total)}
        attainmentPct={payload.actuals_attainment_pct ?? null}
        currency={currency}
        indicative={payload.actuals_is_indicative === true}
      />

      {selectedRep && (
        <RepDetailDrawer
          member={selectedRep}
          fiscalYear={payload.fiscal_year}
          onClose={() => setSelectedRep(null)}
        />
      )}
    </div>
  );
};

const ActualsSection = ({
  total,
  attainmentPct,
  currency,
  indicative,
}: {
  total: number;
  attainmentPct: number | null;
  currency: Currency;
  indicative: boolean;
}) => {
  const state = describeActuals({ total, attainmentPct });
  return (
    <SectionPanel
      title="Revenue Recognized"
      icon={CheckCircle2}
      description="Ledger 4 · realized revenue from Delivery/PMO — separate from bookings"
      actions={
        <div className="flex items-center gap-2">
          {indicative && <EvidencePill source="heuristic" label="fx indicative" />}
          <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
            Read-only
          </span>
          <InfoHint>Realized revenue reported back by Delivery/PMO, keyed to actual delivery of already-won work — Ledger 4, separate from Bookings (Won to date) above. An honest absence — never a fabricated $0 — until Delivery has synced actuals for this org.</InfoHint>
        </div>
      }
    >
      {state.connected ? (
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className="text-2xl font-bold tabular-nums">
            {fmtMoney(total, currency)}
          </span>
          <span className="text-sm text-muted-foreground">{state.headline}</span>
        </div>
      ) : (
        <p className="text-sm font-medium text-foreground">{state.headline}</p>
      )}
      <p className="mt-1.5 max-w-3xl text-xs text-muted-foreground">{state.detail}</p>
    </SectionPanel>
  );
};

const COVERAGE_BAND_OPTIONS: { key: AttainmentCoverageBand; label: string; hint: string }[] = [
  { key: 'all',     label: 'All',        hint: 'No attainment filter' },
  { key: 'under',   label: '< 70%',      hint: 'Behind plan — needs pipeline' },
  { key: 'ontrack', label: '70–100%',    hint: 'On-track attainment' },
  { key: 'over',    label: '> 100%',     hint: 'Over plan — target exceeded' },
];

const TOP_N_OPTIONS: { key: number | 'all'; label: string }[] = [
  { key: 5,     label: 'Top 5' },
  { key: 10,    label: 'Top 10' },
  { key: 25,    label: 'Top 25' },
  { key: 'all', label: 'All' },
];

const AttainmentFilterBar = ({
  groupBy, onGroupByChange,
  coverageBand, onCoverageBandChange,
  search, onSearchChange,
  topN, onTopNChange,
  totalRows, filteredCount,
  filterActive, onReset,
  regionId = null, onRegionChange, regionOptions = [],
  offeringId = null, onOfferingChange, offeringOptions = [],
}: {
  groupBy: AttainmentGroupBy;
  onGroupByChange: (g: AttainmentGroupBy) => void;
  coverageBand: AttainmentCoverageBand;
  onCoverageBandChange: (b: AttainmentCoverageBand) => void;
  search: string;
  onSearchChange: (s: string) => void;
  topN: number | 'all';
  onTopNChange: (n: number | 'all') => void;
  totalRows: number;
  filteredCount: number;
  filterActive: boolean;
  onReset: () => void;
  regionId?: string | null;
  onRegionChange?: (id: string | null) => void;
  regionOptions?: { id: string; name: string }[];
  offeringId?: string | null;
  onOfferingChange?: (id: string | null) => void;
  offeringOptions?: { id: string; name: string }[];
}) => {
  const [showMore, setShowMore] = useState(false);
  const secondaryActive = coverageBand !== 'all' || topN !== 'all';
  const moreOpen = showMore || secondaryActive;
  const anyActive = filterActive || regionId !== null || offeringId !== null;

  return (
    <div className="sticky top-0 z-20 rounded-xl border border-border bg-card/95 p-3 shadow-card backdrop-blur">
      <div className="flex flex-wrap items-center gap-2 lg:gap-3">
        <div className="relative flex-1 min-w-[160px] lg:max-w-[260px]">
          <SearchIcon className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder={`Search ${GROUP_META[groupBy].header.toLowerCase()}…`}
            className="h-8 w-full rounded-md border border-input bg-background pl-7 pr-6 text-xs outline-none focus:ring-2 focus:ring-ring"
          />
          {search && (
            <button
              onClick={() => onSearchChange('')}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-accent"
              aria-label="Clear search"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
          {(Object.keys(GROUP_META) as AttainmentGroupBy[]).map((k) => {
            const Icon = GROUP_META[k].icon;
            const active = groupBy === k;
            return (
              <button
                key={k}
                onClick={() => onGroupByChange(k)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                  active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                }`}
                title={`Group by ${GROUP_META[k].label}`}
              >
                <Icon className="h-3.5 w-3.5" />
                {GROUP_META[k].label}
              </button>
            );
          })}
        </div>

        {onRegionChange && regionOptions.length > 1 && (
          <select
            aria-label="Filter by region"
            value={regionId ?? 'all'}
            onChange={(e) =>
              onRegionChange(e.target.value === 'all' ? null : e.target.value)
            }
            className={`h-8 rounded-md border bg-background px-2 text-xs outline-none focus:ring-2 focus:ring-ring ${
              regionId !== null
                ? 'border-primary/40 text-primary'
                : 'border-input text-muted-foreground'
            }`}
          >
            <option value="all">All regions</option>
            {regionOptions.map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </select>
        )}

        {onOfferingChange && offeringOptions.length > 1 && (
          <select
            aria-label="Filter by service offering"
            value={offeringId ?? 'all'}
            onChange={(e) =>
              onOfferingChange(e.target.value === 'all' ? null : e.target.value)
            }
            className={`h-8 rounded-md border bg-background px-2 text-xs outline-none focus:ring-2 focus:ring-ring ${
              offeringId !== null
                ? 'border-primary/40 text-primary'
                : 'border-input text-muted-foreground'
            }`}
          >
            <option value="all">All offerings</option>
            {offeringOptions.map((o) => (
              <option key={o.id} value={o.id}>{o.name}</option>
            ))}
          </select>
        )}

        <button
          onClick={() => setShowMore((v) => !v)}
          aria-expanded={moreOpen}
          className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium transition-colors ${
            moreOpen
              ? 'border-primary/40 bg-primary/10 text-primary'
              : 'border-border bg-background text-muted-foreground hover:bg-accent'
          }`}
        >
          <SlidersHorizontal className="h-3 w-3" /> More filters
          {secondaryActive && <span className="ml-0.5 h-1.5 w-1.5 rounded-full bg-primary" />}
        </button>

        <div className="ml-auto flex items-center gap-2">
          <span className="text-xs text-muted-foreground">
            {filterActive ? (
              <><span className="font-semibold text-foreground">{filteredCount}</span> of {totalRows}</>
            ) : (
              <>{totalRows} {GROUP_META[groupBy].label.toLowerCase()}{totalRows === 1 ? '' : 's'}</>
            )}
          </span>
          {anyActive && (
            <button
              onClick={onReset}
              className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-accent"
            >
              <RotateCcw className="h-3 w-3" /> Reset
            </button>
          )}
        </div>
      </div>

      {moreOpen && (
        <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-border/60 pt-2 lg:gap-3">
          <span className="text-xs font-medium text-muted-foreground">Attainment</span>
          <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
            {COVERAGE_BAND_OPTIONS.map((o) => {
              const active = coverageBand === o.key;
              return (
                <button
                  key={o.key}
                  onClick={() => onCoverageBandChange(o.key)}
                  title={o.hint}
                  className={`rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                    active ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60'
                  }`}
                >
                  {o.label}
                </button>
              );
            })}
          </div>

          <span className="ml-1 text-xs font-medium text-muted-foreground">Show</span>
          <div className="inline-flex rounded-lg border border-border bg-background p-0.5">
            {TOP_N_OPTIONS.map((o) => {
              const active = topN === o.key;
              return (
                <button
                  key={String(o.key)}
                  onClick={() => onTopNChange(o.key)}
                  className={`rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                    active ? 'bg-accent text-foreground' : 'text-muted-foreground hover:bg-accent/60'
                  }`}
                >
                  {o.label}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};

const SortToggle = ({
  sortKey, sortDesc, onChange,
}: {
  sortKey: AttainmentSortKey;
  sortDesc: boolean;
  onChange: (k: AttainmentSortKey, desc: boolean) => void;
}) => {
  const OPTIONS: { key: AttainmentSortKey; label: string }[] = [
    { key: 'coverage', label: 'Attainment' },
    { key: 'target',   label: 'Target' },
    { key: 'won',      label: 'Won' },
    { key: 'gap',      label: 'Gap' },
    { key: 'name',     label: 'Name' },
  ];
  return (
    <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <ArrowUpNarrowWide className="h-3 w-3" />
      <span>Sort:</span>
      <select
        value={sortKey}
        onChange={(e) => onChange(e.target.value as AttainmentSortKey, sortDesc)}
        className="h-6 rounded border border-input bg-background px-1.5 text-xs outline-none"
      >
        {OPTIONS.map((o) => (
          <option key={o.key} value={o.key}>{o.label}</option>
        ))}
      </select>
      <button
        onClick={() => onChange(sortKey, !sortDesc)}
        title={sortDesc ? 'Descending — click for ascending' : 'Ascending — click for descending'}
        className="rounded border border-input bg-background px-1.5 py-0.5 text-xs hover:bg-accent"
      >
        {sortDesc ? '↓' : '↑'}
      </button>
    </div>
  );
};

const AchievementStackChart = ({
  rows, currency, groupLabel, onRowClick,
}: {
  rows: BobAxisRow[];
  currency: string;
  groupLabel: string;
  onRowClick?: (row: BobAxisRow) => void;
}) => {
  if (rows.length === 0) {
    return (
      <div className="flex h-full flex-col rounded-xl border border-border bg-card p-4">
        <h3 className="text-sm font-semibold">Target vs achievement</h3>
        <p className="mt-2 text-xs text-muted-foreground">
          No rows match the current filter. Adjust filters to see the target-vs-position bars.
        </p>
      </div>
    );
  }
  const maxScale = Math.max(
    1,
    ...rows.map(r => Math.max(num(r.target), num(r.won) + num(r.forecast))),
  );
  const top = rows.slice(0, 8);
  return (
    <div className="flex h-full flex-col rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold flex items-center gap-1.5">
          <Target className="h-3.5 w-3.5 text-primary" />
          Target vs achievement
        </h3>
        <div className="flex items-center gap-3 text-xs text-muted-foreground">
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-success" /> Won</span>
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm bg-warning" /> Forecast</span>
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-sm border border-muted-foreground/60 bg-transparent" /> Target</span>
        </div>
      </div>
      <div className="space-y-2.5">
        {top.map((r, i) => {
          const t = num(r.target);
          const w = num(r.won);
          const f = num(r.forecast);
          const total = w + f;
          const cov = t > 0 ? (w / t) * 100 : 0;
          const pct = (v: number) => (v / maxScale) * 100;
          const targetPct = pct(t);
          return (
            <motion.div
              key={i}
              initial={{ opacity: 0, x: -6 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: i * 0.03 }}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
              role={onRowClick ? 'button' : undefined}
              title={onRowClick ? `View ${r.name}` : undefined}
              className={`grid grid-cols-[120px_1fr_60px] items-center gap-2 text-xs rounded-md -mx-1 px-1 py-0.5 ${
                onRowClick ? 'cursor-pointer transition-colors hover:bg-accent/50' : ''
              }`}
            >
              <div className="truncate font-medium" title={r.name}>{r.name}</div>
              <div className="relative h-4 rounded-full bg-accent/50">
                <div
                  className="absolute inset-y-0 left-0 flex overflow-hidden rounded-full"
                  style={{ width: `${Math.min(pct(w) + pct(f), 100)}%` }}
                >
                  <div className="h-4 bg-success"  style={{ width: `${total > 0 ? (w / total) * 100 : 0}%` }} />
                  <div className="h-4 bg-warning"  style={{ width: `${total > 0 ? (f / total) * 100 : 0}%` }} />
                </div>
                {t > 0 && (
                  <div
                    className="absolute top-0 h-4 w-0.5 bg-foreground/70"
                    style={{ left: `${Math.min(targetPct, 100)}%` }}
                    title={`Target: ${fmtMoneyShort(t, currency)}`}
                  />
                )}
              </div>
              <div className={`text-right text-xs ${cov >= 100 ? 'text-success' : cov >= 70 ? 'text-warning' : 'text-destructive'}`}>
                {t > 0 ? `${cov.toFixed(0)}%` : '—'}
              </div>
            </motion.div>
          );
        })}
      </div>
      {rows.length > top.length && (
        <p className="mt-3 text-xs text-muted-foreground">
          Showing top {top.length} of {rows.length} {groupLabel.toLowerCase()}s by current sort — refine via filter to change the set.
        </p>
      )}
    </div>
  );
};

const TopContributorsChart = ({
  rows, currency, groupLabel, onRowClick,
}: {
  rows: BobAxisRow[];
  currency: string;
  groupLabel: string;
  onRowClick?: (row: BobAxisRow) => void;
}) => {
  const sorted = useMemo(() => {
    const withTotals = rows.map(r => ({ r, total: num(r.won) + num(r.forecast) }));
    return withTotals.sort((a, b) => b.total - a.total).slice(0, 8);
  }, [rows]);

  if (sorted.length === 0 || sorted[0].total === 0) {
    return (
      <div className="flex h-full flex-col rounded-xl border border-border bg-card p-4">
        <h3 className="text-sm font-semibold">Top contributors</h3>
        <p className="mt-2 text-xs text-muted-foreground">
          No {groupLabel.toLowerCase()}s have contribution values to rank.
        </p>
      </div>
    );
  }

  const grandTotal = sorted.reduce((a, x) => a + x.total, 0);
  const max = sorted[0].total;
  let running = 0;

  return (
    <div className="flex h-full flex-col rounded-xl border border-border bg-card p-4 shadow-card">
      <h3 className="mb-3 text-sm font-semibold flex items-center gap-1.5">
        <Trophy className="h-3.5 w-3.5 text-warning" />
        Top contributors · Won + Forecast
      </h3>
      <div className="space-y-1.5">
        {sorted.map((x, i) => {
          running += x.total;
          const share = grandTotal > 0 ? (x.total / grandTotal) * 100 : 0;
          const cumShare = grandTotal > 0 ? (running / grandTotal) * 100 : 0;
          const barPct = (x.total / max) * 100;
          return (
            <motion.div
              key={i}
              initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: i * 0.03 }}
              onClick={onRowClick ? () => onRowClick(x.r) : undefined}
              role={onRowClick ? 'button' : undefined}
              title={onRowClick ? `View ${x.r.name}` : undefined}
              className={`grid grid-cols-[24px_120px_1fr_60px_50px] items-center gap-2 text-xs rounded-md -mx-1 px-1 py-0.5 ${
                onRowClick ? 'cursor-pointer transition-colors hover:bg-accent/50' : ''
              }`}
            >
              <div className="text-xs text-muted-foreground">#{i + 1}</div>
              <div className="truncate font-medium" title={x.r.name}>{x.r.name}</div>
              <div className="relative h-3 rounded-full bg-accent/50">
                <div className="h-3 rounded-full bg-primary/70" style={{ width: `${barPct}%` }} />
              </div>
              <div className="text-right text-xs tabular-nums">{fmtMoneyShort(x.total, currency)}</div>
              <div className="text-right text-xs tabular-nums text-muted-foreground">
                {share.toFixed(1)}%
                <span className="ml-1 opacity-60">/ Σ {cumShare.toFixed(0)}%</span>
              </div>
            </motion.div>
          );
        })}
      </div>
    </div>
  );
};

const CoverageDistributionCard = ({
  rows, onSelectBand,
}: {
  rows: BobAxisRow[];
  onSelectBand?: (band: AttainmentCoverageBand) => void;
}) => {
  const stats = useMemo(() => {
    let under = 0, ontrack = 0, over = 0, untargeted = 0;
    for (const r of rows) {
      const t = num(r.target);
      if (t === 0) { untargeted++; continue; }
      const cov = attainmentOf(r);
      if (cov < 70) under++;
      else if (cov <= 100) ontrack++;
      else over++;
    }
    return { under, ontrack, over, untargeted, total: rows.length };
  }, [rows]);

  const bar = (label: string, count: number, colorClass: string, hint: string, band?: AttainmentCoverageBand) => {
    const pct = stats.total > 0 ? (count / stats.total) * 100 : 0;
    const clickable = !!(onSelectBand && band && count > 0);
    return (
      <div
        onClick={clickable ? () => onSelectBand!(band!) : undefined}
        role={clickable ? 'button' : undefined}
        title={clickable ? `Filter to ${label.toLowerCase()}` : hint}
        className={`grid grid-cols-[110px_1fr_44px] items-center gap-2 text-xs rounded-md -mx-1 px-1 py-1 ${
          clickable ? 'cursor-pointer transition-colors hover:bg-accent/50' : ''
        }`}
      >
        <div className="text-muted-foreground">{label}</div>
        <div className="relative h-3 rounded-full bg-accent/50">
          <div className={`h-3 rounded-full ${colorClass}`} style={{ width: `${pct}%` }} />
        </div>
        <div className="text-right text-xs tabular-nums">
          <span className="font-semibold">{count}</span>
          <span className="ml-1 text-muted-foreground">{pct.toFixed(0)}%</span>
        </div>
      </div>
    );
  };

  return (
    <div className="flex h-full flex-col rounded-xl border border-border bg-card p-4 shadow-card">
      <h3 className="mb-3 text-sm font-semibold flex items-center gap-1.5">
        <BarChart3 className="h-3.5 w-3.5 text-info" />
        Attainment distribution
      </h3>
      {stats.total === 0 ? (
        <p className="text-xs text-muted-foreground">No rows match the current filter.</p>
      ) : (
        <div className="flex-1 space-y-2">
          {bar('Under-covered',   stats.under,      'bg-destructive', 'Total position < 70% of target — needs pipeline', 'under')}
          {bar('On-track',        stats.ontrack,    'bg-success',     'Position 70–100% of target — healthy', 'ontrack')}
          {bar('Over-covered',    stats.over,       'bg-info',        'Position > 100% of target — safety margin', 'over')}
          {bar('Untargeted',      stats.untargeted, 'bg-muted-foreground/40', 'No target set — activity is unmeasured')}
        </div>
      )}
      <div className="mt-3 flex items-center justify-between border-t border-border/60 pt-2 text-xs text-muted-foreground">
        <span>Total groups</span>
        <span className="font-semibold text-foreground">{stats.total}</span>
      </div>
      <div className="mt-1 flex items-center justify-between text-xs text-muted-foreground">
        <span>Healthy share</span>
        <span className="font-semibold text-success">
          {stats.total > 0
            ? `${(((stats.ontrack + stats.over) / stats.total) * 100).toFixed(0)}%`
            : '—'}
        </span>
      </div>
    </div>
  );
};

type KpiTone = 'primary' | 'info' | 'warning' | 'success' | 'destructive';
const TONE_WRAP: Record<KpiTone, string> = {
  primary:     'dark:from-primary/15 dark:to-primary/5 border-primary/20',
  info:        'dark:from-info/15 dark:to-info/5 border-info/20',
  warning:     'dark:from-warning/15 dark:to-warning/5 border-warning/20',
  success:     'dark:from-success/15 dark:to-success/5 border-success/20',
  destructive: 'dark:from-destructive/15 dark:to-destructive/5 border-destructive/20',
};
const TONE_ICON: Record<KpiTone, string> = {
  primary:     'text-primary',
  info:        'text-info',
  warning:     'text-warning',
  success:     'text-success',
  destructive: 'text-destructive',
};

const KpiCard = ({
  label,
  value,
  icon: Icon,
  tone,
  sub,
  badge,
  delay,
  href,
  info,
}: {
  label: string;
  value: string;
  icon: React.ComponentType<{ className?: string }>;
  tone: KpiTone;
  sub: string;
  badge?: string;
  delay: number;
  href?: string;
  info?: React.ReactNode;
}) => {
  const card = (
  <motion.div
    initial={{ opacity: 0, y: 20 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ delay }}
    className={`group relative h-full overflow-hidden rounded-xl border bg-card dark:bg-gradient-to-br p-4 transition-colors ${TONE_WRAP[tone]} ${
      href ? 'hover:border-primary/40' : ''
    }`}
  >
    <div className="mb-2 flex items-center justify-between">
      <Icon className={`h-5 w-5 ${TONE_ICON[tone]}`} />
      {badge && (
        <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
          {badge}
        </span>
      )}
    </div>
    <p className="text-lg font-bold leading-tight tabular-nums break-words">{value}</p>
    <p className={`flex items-center gap-1 text-xs font-semibold ${TONE_ICON[tone]}`}>
      {label}
      {info && <InfoHint>{info}</InfoHint>}
    </p>
    <p className="mt-1 text-xs text-muted-foreground">{sub}</p>
    <div className="pointer-events-none absolute right-1.5 bottom-1.5 opacity-[0.10] transition-opacity group-hover:opacity-[0.18]">
      <Icon className="h-9 w-9" />
    </div>
    {href && (
      <ArrowUpRight className="absolute right-2 top-2 h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
    )}
  </motion.div>
  );
  return href ? (
    <Link to={href} className="block h-full" aria-label={`${label} — open details`}>
      {card}
    </Link>
  ) : (
    card
  );
};

type ChartPreset = {
  id: string;
  label: string;
  resolve: (fy: number, todayMonth: number, isCurrentFy: boolean) => [number, number];
};
const CHART_PRESETS: ChartPreset[] = [
  { id: 'full',  label: 'Full year', resolve: () => [1, 12] },
  { id: 'ytd',   label: 'YTD',
    resolve: (_fy, todayMonth, isCurrent) => isCurrent ? [1, todayMonth] : [1, 12] },
  { id: 'q1',    label: 'Q1', resolve: () => [1, 3] },
  { id: 'q2',    label: 'Q2', resolve: () => [4, 6] },
  { id: 'q3',    label: 'Q3', resolve: () => [7, 9] },
  { id: 'q4',    label: 'Q4', resolve: () => [10, 12] },
  { id: 'h1',    label: 'H1', resolve: () => [1, 6] },
  { id: 'h2',    label: 'H2', resolve: () => [7, 12] },
];

const RunrateChart = ({
  points,
  currency,
  fiscalYear,
  regionLabel = null,
  tableFiltersActive = false,
}: {
  points: MonthlyRunratePoint[];
  currency: string;
  fiscalYear: number;
  regionLabel?: string | null;
  tableFiltersActive?: boolean;
}) => {
  const wonByMonth: Map<string, number> = new Map(
    points.map((p) => [p.month, num(p.won)]),
  );
  const monthLabels = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const allMonths = Array.from({ length: 12 }, (_, i) => {
    const key = `${fiscalYear}-${String(i + 1).padStart(2, '0')}`;
    return { key, label: monthLabels[i], won: wonByMonth.get(key) ?? 0, monthIdx: i + 1 };
  });
  const totalWon = allMonths.reduce((s, m) => s + m.won, 0);

  const today = new Date();
  const isCurrentFy = today.getFullYear() === fiscalYear;
  const defaultFrom = `${fiscalYear}-01`;
  const defaultTo = `${fiscalYear}-12`;
  const [fromMonth, setFromMonth] = useState(defaultFrom);
  const [toMonth, setToMonth] = useState(defaultTo);
  useEffect(() => {
    setFromMonth(`${fiscalYear}-01`);
    setToMonth(`${fiscalYear}-12`);
  }, [fiscalYear]);

  const parseMonth = (s: string): number => {
    const [y, m] = s.split('-').map(Number);
    if (y !== fiscalYear) return s === defaultFrom ? 1 : 12;
    return Math.min(Math.max(m || 1, 1), 12);
  };
  const fromIdx = parseMonth(fromMonth);
  const toIdx = parseMonth(toMonth);
  const [lo, hi] = fromIdx <= toIdx ? [fromIdx, toIdx] : [toIdx, fromIdx];
  const filteredMonths = allMonths.filter((m) => m.monthIdx >= lo && m.monthIdx <= hi);
  const filteredTotal = filteredMonths.reduce((s, m) => s + m.won, 0);

  const applyPreset = (preset: ChartPreset) => {
    const [a, b] = preset.resolve(fiscalYear, today.getMonth() + 1, isCurrentFy);
    setFromMonth(`${fiscalYear}-${String(a).padStart(2, '0')}`);
    setToMonth(`${fiscalYear}-${String(b).padStart(2, '0')}`);
  };
  const isFullYear = lo === 1 && hi === 12;
  const activePresetId = (() => {
    for (const p of CHART_PRESETS) {
      const [a, b] = p.resolve(fiscalYear, today.getMonth() + 1, isCurrentFy);
      if (a === lo && b === hi) return p.id;
    }
    return null;
  })();

  if (totalWon === 0) {
    return (
      <EmptyStateCard
        title={`No bookings for FY ${fiscalYear} yet`}
        message="Closed-Won opportunities will populate monthly bookings as they land."
      />
    );
  }

  const max = Math.max(...filteredMonths.map((m) => m.won), 1);
  const PLOT_HEIGHT_PX = 128;
  const BAR_FLOOR_PX = 4;

  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="mb-3 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold">
            Bookings by month
            <InfoHint>Sum of Total Contract Value for opportunities Closed-Won, grouped by the month they closed — firm bookings only, never weighted or provisional.</InfoHint>
          </h3>
          <p className="text-xs text-muted-foreground">
            Monthly Closed-Won Total Contract Value · FY {fiscalYear}
            {regionLabel ? ` · ${regionLabel}` : ''} · {currency}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            {isFullYear
              ? `Full year · ${fmtMoney(filteredTotal, currency)} total`
              : `${monthLabels[lo - 1]}–${monthLabels[hi - 1]} ${fiscalYear} · ${fmtMoney(filteredTotal, currency)} in range`}
          </p>
          {tableFiltersActive && (
            <p className="mt-1 text-xs text-warning">
              The table's search / attainment / Top-N filters do not narrow this
              chart — these bars are the whole fiscal year.
            </p>
          )}
        </div>
        <BarChart3 className="h-4 w-4 text-muted-foreground sm:ml-auto" />
      </div>

      <div className="mb-4 flex flex-col gap-2 rounded-lg border border-border bg-background/40 p-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-1">
          {CHART_PRESETS.map((p) => {
            const active = activePresetId === p.id;
            const disabled = p.id === 'ytd' && !isCurrentFy;
            return (
              <button
                key={p.id}
                type="button"
                onClick={() => applyPreset(p)}
                disabled={disabled}
                title={disabled ? 'YTD applies only to the current fiscal year' : undefined}
                className={`rounded-md border px-2 py-0.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
                  active
                    ? 'border-primary bg-primary/15 text-primary'
                    : 'border-border bg-card hover:bg-accent'
                }`}
              >
                {p.label}
              </button>
            );
          })}
        </div>
        <div className="flex items-center gap-2">
          <label className="text-xs text-muted-foreground" htmlFor="bob-rr-from">From</label>
          <input
            id="bob-rr-from"
            type="month"
            value={fromMonth}
            min={`${fiscalYear}-01`}
            max={`${fiscalYear}-12`}
            onChange={(e) => setFromMonth(e.target.value || defaultFrom)}
            className="rounded-md border border-border bg-background px-1.5 py-0.5 text-xs"
          />
          <label className="text-xs text-muted-foreground" htmlFor="bob-rr-to">To</label>
          <input
            id="bob-rr-to"
            type="month"
            value={toMonth}
            min={`${fiscalYear}-01`}
            max={`${fiscalYear}-12`}
            onChange={(e) => setToMonth(e.target.value || defaultTo)}
            className="rounded-md border border-border bg-background px-1.5 py-0.5 text-xs"
          />
          {!isFullYear && (
            <button
              type="button"
              onClick={() => { setFromMonth(defaultFrom); setToMonth(defaultTo); }}
              title="Reset to full fiscal year"
              className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-1.5 py-0.5 text-xs font-medium hover:bg-accent"
            >
              <RotateCcw className="h-3 w-3" /> Reset
            </button>
          )}
        </div>
      </div>

      <div className="flex items-end gap-2" style={{ height: `${PLOT_HEIGHT_PX + 36}px` }}>
        {filteredMonths.length === 0 ? (
          <p className="m-auto text-xs italic text-muted-foreground">
            No months in the selected range.
          </p>
        ) : (
          filteredMonths.map((m) => {
            const ratio = m.won / max;
            const barPx = m.won > 0
              ? Math.max(Math.round(ratio * PLOT_HEIGHT_PX), BAR_FLOOR_PX)
              : 0;
            const isEmpty = m.won === 0;
            return (
              <div
                key={m.key}
                className="group flex flex-1 flex-col items-center justify-end gap-1"
                title={isEmpty
                  ? `${m.label} ${fiscalYear}: no closed-won`
                  : `${m.label} ${fiscalYear}: ${fmtMoney(m.won, currency)}`
                }
              >
                <span className={`text-xs tabular-nums ${isEmpty ? 'text-transparent' : 'text-foreground'}`}>
                  {isEmpty ? '·' : fmtMoneyShort(m.won, currency)}
                </span>
                <div
                  className={`w-full rounded-t transition-all ${
                    isEmpty
                      ? 'border border-dashed border-border bg-transparent'
                      : 'bg-primary/70 group-hover:bg-primary'
                  }`}
                  style={{ height: `${barPx}px`, minHeight: isEmpty ? '4px' : undefined }}
                />
                <span className={`text-xs ${isEmpty ? 'text-muted-foreground/50' : 'text-muted-foreground'}`}>
                  {m.label}
                </span>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};

const SalespersonTab = ({
  rows,
  currency,
  target,
}: {
  rows: BobAxisRow[];
  currency: string;
  target: number;
}) => {
  return (
    <Tabs defaultValue="cockpit" className="w-full">
      <TabsList>
        <TabsTrigger value="cockpit">Target / Forecast / Won / Gap</TabsTrigger>
        <TabsTrigger value="leaderboard">Performance leaderboard</TabsTrigger>
      </TabsList>
      <TabsContent value="cockpit" className="mt-3">
        <AxisTable
          rows={rows}
          currency={currency}
          axisHeader="Salesperson"
          idKey="salesperson_user_id"
          showPresalesPair
        />
        {target === 0 && rows.length > 0 && (
          <p className="mt-2 text-xs text-muted-foreground">
            Salespeople are listed because they have won business or pipeline; no targets
            have been set for this FY yet. Use &quot;Set Targets&quot; to capture quotas
            (FR-T-02).
          </p>
        )}
      </TabsContent>
      <TabsContent value="leaderboard" className="mt-3">
        <PersonLeaderboardPanel fiscalYear={currentFY} />
      </TabsContent>
    </Tabs>
  );
};

export const AxisTable = ({
  rows,
  currency,
  axisHeader,
  idKey,
  showPresalesPair = false,
  onRowClick,
  bare = false,
}: {
  rows: BobAxisRow[];
  currency: string;
  axisHeader: string;
  idKey: 'salesperson_user_id' | 'service_offering_id' | 'region_id';
  showPresalesPair?: boolean;
  onRowClick?: (row: BobAxisRow) => void;
  bare?: boolean;
}) => {
  if (rows.length === 0) {
    return bare ? (
      <p className="px-4 py-8 text-center text-sm text-muted-foreground">
        {`No ${axisHeader.toLowerCase()} matches the current filters.`}
      </p>
    ) : (
      <EmptyStateCard
        title={`No ${axisHeader.toLowerCase()} data yet`}
        message={`No targets, won business, or pipeline are visible for any ${axisHeader.toLowerCase()} in this fiscal year.`}
      />
    );
  }
  return (
    <div className={bare ? '' : 'overflow-hidden rounded-xl border border-border bg-card shadow-card'}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border bg-accent/30 text-left text-xs font-medium text-muted-foreground">
              <th className="px-4 py-2.5">{axisHeader}</th>
              {showPresalesPair && (
                <th className="px-4 py-2.5">Pre-sales pair</th>
              )}
              <th className="px-4 py-2.5 text-right">Target</th>
                            <th className="px-4 py-2.5 text-right">Forecast</th>
              <th className="px-4 py-2.5 text-right">Won</th>
              <th className="px-4 py-2.5 text-right">Gap</th>
              <th className="px-4 py-2.5">Attainment</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => {
              const t = num(row.target);
              const f = num(row.forecast);
              const w = num(row.won);
              const g = num(row.gap);
              const cov = t > 0 ? Math.min((w / t) * 100, 150) : 0;
              return (
                <motion.tr
                  key={row[idKey] ?? i}
                  initial={{ opacity: 0, y: 5 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: i * 0.03 }}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  title={onRowClick ? `View ${row.name}` : undefined}
                  className={`border-b border-border/50 last:border-0 transition-colors ${
                    onRowClick ? 'cursor-pointer hover:bg-accent/40' : 'hover:bg-accent/20'
                  }`}
                >
                  <td className="px-4 py-2.5 font-medium">
                    {onRowClick && row.salesperson_user_id
                      ? <span className="hover:text-primary transition-colors">{row.name}</span>
                      : row.name}
                  </td>
                  {showPresalesPair && (
                    <td className="px-4 py-2.5 text-xs text-muted-foreground">
                      {row.pre_sales_pair_name ?? <span className="opacity-50">—</span>}
                    </td>
                  )}
                  <td className="px-4 py-2.5 text-right">{fmtMoneyShort(t, currency)}</td>
                                    <td className="px-4 py-2.5 text-right text-warning">{fmtMoneyShort(f, currency)}</td>
                  <td className="px-4 py-2.5 text-right text-success">{fmtMoneyShort(w, currency)}</td>
                  <td
                    className={`px-4 py-2.5 text-right ${
                      g > 0 ? 'text-destructive' : 'text-success'
                    }`}
                  >
                    {fmtMoneyShort(Math.abs(g), currency)}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex items-center gap-2">
                      <div className="h-2 w-24 overflow-hidden rounded-full bg-accent">
                        <div
                          className={`h-full ${
                            cov >= 100 ? 'bg-success' : 'bg-warning'
                          }`}
                          style={{ width: `${Math.min(cov, 100)}%` }}
                        />
                      </div>
                      <span className="text-xs text-muted-foreground">
                        {t > 0 ? `${cov.toFixed(0)}%` : '—'}
                      </span>
                    </div>
                  </td>
                </motion.tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};

type LeaderboardRow = {
  id: string;
  name: string;
  region: string | null;
  revenue: string;
  closed_won_count: number;
  closed_lost_count: number;
  win_rate: number;
  avatar?: string;
};

type LeaderboardPayload = {
  leaderboard?: LeaderboardRow[];
  fiscal_year?: number;
};

const PersonLeaderboardPanel = ({ fiscalYear }: { fiscalYear: number }) => {
  const state = useRemoteData<LeaderboardPayload>(
    ['reports', 'leaderboard'],
    async () => (await ReportsApi.leaderboard()) as LeaderboardPayload,
    { isEmpty: (d) => !d?.leaderboard || d.leaderboard.length === 0 },
  );
  const [selected, setSelected] = useState<LeaderboardRow | null>(null);
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No closed deals yet"
      emptyMessage="No Closed-Won or Closed-Lost opportunities are tagged to a salesperson for the current FY. Once deals close, this leaderboard will rank reps by Won Total Contract Value."
    >
      {(payload) => {
        const rows = payload.leaderboard ?? [];
        const maxRevenue = Math.max(...rows.map((r) => num(r.revenue)), 1);
        return (
          <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {rows.map((member, i) => {
              const revenue = num(member.revenue);
              const pctOfTop = (revenue / maxRevenue) * 100;
              return (
                <motion.button
                  type="button"
                  key={member.id}
                  onClick={() => setSelected(member)}
                  initial={{ opacity: 0, scale: 0.95 }}
                  animate={{ opacity: 1, scale: 1 }}
                  transition={{ delay: i * 0.05 }}
                  className="group text-left rounded-xl border border-border bg-card p-5 shadow-card hover:border-primary/40 hover:shadow-glow hover:-translate-y-0.5 transition-all cursor-pointer"
                  title={`View ${member.name}'s full breakdown`}
                >
                  <div className="flex items-center gap-3 mb-4">
                    <div className="flex h-10 w-10 items-center justify-center rounded-full gradient-primary text-sm font-bold text-primary-foreground">
                      {member.avatar?.trim() || member.name.slice(0, 2).toUpperCase()}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="font-semibold truncate group-hover:text-primary transition-colors">{member.name}</p>
                      <p className="text-xs text-muted-foreground truncate">
                        {member.region ?? 'No region'}
                      </p>
                    </div>
                    <ExternalLink className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100 transition-opacity" />
                  </div>
                  <div className="grid grid-cols-3 gap-2 mb-4">
                    <div className="text-center rounded-lg bg-card dark:bg-success/5 border border-border p-2">
                      <p className="text-xs text-muted-foreground">Won Total Contract Value</p>
                      <p className="text-sm font-bold text-success">
                        {formatCurrency(revenue)}
                      </p>
                    </div>
                    <div className="text-center rounded-lg bg-card dark:bg-accent/50 border border-border p-2">
                      <p className="text-xs text-muted-foreground">Wins</p>
                      <p className="text-sm font-bold">{member.closed_won_count}</p>
                    </div>
                    <div className="text-center rounded-lg bg-card dark:bg-primary/5 border border-border p-2">
                      <p className="text-xs text-muted-foreground">Win Rate</p>
                      <p className="text-sm font-bold text-primary">
                        {member.win_rate}%
                      </p>
                    </div>
                  </div>
                  <div>
                    <div className="flex items-center justify-between mb-1">
                      <span className="text-xs text-muted-foreground">
                        Share of top performer
                      </span>
                      <span className="text-xs font-bold text-muted-foreground">
                        {pctOfTop.toFixed(0)}%
                      </span>
                    </div>
                    <div className="h-2 rounded-full bg-accent overflow-hidden">
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${Math.min(pctOfTop, 100)}%` }}
                        transition={{ duration: 0.8 }}
                        className="h-full rounded-full gradient-primary"
                      />
                    </div>
                  </div>
                </motion.button>
              );
            })}
          </div>
          {selected && (
            <RepDetailDrawer
              member={selected}
              fiscalYear={fiscalYear}
              onClose={() => setSelected(null)}
            />
          )}
          </>
        );
      }}
    </RemoteBoundary>
  );
};

type RepDrawerMember = {
  id: string;
  name: string;
  region?: string | null;
  revenue?: string | number | null;
  closed_won_count?: number;
  closed_lost_count?: number;
  win_rate?: number;
  avatar?: string;
  target?: string;
  won?: string;
  won_provisional?: string;
  gap?: string;
  forecast?: string;
  currency?: string;
};

const RepDetailDrawer = ({
  member,
  fiscalYear,
  onClose,
}: {
  member: RepDrawerMember;
  fiscalYear: number;
  onClose: () => void;
}) => {
  const targetsState = useRemoteData<RemoteRecord[]>(
    ['bob-rep-targets', member.id, fiscalYear],
    async () =>
      (await TargetsApi.list({
        fiscal_year: fiscalYear,
        salesperson_user_id: member.id,
      })) as RemoteRecord[],
  );

  const oppsState = useRemoteData(
    ['bob-rep-opps', member.id],
    async () => {
      const raw = await OpportunitiesApi.list({
        page_size: 200,
        owner_user_id: member.id,
      });
      return unwrapList(raw, toOpportunity);
    },
  );

  const cur = member.currency ?? 'USD';
  const opps =
    oppsState.status === 'ok' || oppsState.status === 'partial' ? oppsState.data : [];
  const wonDeals = opps
    .filter((o) => o.stage === 'closed_won' && !o.wonProvisional)
    .sort((a, b) => b.value - a.value);
  const provisionalDeals = opps
    .filter((o) => o.stage === 'closed_won' && o.wonProvisional)
    .sort((a, b) => b.value - a.value);
  const openDeals = opps
    .filter((o) => o.stage !== 'closed_won' && o.stage !== 'closed_lost')
    .sort((a, b) => b.value - a.value);
  const lostCount = opps.filter((o) => o.stage === 'closed_lost').length;

  const wonTcv =
    member.won != null ? num(member.won)
    : member.revenue != null ? num(member.revenue)
    : wonDeals.reduce((s, o) => s + o.value, 0);
  const wins = member.closed_won_count ?? wonDeals.length;
  const losses = member.closed_lost_count ?? lostCount;
  const winRate = member.win_rate ?? (wins + losses > 0 ? Math.round((1000 * wins) / (wins + losses)) / 10 : 0);

  const targetRows =
    targetsState.status === 'ok' || targetsState.status === 'partial'
      ? targetsState.data
      : [];
  const annualTargetRows = targetRows.filter((t) => t.quarter == null);
  const targetTotal =
    member.target != null
      ? num(member.target)
      : annualTargetRows.reduce((s, t) => s + Number(t.target_amount ?? 0), 0);
  const attainment = targetTotal > 0 ? (wonTcv / targetTotal) * 100 : null;
  const gap =
    member.gap != null ? num(member.gap) : Math.max(targetTotal - wonTcv, 0);
  const overTarget = targetTotal > 0 && wonTcv >= targetTotal;

  const kpis: { label: string; value: string; tone: string; icon: typeof Trophy; info: string }[] = [
    { label: 'Won TCV (firm)', value: fmtMoney(wonTcv, cur), tone: 'text-success', icon: Trophy,
      info: "Sum of deal value for this rep's opportunities Closed-Won this fiscal year — firm bookings only." },
    { label: 'Wins', value: String(wins), tone: 'text-foreground', icon: CheckCircle2,
      info: "Count of this rep's opportunities Closed-Won this fiscal year." },
    { label: 'Win Rate', value: `${winRate}%`, tone: 'text-primary', icon: TrendingUp,
      info: 'Wins ÷ (Wins + Losses) × 100 — decided deals only; still-open opportunities aren\'t counted on either side.' },
    { label: 'Annual Target', value: targetTotal > 0 ? fmtMoney(targetTotal, cur) : '—', tone: 'text-info', icon: Target,
      info: "This rep's annual target — from the cockpit's own row if provided, otherwise summed from their annual Manage Targets rows (quarterly breakdowns excluded so they're never double-counted)." },
    {
      label: overTarget ? 'Target Met' : 'Gap to Target',
      value: targetTotal > 0 ? fmtMoney(gap, cur) : '—',
      tone: overTarget ? 'text-success' : 'text-warning',
      icon: Flag,
      info: 'Target − Won TCV (firm), floored at 0. Uses the server-computed gap when the cockpit provides one, so it can never disagree in sign with the cockpit\'s own axis.',
    },
    {
      label: member.forecast != null ? 'Weighted Pipeline' : 'Open Pipeline',
      value: fmtMoney(
        member.forecast != null
          ? num(member.forecast)
          : openDeals.reduce((s, o) => s + o.value, 0),
        cur,
      ),
      tone: 'text-info',
      icon: DollarSign,
      info: member.forecast != null
        ? "Sum of (deal value × win probability) across this rep's OPEN opportunities — probability-weighted."
        : "Raw sum of this rep's open deal values (no weighted figure from the cockpit for this rep, so this is labeled 'Open Pipeline' rather than implying it's weighted).",
    },
  ];

  return (
    <Sheet open onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent
        side="right"
        aria-label={`${member.name} performance detail`}
        className="w-full sm:w-[80vw] md:w-[60vw] lg:w-[48vw] sm:max-w-[760px] gap-0 border-border bg-card p-0 shadow-2xl overflow-hidden"
      >
        <div className="flex h-full flex-col">
          <div className="flex items-start justify-between gap-3 border-b border-border p-6">
            <div className="flex items-center gap-3 min-w-0">
              <div className="flex h-12 w-12 items-center justify-center rounded-full gradient-primary text-base font-bold text-primary-foreground">
                {member.avatar?.trim() || member.name.slice(0, 2).toUpperCase()}
              </div>
              <div className="min-w-0">
                <SheetTitle className="text-lg font-bold truncate">{member.name}</SheetTitle>
                <p className="flex items-center gap-1 text-sm text-muted-foreground">
                  <MapPin className="h-3.5 w-3.5" /> {member.region ?? 'No region'}
                  <span className="text-border">·</span>
                  {wins}W / {losses}L · FY {fiscalYear}
                </p>
              </div>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-6 space-y-6">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {kpis.map((k) => (
                <div key={k.label} className="rounded-xl border-2 border-foreground/15 dark:border-border bg-card p-3 shadow-md">
                  <div className={`mb-1.5 inline-flex rounded-lg bg-card dark:bg-accent/40 border border-border p-1.5 ${k.tone}`}>
                    <k.icon className="h-3.5 w-3.5" />
                  </div>
                  <p className="text-base font-bold tabular-nums leading-tight">{k.value}</p>
                  <p className="flex items-center gap-1 text-xs uppercase tracking-wide text-muted-foreground">
                    {k.label} <InfoHint>{k.info}</InfoHint>
                  </p>
                </div>
              ))}
            </div>

            {attainment !== null && (
              <div className="rounded-xl border border-border bg-card p-4">
                <div className="mb-1.5 flex items-center justify-between text-xs">
                  <span className="text-muted-foreground">Attainment (Won / Target)</span>
                  <span className={`font-bold tabular-nums ${attainment >= 100 ? 'text-success' : attainment >= 50 ? 'text-primary' : 'text-warning'}`}>
                    {attainment.toFixed(0)}%
                  </span>
                </div>
                <div className="h-2.5 overflow-hidden rounded-full bg-accent/40">
                  <motion.div
                    initial={{ width: 0 }}
                    animate={{ width: `${Math.min(attainment, 100)}%` }}
                    transition={{ duration: 0.7 }}
                    className={`h-full rounded-full ${attainment >= 100 ? 'bg-success' : attainment >= 50 ? 'bg-primary' : 'bg-warning'}`}
                  />
                </div>
              </div>
            )}

            <section>
              <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <Target className="h-3 w-3 text-info" /> Targets · FY {fiscalYear}
              </p>
              {targetRows.length === 0 ? (
                <p className="rounded-lg border border-dashed border-border p-3 text-xs text-muted-foreground">
                  No targets set for this rep. Use Set Targets to add one.
                </p>
              ) : (
                <div className="space-y-1.5">
                  {targetRows.map((t) => (
                    <div key={String(t.id)} className="flex items-center justify-between rounded-lg border border-border bg-card px-3 py-2 text-xs">
                      <span className="flex items-center gap-2">
                        <span className="rounded-full border border-border px-1.5 py-0.5 text-xs font-medium text-muted-foreground">
                          {t.quarter == null ? 'Annual' : `Q${t.quarter}`}
                        </span>
                        <span className="text-muted-foreground">v{String(t.version)}{t.version_label ? ` · ${t.version_label}` : ''}</span>
                      </span>
                      <span className="font-semibold tabular-nums">{formatCurrency(Number(t.target_amount ?? 0))}</span>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section>
              <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <Trophy className="h-3 w-3 text-success" /> Won Deals ({wonDeals.length})
              </p>
              <RepDealList deals={wonDeals} emptyLabel="No won deals yet." />
            </section>

            {provisionalDeals.length > 0 && (
              <section>
                <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                  <Flag className="h-3 w-3 text-warning" /> Provisional Wins ({provisionalDeals.length}) — not booked
                </p>
                <RepDealList deals={provisionalDeals} emptyLabel="" />
              </section>
            )}

            <section>
              <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <TrendingUp className="h-3 w-3 text-primary" /> Open Pipeline ({openDeals.length})
              </p>
              <RepDealList deals={openDeals} emptyLabel="No open opportunities." />
            </section>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
};

const RepDealList = ({
  deals,
  emptyLabel,
}: {
  deals: Array<{ id: string; name: string; company?: string; account?: string; value: number; stage: string; expectedClose?: string }>;
  emptyLabel: string;
}) => {
  if (deals.length === 0) {
    return (
      <p className="rounded-lg border border-dashed border-border p-3 text-xs text-muted-foreground">
        {emptyLabel}
      </p>
    );
  }
  return (
    <div className="space-y-1.5">
      {deals.slice(0, 12).map((o) => (
        <Link
          key={o.id}
          to={`/deals/${o.id}`}
          className="group flex items-center justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2 transition-colors hover:border-primary/40 hover:bg-accent/40"
        >
          <div className="min-w-0">
            <p className="truncate text-xs font-medium group-hover:text-primary transition-colors">{o.name}</p>
            <p className="truncate text-xs text-muted-foreground">
              {o.company || o.account || '—'}
              {o.expectedClose ? ` · ${formatDate(o.expectedClose)}` : ''}
            </p>
          </div>
          <span className="shrink-0 text-xs font-semibold tabular-nums">{formatCurrencyShort(o.value)}</span>
        </Link>
      ))}
      {deals.length > 12 && (
        <p className="px-1 text-xs text-muted-foreground">+{deals.length - 12} more…</p>
      )}
    </div>
  );
};

const tgtField =
  'h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none '
  + 'transition-colors hover:border-primary/40 focus:border-primary focus:ring-2 focus:ring-ring';
const tgtLabel = 'block text-xs font-medium text-foreground';
const tgtHint = 'text-xs text-muted-foreground';

const TargetSection = ({
  title, children,
}: { title: string; children: React.ReactNode }) => (
  <section className="rounded-lg border border-border bg-card p-4 shadow-sm">
    <h3 className="mb-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
      {title}
    </h3>
    <div className="space-y-3">{children}</div>
  </section>
);

export const SetTargetsDialog = ({ fiscalYear }: { fiscalYear: number }) => {
  const [open, setOpen] = useState(false);
  const [serviceOfferingId, setServiceOfferingId] = useState('');
  const [salespersonId, setSalespersonId] = useState('');
  const [cadence, setCadence] = useState<'annual' | 'quarterly'>('annual');
  const [quarter, setQuarter] = useState<number>(1);
  const [regionId, setRegionId] = useState('');
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState<Currency>('USD');
  const [versionLabel, setVersionLabel] = useState('');
  const [showNewOffering, setShowNewOffering] = useState(false);
  const { user } = useAuth();
  const qc = useQueryClient();

  const offerings = useRemoteData<RemoteRecord[]>(
    ['service-offerings'],
    async () => (await ServiceOfferings.list()) as RemoteRecord[],
    { isEmpty: (d) => !d || (d as unknown[]).length === 0 },
  );

  const regions = useRemoteData<RegionRow[]>(
    ['regions'],
    async () => (await Regions.list()) as RegionRow[],
    { isEmpty: (d) => !d || d.length === 0 },
  );

  type DirectoryRow = { id: string; name: string; role: string; email: string };
  const QUOTA_ROLES: ReadonlySet<string> = new Set([
    'sales_rep',
    'sales_manager',
  ]);
  const directory = useRemoteData<DirectoryRow[]>(
    ['users-directory', 'sales'],
    async () => {
      const rows = (await UsersApi.directory()) as UserDirectoryItem[];
      return rows
        .filter((u) => u.is_active && QUOTA_ROLES.has(u.role))
        .map((u) => ({
          id: u.id,
          name: u.full_name || `${u.first_name} ${u.last_name}`.trim(),
          role: u.role,
          email: u.email,
        }));
    },
    { isEmpty: (d) => !d || d.length === 0 },
  );

  const mutation = useMutation({
    mutationFn: async () => {
      const body: TargetUpsertBody = {
        fiscal_year: fiscalYear,
        quarter: cadence === 'quarterly' ? quarter : null,
        service_offering_id: serviceOfferingId,
        salesperson_user_id: salespersonId || null,
        region_id: regionId || null,
        target_amount: Number(amount),
        currency,
        version: 1,
        version_label: versionLabel || null,
      };
      return TargetsApi.upsert(body);
    },
    onSuccess: () => {
      sonnerToast.success('Target saved', { description: `${currency} ${amount} captured for FY ${fiscalYear}` +
          `${cadence === 'quarterly' ? ` (Q${quarter })` : ''}.`,
      });
      qc.invalidateQueries({ queryKey: ['reports', 'bob-cockpit'] });
      qc.invalidateQueries({ queryKey: ['targets'] });
      setOpen(false);
      setAmount('');
      setSalespersonId('');
      setRegionId('');
      setCadence('annual');
      setQuarter(1);
      setVersionLabel('');
    },
    onError: (err: unknown) => {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message)
          : 'Could not save the target.';
      sonnerToast.error('Save failed', { description: msg });
    },
  });

  const canSubmit =
    serviceOfferingId.length > 0 &&
    amount.length > 0 &&
    Number(amount) >= 0 &&
    !mutation.isPending;

  const offeringRows = (offerings.status === 'ok' || offerings.status === 'partial')
    ? (offerings.data as Array<{ id: string; name: string; code: string }>)
    : [];
  const directoryRows =
    directory.status === 'ok' || directory.status === 'partial'
      ? directory.data
      : [];
  const labelCounts = directoryRows.reduce<Record<string, number>>((acc, u) => {
    const key = `${u.name} — ${u.role}`;
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});
  const directoryLabel = (u: DirectoryRow) => {
    const base = `${u.name} — ${u.role.replace(/_/g, ' ')}`;
    return labelCounts[`${u.name} — ${u.role}`] > 1 ? `${base} · ${u.email}` : base;
  };
  const regionRows =
    regions.status === 'ok' || regions.status === 'partial' ? regions.data : [];

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" className="gap-1.5">
          <Settings2 className="h-3.5 w-3.5" /> Set Targets
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Set GTM Target — FY {fiscalYear}</DialogTitle>
          <DialogDescription>
            Capture the revenue ambition, apportioned per service offering and
            optionally per salesperson or region.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (canSubmit) mutation.mutate();
          }}
          className="space-y-5"
        >
          <TargetSection title="Period">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-lg border border-input bg-background p-0.5">
                {(['annual', 'quarterly'] as const).map((c) => {
                  const active = cadence === c;
                  return (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setCadence(c)}
                      className={`rounded-md px-3 py-1 text-xs font-medium capitalize transition-colors ${
                        active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                      }`}
                    >
                      {c}
                    </button>
                  );
                })}
              </div>
              {cadence === 'quarterly' && (
                <div className="inline-flex rounded-lg border border-input bg-background p-0.5">
                  {[1, 2, 3, 4].map((q) => {
                    const active = quarter === q;
                    return (
                      <button
                        key={q}
                        type="button"
                        onClick={() => setQuarter(q)}
                        className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
                          active ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                        }`}
                      >
                        Q{q}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
            <p className={tgtHint}>
              {cadence === 'annual'
                ? 'Spans the whole fiscal year.'
                : `Applies to Q${quarter} of FY ${fiscalYear}.`}
            </p>
          </div>
          </TargetSection>

          <TargetSection title="Applies to">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label className={tgtLabel} htmlFor="bob-sp">
                Salesperson
              </label>
              <select
                id="bob-sp"
                value={salespersonId}
                onChange={(e) => setSalespersonId(e.target.value)}
                className={tgtField}
                disabled={directory.status === 'loading'}
              >
                <option value="">Company-wide target</option>
                {directoryRows.map((u) => (
                  <option key={u.id} value={u.id}>
                    {directoryLabel(u)}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1.5">
              <label className={tgtLabel} htmlFor="bob-region">
                Region
              </label>
              <select
                id="bob-region"
                value={regionId}
                onChange={(e) => setRegionId(e.target.value)}
                className={tgtField}
                disabled={regions.status === 'loading'}
              >
                <option value="">— No region —</option>
                {regionRows.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} ({r.code})
                  </option>
                ))}
              </select>
            </div>
          </div>
          <p className={tgtHint}>
            Leave either empty to set the target at the wider level.
          </p>
          {directory.status === 'loading' && (
            <p className={tgtHint}>Loading directory…</p>
          )}
          {directory.status === 'empty' && (
            <p className={tgtHint}>
              No active sales reps or managers found in the directory.
              Targets can still be saved as company-wide.
            </p>
          )}
          {directory.status === 'down' && (
            <p className="text-xs text-destructive">
              Directory failed to load — only company-wide targets can be saved right now.
            </p>
          )}
          {regions.status === 'down' && (
            <p className="text-xs text-destructive">
              Regions failed to load — you can still save without a region.
            </p>
          )}
          </TargetSection>

          <TargetSection title="Offering">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <label className={tgtLabel} htmlFor="bob-svc">
                Service offering *
              </label>
              {canAddCatalogEntry(user?.role) && (
                <button
                  type="button"
                  onClick={() => setShowNewOffering(true)}
                  className="text-xs font-medium text-primary hover:underline"
                >
                  + New offering
                </button>
              )}
            </div>
            <select
              id="bob-svc"
              required
              value={serviceOfferingId}
              onChange={(e) => setServiceOfferingId(e.target.value)}
              className={tgtField}
            >
              <option value="">Select service offering…</option>
              {offeringRows.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name} ({o.code})
                </option>
              ))}
            </select>
            {offerings.status === 'empty' && !canAddCatalogEntry(user?.role) && (
              <p className={tgtHint}>
                No active service offerings — ask org admin to seed the catalog.
              </p>
            )}
            {offerings.status === 'empty' && canAddCatalogEntry(user?.role) && (
              <p className={tgtHint}>
                No active service offerings yet — add the first one with
                “+ New offering” above.
              </p>
            )}
          </div>
          </TargetSection>

          <TargetSection title="Amount">
          <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)] gap-3">
            <div className="space-y-1.5">
              <label className={tgtLabel} htmlFor="bob-amt">
                Target amount *
              </label>
              <input
                id="bob-amt"
                required
                type="number"
                min={0}
                step="1000"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                placeholder="0"
                className={`${tgtField} tabular-nums`}
              />
            </div>
            <div className="space-y-1.5">
              <label className={tgtLabel} htmlFor="bob-cur">
                Currency
              </label>
              <select
                id="bob-cur"
                value={currency}
                onChange={(e) => setCurrency(e.target.value as Currency)}
                className={tgtField}
              >
                {SUPPORTED_CURRENCIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className={tgtLabel} htmlFor="bob-label">
              Version label
            </label>
            <input
              id="bob-label"
              type="text"
              value={versionLabel}
              onChange={(e) => setVersionLabel(e.target.value)}
              placeholder="e.g. Oct GTM v1"
              className={tgtField}
            />
            <p className={tgtHint}>
              Optional — names this version when you re-plan the target later.
            </p>
          </div>
          </TargetSection>

          <DialogFooter className="border-t border-input pt-4">
            <Button
              type="button"
              variant="ghost"
              onClick={() => setOpen(false)}
              disabled={mutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={!canSubmit}>
              {mutation.isPending ? 'Saving…' : 'Save target'}
            </Button>
          </DialogFooter>
        </form>

        <CurrentTargetsList
          fiscalYear={fiscalYear}
          offerings={offeringRows}
          directory={directoryRows}
        />
      </DialogContent>

      <OfferingQuickCreateModal
        open={showNewOffering}
        onClose={() => setShowNewOffering(false)}
        onCreated={(off) => {
          void qc.invalidateQueries({ queryKey: ['service-offerings'] });
          void offerings.retry().finally(() => setServiceOfferingId(off.id));
        }}
      />
    </Dialog>
  );
};

type CurrentTargetRow = {
  id: string;
  fiscal_year: number;
  service_offering_id: string;
  salesperson_user_id: string | null;
  target_amount: string | number;
  currency: string;
  version: number;
  version_label: string | null;
};

const CurrentTargetsList = ({
  fiscalYear,
  offerings,
  directory,
}: {
  fiscalYear: number;
  offerings: Array<{ id: string; name: string; code: string }>;
  directory: Array<{ id: string; name: string; role: string }>;
}) => {
  const state = useRemoteData<CurrentTargetRow[]>(
    ['targets', fiscalYear],
    async () =>
      (await TargetsApi.list(fiscalYear)) as unknown as CurrentTargetRow[],
    { isEmpty: (d) => !d || d.length === 0 },
  );

  const soName = (id: string): string =>
    offerings.find((o) => o.id === id)?.name ?? 'Unknown offering';
  const spName = (id: string | null): string =>
    id ? (directory.find((u) => u.id === id)?.name ?? 'Unknown') : 'Company-wide';

  return (
    <div className="mt-6 border-t border-border pt-4">
      <h3 className="mb-2 text-sm font-semibold">Current FY {fiscalYear} targets</h3>
      <p className="mb-3 text-xs text-muted-foreground">
        Re-plan a target mid-year — the prior version is preserved for audit;
        the cockpit and quarterly report surface the latest. (FR-T-10)
      </p>
      <RemoteBoundary
        state={state}
        emptyTitle="No targets yet"
        emptyMessage="Use the form above to capture the first target."
      >
        {(rows) => (
          <div className="space-y-2">
            {rows.map((t) => (
              <CurrentTargetRowItem
                key={t.id}
                row={t}
                offeringName={soName(t.service_offering_id)}
                salespersonName={spName(t.salesperson_user_id)}
              />
            ))}
          </div>
        )}
      </RemoteBoundary>
    </div>
  );
};

const CurrentTargetRowItem = ({
  row,
  offeringName,
  salespersonName,
}: {
  row: CurrentTargetRow;
  offeringName: string;
  salespersonName: string;
}) => {
  const [editing, setEditing] = useState(false);
  const [newAmount, setNewAmount] = useState('');
  const [label, setLabel] = useState('');
  const qc = useQueryClient();

  const mutation = useMutation({
    mutationFn: async () =>
      TargetsApi.createNewVersion(row.id, Number(newAmount), label || undefined),
    onSuccess: () => {
      sonnerToast.success('Target re-planned', { description: `${row.currency} ${newAmount} captured as the new version.` });
      qc.invalidateQueries({ queryKey: ['reports', 'bob-cockpit'] });
      qc.invalidateQueries({ queryKey: ['targets'] });
      setEditing(false);
      setNewAmount('');
      setLabel('');
    },
    onError: (err: unknown) => {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message)
          : 'Could not re-plan the target.';
      sonnerToast.error('Re-plan failed', { description: msg });
    },
  });

  const canSubmit =
    newAmount.length > 0 && Number(newAmount) >= 0 && !mutation.isPending;
  const amountNum = num(row.target_amount);

  return (
    <div className="rounded-md border border-border bg-card/50 p-3 text-sm">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="truncate font-medium">{offeringName}</div>
          <div className="text-xs text-muted-foreground">
            {salespersonName} · {fmtMoney(amountNum, row.currency)} · v{row.version}
            {row.version_label ? ` (${row.version_label})` : ''}
          </div>
        </div>
        {!editing && (
          <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
            Re-plan
          </Button>
        )}
      </div>
      {editing && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (canSubmit) mutation.mutate();
          }}
          className="mt-3 space-y-3"
        >
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <label
                className="text-xs font-medium text-muted-foreground"
                htmlFor={`new-amt-${row.id}`}
              >
                New amount ({row.currency})
              </label>
              <input
                id={`new-amt-${row.id}`}
                required
                type="number"
                min={0}
                step="1000"
                value={newAmount}
                onChange={(e) => setNewAmount(e.target.value)}
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              />
            </div>
            <div className="space-y-1">
              <label
                className="text-xs font-medium text-muted-foreground"
                htmlFor={`new-lbl-${row.id}`}
              >
                Reason / label
              </label>
              <input
                id={`new-lbl-${row.id}`}
                type="text"
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="e.g. Mid-year re-forecast"
                className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setEditing(false);
                setNewAmount('');
                setLabel('');
              }}
              disabled={mutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={!canSubmit}>
              {mutation.isPending ? 'Saving…' : 'Save new version'}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
};

