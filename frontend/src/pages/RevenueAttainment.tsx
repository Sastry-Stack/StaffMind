/**
 * Revenue Attainment — Target vs Won vs Forecast vs Recognized vs Gap.
 *
 * Renamed from "Book of Business" (page rename, 2026-07-12): the PAGE is the
 * attainment lens; "Book of Business" remains the DOMAIN (the four ledgers,
 * RD §H / constitution). This page reads the Book-of-Business cockpit feed and
 * frames it as attainment.
 *
 * Naming boundary (deliberate, not half-done): page-identity + UI-state names
 * are "Attainment" (RevenueAttainment, AttainmentBody, AttainmentFilterBar,
 * AttainmentGroupBy/…). Anything that mirrors the backend FEED keeps `bob`,
 * because renaming it would desync the name from the wire: the endpoint
 * `/reports/bob-cockpit`, `BobCockpitPayload`/`BobAxisRow`, the fields
 * (`bob_total`, the `'bob'` column/sort key, `bob-*` DOM ids), and the
 * `['reports','bob-cockpit']` query key (shared with Forecasting's cache).
 * Rule of thumb: `bob` = the feed/field/ledger quantity; `Attainment` = this
 * page's concept. Do NOT rename the `bob` feed names.
 *
 * Spec: V&R §8.1, FR-T-01..FR-T-11, Table 9.
 *
 * Backend feed: GET /api/v1/reports/bob-cockpit
 *   — headline totals + per-salesperson / per-service-offering /
 *     per-region breakdowns, all scope-aware (Iron Rule 4).
 *
 * This page replaces the prior goal-rollup-driven layout (which was the
 * wrong concept — goal-rollup is per-aspiration-tag aggregation). All
 * fields here are live; there is zero `?? demoData` fallback.
 */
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

// ─── Backend payload shape (matches src/routers/reports.py bob_cockpit) ──────

type BobAxisRow = {
  salesperson_user_id?: string;
  service_offering_id?: string;
  region_id?: string;
  name: string;
  target: string;
  bob: string;
  forecast: string;
  won: string;
  // H-8 — verbal wins labeled apart, never inside "won".
  won_provisional?: string;
  gap: string;
  // Per-row currency (by-salesperson rows — a rep's numbers are in the
  // rep's selected-level currency, which can differ from the page's).
  currency?: string;
  // V&R Closure #2 (FR-T-03) — read-only shadow attribution for the
  // by-salesperson axis. Null/undefined for service-offering and region rows.
  pre_sales_pair_name?: string | null;
};

type MonthlyRunratePoint = { month: string; won: string };

type BobCockpitPayload = {
  fiscal_year: number;
  currency: string;
  // The fiscal window these figures were computed over, relayed from the
  // server so a drill-through lands on exactly the deals behind them and no
  // fiscal math is re-derived in the browser (rule 5). `period_end` is
  // EXCLUSIVE. Optional: an older cached payload carries neither, and the
  // href builder must then degrade to a windowless link, not a broken one.
  period_start?: string | null;
  period_end?: string | null;
  // NULL when the viewer is region-scoped and no target exists at their
  // scope: a company-wide plan cannot be divided by region (RD §F.2), so
  // the server sends an absence rather than a number of a different scope.
  target_total: string | null;
  bob_total: string;
  forecast_total: string;
  won_to_date_total: string;
  actuals_total: string;
  actuals_variance: string;
  actuals_attainment_pct: number | null;
  actuals_is_indicative: boolean;
  /** Why the plan figures are absent, in words. Null when they are present. */
  target_scope_note?: string | null;
  gap: string | null;
  // §I #11 — firm bookings ÷ target. Null when no target (honest absence).
  attainment_pct: number | null;
  // §I #8 — the REAL coverage: weighted pipeline ÷ remaining gap ("0.06").
  // Null when no target or target already met.
  coverage_x: string | null;
  // H-8 — the verbal (provisional) book, labeled apart from won.
  won_provisional_total: string;
  // §G.5 honesty — what the weighted pipeline actually rides on.
  forecast_basis: string;
  // True when any sum on the page used stale/mock FX rates.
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

// Decision-of-Record Step 1 (2026-07-12): the Delivery "BoB snapshot" number
// (bob_amount) has no defined metric contract — StaffMind cannot say whether it is
// contracted, delivered, or billed value — so it is hidden from executive
// reporting (headline card, detail column, and the "not yet published" banner)
// until Delivery publishes an explicit definition. Flip to `true` to restore;
// no backend, API, formula, or data change is involved — the value is still
// computed and returned, just not displayed.

// ─── Page entry point ────────────────────────────────────────────────────────

const RevenueAttainment = () => {
  const [fiscalYear, setFiscalYear] = useState<number>(currentFY);
  // Region NARROWING (distinct from the Region group-by): null = the whole
  // org, a uuid = one region, 'unassigned' = the deals that carry none.
  const [regionId, setRegionId] = useState<string | null>(null);
  // The options come from the payload itself, so the filter can never offer a
  // region with no data on this page. They are REMEMBERED from the unfiltered
  // payload, because a filtered one knows about exactly one region -- reading
  // the options off it would collapse the dropdown to the current choice the
  // moment you made it, with no way back except Reset.
  const [regionOptions, setRegionOptions] = useState<{ id: string; name: string }[]>([]);
  // Service offering narrows the same way region does. Both are server-side,
  // so the KPI cards, the month chart, the export and the drill-through links
  // all follow one mechanism instead of a client-side match on the row name.
  const [offeringId, setOfferingId] = useState<string | null>(null);
  const [offeringOptions, setOfferingOptions] = useState<{ id: string; name: string }[]>([]);
  const { user } = useAuth();

  // Role gate for "Set Targets" — backend allows sales_manager / exec /
  // org_admin / super_admin to upsert. Role identifiers MUST match the
  // backend `UserRole` enum (src/models/user.py).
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
      // The fiscal year, region and offering narrowings are all part of the
      // query key, so every one of them used to drop this page to a skeleton:
      // the body collapsed, the document shrank, and the browser clamped
      // scroll to the top — which meant clicking a region or offering row in
      // the table threw you back up the page, away from the result of your
      // own click. Keeping the previous payload holds the layout steady.
      // The stale window is DIMMED below; it must never be silent.
      keepPrevious: true,
      // Empty = no targets AND no BoB AND no forecast. If any of the three
      // is non-zero we still want to render so the user can see the gap.
      isEmpty: (d) =>
        !d ||
        (num(d.target_total) === 0 &&
          num(d.bob_total) === 0 &&
          num(d.forecast_total) === 0 &&
          num(d.won_to_date_total) === 0 &&
          d.by_salesperson.length === 0 &&
          d.by_service_offering.length === 0 &&
          d.by_region.length === 0),
      // `is_indicative` flags an INDICATIVE Book-of-Business snapshot (no real
      // Delivery-PMO feed yet). The Annual Target and the pipeline-weighted
      // Sales Forecast are NOT BoB-sourced, so a missing snapshot does not make
      // them "partial / out of date" — warning about it there is pure noise
      // (and it's ALWAYS true on a fresh org or in dev without the feed). Only
      // surface the banner when a genuinely BoB-/actuals-derived figure is
      // actually shown, i.e. it could really be indicative/stale.
      isPartial: (d) => {
        if (!d) return null;
        // Only Ledger 4 (Actuals) can make this cockpit indicative now — the
        // Delivery snapshot column was removed, so bob_total must not raise a
        // banner about a column that is no longer on screen.
        const fxBackedShown = num(d.actuals_total) > 0;
        return d.is_indicative && fxBackedShown ? 'indicative values' : null;
      },
    },
  );

  // Changing the fiscal year CLEARS both narrowings.
  //
  // The option lists are rebuilt only from an UNFILTERED payload, so a
  // filter that survived the year change would keep last year's options on
  // screen — offering a region that has no data in the year now being
  // viewed, which is the one thing deriving options from the payload was
  // supposed to prevent. Clearing the option lists instead would be worse:
  // with a filter still active the payload stays filtered, so they would
  // never repopulate and the dropdown would be permanently empty.
  //
  // Done HERE rather than in an effect on `fiscalYear`: an effect would
  // leave the query key at [newFY, oldRegion] for one render and fire a
  // fetch for a combination nobody asked for before correcting itself.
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

      {/* AI executive briefing (MVP-3) now lives in an on-demand AI drawer
          (opened from the header) so the numbers + tables lead the page
          instead of being pushed below a wall of prose. */}
      {/* While `keepPrevious` holds the last payload on screen, those figures
          belong to the filter you just LEFT. Dimming says so, and blocking
          pointer events stops a click landing on a row that is about to be
          replaced. Without this the page would state one filter's numbers
          under another filter's label with nothing admitting it. */}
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
      {/* Target administration moved to its own page (/revenue-attainment/targets),
          reached via the header's "Manage Targets" — it must not compete with the
          executive dashboard. `canSetTargets` still gates the link + that route. */}
    </div>
  );
};

// ─── Target management section — mode toggle between Manage + Plan ──────────
// Exported: the dedicated ManageTargets page composes this + the Set/Clone
// dialogs. It is no longer rendered on Revenue Attainment itself.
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

// ─── Header (FY selector + Set Targets CTA) ─────────────────────────────────

// Book-of-Business header — page-specific props (FY selector + target dialogs)
// wrapped around the shared DS <PageHeader>, so the header markup is no longer
// duplicated (Enterprise Experience 1.0 Wave B — one PageHeader everywhere).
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
        {/* Target administration is a separate workflow — it does not belong on
            the executive dashboard. One compact action links to its own page;
            clone + set-targets live there. */}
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

// ─── Revenue Intelligence briefing (MVP-3) ───────────────────────────────────
// Surfaces the EXISTING /revenue-intelligence/briefing (the CRO exec layer,
// previously no UI). Composition only — the Revenue Controller/Formula Library
// already computed everything; this renders health + summary + recommendations
// on the shared DS. Leadership-gated server-side; hidden on 403.
const RevenueBriefingPanel = () => {
  const qc = useQueryClient();
  const state = useRemoteData<RevenueBriefing>(
    ['revenue-intelligence', 'briefing'],
    RevenueIntelligence.briefing,
    { isEmpty: () => false },
  );

  // Regenerate — recompute the underlying revenue review, then show the
  // briefing built on it. The GET reuses the last review (cheap, nightly
  // cadence); this is the "give me the latest now" door, which the panel
  // previously lacked entirely: it rendered six-day-old numbers beside live
  // KPIs with no way to ask for current ones.
  const regenerate = useMutation({
    mutationFn: RevenueIntelligence.refreshBriefing,
    onSuccess: (fresh: RevenueBriefing) => {
      // Seed the cache with the response so the panel updates without a
      // second round trip, then invalidate so any other reader refetches.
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
            {/* Freshness bar. The old version printed two raw timestamps and
                left the reader to subtract them, so a six-day-old briefing
                read as current. State the AGE, and put the fix next to it.
                Every generation is tracked server-side (audit). */}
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
            {/* Each headline number drills to the records BEHIND it. Attainment
                deliberately has no href — it is this page's own subject, and a
                link back to where you already are is a control that does
                nothing (the same defect as the old "View deal" link). */}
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
                // `filter=closing` was the Closing STAGE — a far narrower set
                // than "the open pipeline that closes the gap", and a different
                // population from the identically-labelled KPI card on this
                // same page.
                href={opportunitiesHref({
                  open: true,
                  closeFrom: b.period_start,
                  closeTo: b.period_end,
                })}
                value={formatCurrencyShort(h.gap ?? 0, cur)}
                info="Target − Won to date (firm bookings only), floored at 0." />
              <MetricCard label="Coverage" icon={BarChart3} tone="neutral"
                // Coverage’s numerator is the weighted open pipeline, so it
                // lands on the same population as the Sales Forecast card.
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

// ─── Clone from prior FY (FR-T-11) ──────────────────────────────────────────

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

// ─── Attainment body (KPI cards + breakdown + month chart) ──────────────────

// ─── Analytics view types ────────────────────────────────────────────────────
// `groupBy` replaces the old top-level 3-tab structure. Everything on the
// page (KPIs, charts, table) reacts to the same filter state so the user
// can slice + view in one place.
type AttainmentGroupBy = 'salesperson' | 'service' | 'region';
type AttainmentCoverageBand = 'all' | 'under' | 'ontrack' | 'over';
type AttainmentSortKey = 'name' | 'target' | 'forecast' | 'won' | 'gap' | 'coverage';

const GROUP_META: Record<AttainmentGroupBy, { label: string; header: string; idKey: 'salesperson_user_id' | 'service_offering_id' | 'region_id'; icon: typeof Users }> = {
  salesperson: { label: 'Salesperson',       header: 'Salesperson',       idKey: 'salesperson_user_id',    icon: Users },
  service:     { label: 'Service offering',  header: 'Service offering',  idKey: 'service_offering_id',    icon: Briefcase },
  region:      { label: 'Region',            header: 'Region',            idKey: 'region_id',              icon: Globe },
};

// Attainment = Won / Target (§I #11) — how much of the target is actually
// BOOKED. It ties directly to the Won and Gap columns: since Gap = Target −
// Won, Attainment% + (Gap as % of Target) always sums to 100%. Forecast and
// BoB are shown as their own columns/tiles but are NOT in this ratio.
// (This used to be mislabeled "coverage" — real §I #8 coverage is weighted
// pipeline ÷ gap and is served by the cockpit as `coverage_x`.)
export const attainmentOf = (r: BobAxisRow): number => {
  const t = num(r.target);
  if (t === 0) return 0;
  return (num(r.won) / t) * 100;
};

// Revenue Risk & Performance — ONE decision-useful section that replaces the
// three analytical cards. Status (from the existing attainment thresholds),
// the most material gaps to intervene on, and the top 3 contributors. Composes
// existing row data only; no new metric, no new API.
export const RevenueRiskPanel = ({
  rows, currency, groupLabel, orgAttainment, onRowClick,
}: {
  rows: BobAxisRow[];
  currency: string;
  groupLabel: string;
  // The org attainment headline — the SAME value the Gap KPI card renders
  // (server-authoritative & level-selected when unfiltered). Never recomputed
  // here, so the status pill can never disagree with the KPI strip above it.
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

// ─── On-demand multi-currency view ─────────────────────────────────────────
// The page's roll-up is in the reporting (target) currency. This compact panel
// lets a leader convert total OPEN pipeline (opportunity TCV) into ANY currency
// on demand, with a per-source-currency breakdown. Read-only; consumes
// GET /reports/multi-currency-rollup (no backend/FX-logic change).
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
    // Indicative FX is expected and shown inline below; don't raise the shared
    // "Data is partial" banner for it.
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
  /** SERVER-side region narrowing. Unlike the search / band / top-N
   *  controls below, this one is already reflected in `payload` -- the
   *  headline was computed for the same region -- so it must NOT join
   *  `filterActive`, which switches the KPI cards over to summing the
   *  visible rows instead of trusting the payload. */
  regionId?: string | null;
  onRegionChange?: (id: string | null) => void;
  regionOptions?: { id: string; name: string }[];
  /** Service-offering narrowing — same server-side mechanism as region. */
  offeringId?: string | null;
  onOfferingChange?: (id: string | null) => void;
  offeringOptions?: { id: string; name: string }[];
  /** Whether the viewer can reach /revenue-attainment/targets (manager+). Passed
   *  in rather than read from useAuth here: this component is rendered
   *  standalone in tests, and reaching for a context would make it untestable
   *  without an AuthProvider for the sake of one link. */
  canManageTargets?: boolean;
}) => {
  const currency = payload.currency || 'USD';

  // ─── Filter state ─────────────────────────────────────────────────────────
  const [groupBy, setGroupBy]               = useState<AttainmentGroupBy>('salesperson');
  const [coverageBand, setCoverageBand]     = useState<AttainmentCoverageBand>('all');
  const [search, setSearch]                 = useState('');
  const [topN, setTopN]                     = useState<number | 'all'>('all');
  const [sortKey, setSortKey]               = useState<AttainmentSortKey>('coverage');
  const [sortDesc, setSortDesc]             = useState<boolean>(true);
  // Rep-detail drawer, opened by clicking a salesperson row in the analytics
  // cards or the detail table. Lives here so every child can trigger it.
  const [selectedRep, setSelectedRep] = useState<RepDrawerMember | null>(null);

  // Clicking an axis row: a salesperson opens the rep drawer; a service /
  // region row drills the detail table to that entity (sets the search).
  // The SERVER-computed row travels with the click so the drawer renders
  // the cockpit's numbers (level-selected, FX-converted, firm/provisional
  // split) instead of re-deriving revenue math client-side.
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
      // Was `setSearch(row.name)`, which trimmed the table to the single row
      // you had just clicked — the reward for clicking a row was that row.
      // It narrows the page now, the same verb a region row uses.
      onOfferingChange(row.service_offering_id);
    } else if (groupBy === 'region' && row.region_id && onRegionChange) {
      // The REAL server-side filter, not a text match on the row name. Typing
      // the name into the search box narrowed the table (and, via
      // `filterActive`, the KPI cards) while the month chart, the export and
      // every drill-through link stayed org-wide — and it was a second way to
      // narrow by region alongside the dropdown (rule 12). The sentinel rides
      // through unchanged, so the Unassigned row is selectable like any other.
      onRegionChange(row.region_id);
    } else {
      // Service offerings have no server-side filter (the opportunities router
      // does not expose `service_offering_id`), and this component is rendered
      // without `onRegionChange` in tests — a dead click is the defect class
      // being fixed, so the search fallback stays.
      setSearch(row.name);
    }
  };

  const rawRows: BobAxisRow[] =
    groupBy === 'salesperson' ? payload.by_salesperson
    : groupBy === 'service'   ? payload.by_service_offering
    :                           payload.by_region;

  // ─── Apply filters ────────────────────────────────────────────────────────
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

  // ─── Sort + Top-N ─────────────────────────────────────────────────────────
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

  // ─── Filtered totals — KPIs recompute when a filter is on ────────────────
  const filterActive = search !== '' || coverageBand !== 'all' || topN !== 'all';
  // Search / attainment band / Top-N are CLIENT-side row trims; no URL can
  // reproduce them, and Top-N and the band have no server filter at all. The
  // cards still link (a superset beats a dead control) but they say so,
  // rather than quietly handing over a different population — the same
  // choice the month chart makes one block down.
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
  // Filtered gap = Σ per-row (floored) gaps — "remaining across the selected
  // rows", labeled as such below. Unfiltered = the SERVER's headline gap.
  const shownGap      = filterActive ? filteredTotals.gap      : num(payload.gap);
  // Attainment (§I #11): unfiltered comes VERBATIM from the server — null
  // when no target, rendered as an honest "—", never coerced to 0. Filtered
  // is the simple ratio of the two shown (server-computed) sums.
  const shownAttainment: number | null = filterActive
    ? (shownTarget > 0 ? (shownWon / shownTarget) * 100 : null)
    : payload.attainment_pct;

  // OVER-ATTAINMENT. `gap` is floored at 0 server-side — a negative gap is
  // not a gap — so beating the plan turned the biggest text on the Gap tile
  // into "$0", the least informative thing it could say. The amount you
  // cleared plan by was recoverable only by doing mental arithmetic against
  // the percentage in the sub-label. Show it.
  //
  // Unfiltered ONLY: while `filterActive`, `shownGap` is the SUM of per-row
  // floored gaps (one rep's overage deliberately does not cancel another's
  // shortfall), so a single target-minus-won subtraction would be a
  // different number from the one the "Σ Row Gaps" label promises.
  //
  // NO TARGET is its own state, not a met one. `gap(0, won)` also floors to
  // 0, so an org with no plan read "Target Met · No target set" — a claim to
  // have cleared a bar nobody set. It now shows an em-dash, the same honest
  // absence `attainment_pct` already uses rather than coercing null to 0.
  // THE page narrowings, in one object. Each KPI card below used to repeat
  // `regionId` and `serviceOfferingId` in its own href call. When the
  // offering filter was added, the Gap card was missed — it shipped a
  // half-applied filter that only a test caught. A fourth narrowing now gets
  // wired here once instead of in three places that must be kept in step.
  const narrowing = { regionId, serviceOfferingId: offeringId };

  const scopeNote = payload.target_scope_note ?? null;
  const noTarget = !filterActive && shownTarget <= 0;
  const overage = !filterActive && shownTarget > 0 ? shownWon - shownTarget : 0;
  const isOver = overage > 0;

  return (
    <div className="space-y-4">
      {/* Reporting-currency caption — every figure on this page is expressed in
          the reporting currency (driven by the target/quota currency). Deals in
          other currencies (AUD/INR/…) are FX-converted into it before roll-up;
          flagged "indicative" when the FX snapshot is stale/mock. Reads the
          live payload, so it follows whatever currency the targets are set in. */}
      <p className="text-xs text-muted-foreground">
        All amounts in <span className="font-semibold text-foreground">{currency}</span> — deals in other currencies are FX-converted into {currency}
        {payload.fx_indicative ? <span className="font-medium text-warning"> (indicative rates)</span> : null}.
      </p>

      {/* On-demand multi-currency pipeline view — TEMPORARILY HIDDEN (WIP).
          Re-enable by uncommenting the next line (MultiCurrencyPanel is kept
          defined above). */}
      {/* <MultiCurrencyPanel defaultCurrency={currency} /> */}

      {/* The "Book of Business not yet published" banner was removed on 2026-07-28.
          It told the reader the Delivery column "will fill in once the next weekly
          snapshot lands" — but Delivery never defined what that metric means, so the
          column is switched off and the promise could not be kept. A banner
          apologising for an absent feature keeps the feature present in the user's
          head; saying nothing is the honest state. The ingest plumbing
          (admin_bob.py + bob_snapshots) is untouched and still works. */}

      {/* ─── Filters ─── ABOVE the KPI strip on purpose. Every control in
          this bar rewrites those four cards: the region narrowing re-reads
          the payload server-side, and search / band / top-N flip
          `filterActive`, which swaps all four from the server headline to
          sums of the visible rows. Sitting BELOW them, it was a set of
          controls that silently rewrote the numbers printed above it — the
          labels already said "(filtered)" to apologise for the layout. The
          bar is `sticky top-0`, so the group-by slicer stays pinned and
          reachable once you scroll down to the table it regroups. The
          fiscal-year picker deliberately stays in the page header: it is
          the shared FiscalPeriodPicker and Forecast / Manage Targets keep
          it there too. */}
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

      {/* ─── KPI strip (denser, reactive to filter) ─────────────────────── */}
      {/* Four cards — the numbers StaffMind actually owns and keeps current: Target,
          Forecast, Won, Gap. Two things deliberately do NOT get a headline slot:
          the Delivery "Book of Business" snapshot (removed entirely 2026-07-28 —
          Delivery never defined the metric, so there was no feature to show) and
          Revenue Recognized (Ledger 4),
          which moved to its own section below. Recognized revenue is sourced
          from Delivery/PMO, and until that feed is connected a "% of plan"
          figure beside "95.6% attained" reads as catastrophic under-delivery
          when it actually means "this ledger is empty". An empty ledger belongs
          somewhere an absence reads as expected, not in the headline. */}
      <div className={`grid grid-cols-2 gap-3 lg:grid-cols-4`}>
        <KpiCard
          label={filterActive ? 'Target (filtered)' : 'Annual Target'}
          // An absent target renders as an absence. `num()` coerces null to
          // 0, so without this the card would read a confident "$0" for a
          // scope whose target is simply unknown — the exact misreading the
          // server stopped sending a number to avoid.
          value={scopeNote && !filterActive ? '—' : fmtMoney(shownTarget, currency)}
          icon={Target}
          tone="primary"
          sub={`FY ${payload.fiscal_year} · ${currency}`}
          // Where the number comes FROM and can be changed. /reports was wrong:
          // it is win/loss + trend analytics, not targets. Route-gated to
          // manager+, so a report-viewer who cannot reach it gets no link rather
          // than a 403.
          href={canManageTargets ? '/revenue-attainment/targets' : undefined}
          delay={0}
          info={scopeNote && !filterActive ? scopeNote : `The FY${payload.fiscal_year} target — company-level plus any per-salesperson/region/offering targets, level-selected (never summed across levels). While a filter or search is active, this becomes the sum of Target across only the matching rows below.`}
        />
        {/* The Delivery "Book of Business" KPI card lived here behind a
            permanently-false flag. Removed 2026-07-28: Delivery never defined the
            metric, so there was nothing to switch on. */}
        <KpiCard
          label="Sales Forecast"
          value={fmtMoney(shownForecast, currency)}
          icon={TrendingUp}
          tone="warning"
          sub="Probability-weighted open pipeline"
          // The deals BEHIND the number. This pointed at /forecasting, whose
          // Annual tab re-reads this very payload and reshapes it by
          // salesperson — an aggregate linking to a copy of itself, never to
          // the opportunities. The predicate below is exactly
          // cumulative_forecast's pipeline leg: open, promised, closing in FY.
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
          // `filter` is the param Opportunities reads (searchParams.get('filter'));
          // `stage` was never honoured, so this landed on the UNFILTERED list.
          // Windowed on the DECISION date and narrowed to the selected region,
          // so the list is the deals this figure counted — not every win ever.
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
          // `Math.abs` was dead: gap is floored at 0 on both paths, so it
          // could never be negative — which is exactly why the overage had
          // to be computed separately rather than recovered from it.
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
          // The gap is closed by OPEN pipeline, so send the reader there rather
          // than to every opportunity ever. Deliberately NO `hasPromise`: a gap
          // is closed by any open deal in the year, not only the promised ones,
          // so this list is a superset of the Sales Forecast card's and each
          // tooltip names its own population.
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

      {/* ─── Breakdown leads (group-by driven) ──────────────────────────────
          The Salesperson / Service offering / Region slicer in the FILTERS bar
          re-groups THESE two blocks. They sit directly under the KPI strip so
          the effect of clicking a slicer lands adjacent to the control — the
          user sees the breakdown change without scrolling past a chart. (Prior
          layout put the group-agnostic month chart here, so switching the
          slicer changed only content below the fold — the visibility bug.) */}
      <RevenueRiskPanel
        rows={filteredRows}
        currency={currency}
        groupLabel={GROUP_META[groupBy].header}
        orgAttainment={shownAttainment}
        onRowClick={handleAxisRowClick}
      />

      {/* ─── Sales Performance — the detailed drill-down (supporting info) ──── */}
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
            {/* Export what this table shows. The server re-reads the SAME
                cockpit payload and re-applies these exact controls, so the
                file carries the cockpit's own numbers (level-selected targets,
                FX-converted, firm/provisional split) rather than anything
                re-derived in the browser. PDF is offered here — unlike a
                20-column entity list, this table fits a page. */}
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
                // The server re-reads the cockpit with this same narrowing,
                // so an exported file matches the screen it was taken from.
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

      {/* ─── Bookings by month — time-series, group-agnostic. Supporting
              context below the breakdown; it does not react to the slicer,
              so it must not sit between the slicer and what the slicer drives. */}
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

      {/* ─── Ledger 4 · Revenue Recognized ───────────────────────────────────
          Moved off the KPI strip deliberately. This is Delivery/PMO's number,
          not StaffMind's, and until that feed is connected the ledger is empty —
          which is a different fact from "we delivered nothing". Down here an
          absence reads as expected; in the headline it read as a crisis. */}
      <ActualsSection
        total={num(payload.actuals_total)}
        attainmentPct={payload.actuals_attainment_pct ?? null}
        currency={currency}
        indicative={payload.actuals_is_indicative === true}
      />

      {/* Rep-detail drawer — opened by clicking a salesperson anywhere in the
          cockpit (achievement bars, top-contributor rows, detail table). */}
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

// ─── Ledger 4 · Revenue Recognized ───────────────────────────────────────────
// Realized revenue back-flowing from Delivery/PMO — a SEPARATE ledger from
// bookings (RD §H), read-only in StaffMind. Renders an honest absence when nothing
// has ever been recorded, rather than a "% of plan" that implies a measurement
// nobody is taking. See describeActuals for why absence ≠ zero.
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

// ─── FilterBar (slicer) ──────────────────────────────────────────────────────
// One sticky row that drives every downstream widget. Kept intentionally
// dense — modern analytics tools (Salesforce Analytics Studio, Clari,
// Gong) put the filters above the fold so the user never scrolls to
// re-slice.

// Bands are ATTAINMENT bands (Won ÷ Target — §I #11), not §I #8 coverage.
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
  // "More filters" are the secondary slicers (Attainment band, Top-N). Surface
  // the panel automatically whenever one of them is active so a filtered view
  // never hides why the row set is trimmed.
  const secondaryActive = coverageBand !== 'all' || topN !== 'all';
  const moreOpen = showMore || secondaryActive;
  // The region narrowing is applied on the SERVER, so it is not part of
  // `filterActive` (which swaps the KPI cards to row sums). It still has to
  // make Reset reachable, or a region-only narrowing would have no way out.
  const anyActive = filterActive || regionId !== null || offeringId !== null;

  return (
    <div className="sticky top-0 z-20 rounded-xl border border-border bg-card/95 p-3 shadow-card backdrop-blur">
      {/* Primary row — grouping + search, always visible */}
      <div className="flex flex-wrap items-center gap-2 lg:gap-3">
        {/* Search input */}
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

        {/* Group by */}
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

        {/* Region NARROWING -- not the Region group-by beside it. Grouping
            splits the page into region rows; this one asks the server for
            one region and moves the headline with it. Options come from the
            payload, so a region with no data is never offered. */}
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

        {/* Service offering narrowing — same server-side mechanism as the
            region select beside it, so the two behave identically. */}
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

        {/* More filters toggle */}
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

        {/* Match count + reset */}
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

      {/* Secondary row — attainment band + Top-N, revealed on demand */}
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

// ─── Sort toggle above the detail table ─────────────────────────────────────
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

// ─── AchievementStackChart ──────────────────────────────────────────────────
// Horizontal stacked bars — one per row (top 8) — showing Won + Forecast +
// BoB filling toward Target. Reads like a burn-up: how much of the quota
// has already been won (green) vs. still forecast (yellow) vs. carried in
// the Delivery-owned Book of Business (blue). The Target caps the bar so
// over-coverage clearly bulges past the 100% marker.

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
  // Anchor everyone to a single scale: the largest Target OR sales-position
  // (Won + Forecast). BoB is excluded — this chart measures progress toward
  // the sales target; the existing book is a separate KPI tile.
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
          // % shown = attainment (Won / Target), consistent with the table
          // and headline. The stacked bar still visualises Won + Forecast
          // reach against the target marker.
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
                {/* Stacked position — each segment's absolute width is
                    a percentage of `maxScale`, so a row that under-shoots
                    the biggest one renders visibly shorter. */}
                <div
                  className="absolute inset-y-0 left-0 flex overflow-hidden rounded-full"
                  style={{ width: `${Math.min(pct(w) + pct(f), 100)}%` }}
                >
                  <div className="h-4 bg-success"  style={{ width: `${total > 0 ? (w / total) * 100 : 0}%` }} />
                  <div className="h-4 bg-warning"  style={{ width: `${total > 0 ? (f / total) * 100 : 0}%` }} />
                </div>
                {/* Target marker (vertical rule at the target's position). */}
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

// ─── TopContributorsChart ────────────────────────────────────────────────────
// Pareto view: sorted bars of TOTAL contribution (Won + Forecast + BoB)
// with a cumulative % line. Answers "who owns 80% of our position?" —
// the classic concentration lens Salesforce dashboards surface.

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

// ─── CoverageDistributionCard ───────────────────────────────────────────────
// A histogram-style split: how many rows fall into Under (<70) / On-track
// (70-100) / Over (>100) / Untargeted. Clarifies "how healthy is my BoB"
// at a glance without asking the user to open each row.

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
      {/* Footer summary — keeps the card visually balanced when other
          rows have more content, and gives the reader a one-line
          takeaway. */}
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

// ─── KPI card ────────────────────────────────────────────────────────────────
// Deck-style KPI tile — gradient + tinted border + faded icon decoration in
// the bottom-right, matching the dashboard quick-action reference look.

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
  /** Drill-through. Omit for a figure with nowhere honest to go — the card then
   *  renders as plain content rather than as a dead affordance. */
  href?: string;
  /** Hover explanation of how `value` is calculated. */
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
    {/* Only a linked card advertises itself as one. */}
    {href && (
      <ArrowUpRight className="absolute right-2 top-2 h-3.5 w-3.5 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
    )}
  </motion.div>
  );
  // `href` used to be passed by every call site and silently DISCARDED — the
  // props type never declared it and the body rendered a plain div, so the
  // headline figures looked clickable to whoever wrote the call sites and were
  // inert to every user. Verified in a browser: all four cards were DIVs with
  // cursor:auto and no anchor.
  return href ? (
    <Link to={href} className="block h-full" aria-label={`${label} — open details`}>
      {card}
    </Link>
  ) : (
    card
  );
};

// ─── Runrate bar chart (FR-T-08) ────────────────────────────────────────────

// Preset period chips for the run-rate chart. Each preset resolves to a
// [startMonth, endMonth] inclusive pair (1-based month index) within the
// currently-selected fiscal year.
type ChartPreset = {
  id: string;
  label: string;
  resolve: (fy: number, todayMonth: number, isCurrentFy: boolean) => [number, number];
};
const CHART_PRESETS: ChartPreset[] = [
  { id: 'full',  label: 'Full year', resolve: () => [1, 12] },
  { id: 'ytd',   label: 'YTD',
    // YTD only makes sense for the current FY; for past/future FYs we just
    // fall back to the full year so the chip is never misleading.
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
  /** The region narrowing this chart HAS been built for, so the scope line
   *  names it rather than leaving the reader to assume "everything". */
  regionLabel?: string | null;
  /** Whether a table filter is on that this chart canNOT honour (search /
   *  attainment band / Top-N). Those flip the KPI cards over to sums of the
   *  visible rows while this chart keeps plotting the whole population, so
   *  it says so. An unannounced divergence between the cards and the bars
   *  under them is the same defect as the region one, and saying nothing is
   *  how it stays invisible. */
  tableFiltersActive?: boolean;
}) => {
  // Pad to all 12 months of the FY so the chart always renders a full-year
  // context. Backend `booked_revenue_runrate` only emits months that have a
  // close-won deal, so a Jan-only org would otherwise see a single mystery
  // bar with no axis to compare against.
  const wonByMonth: Map<string, number> = new Map(
    points.map((p) => [p.month, num(p.won)]),
  );
  const monthLabels = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const allMonths = Array.from({ length: 12 }, (_, i) => {
    const key = `${fiscalYear}-${String(i + 1).padStart(2, '0')}`;
    return { key, label: monthLabels[i], won: wonByMonth.get(key) ?? 0, monthIdx: i + 1 };
  });
  const totalWon = allMonths.reduce((s, m) => s + m.won, 0);

  // ─── Date filter state (FR-T-08 enhancement) ─────────────────────────
  // Two `<input type="month">` controls + a row of quick-preset chips
  // (Full year / YTD / Q1-Q4 / H1-H2). The two inputs are clamped to the
  // currently-selected fiscal year so the user can't accidentally pick a
  // range outside the data we hold.
  const today = new Date();
  const isCurrentFy = today.getFullYear() === fiscalYear;
  const defaultFrom = `${fiscalYear}-01`;
  const defaultTo = `${fiscalYear}-12`;
  const [fromMonth, setFromMonth] = useState(defaultFrom);
  const [toMonth, setToMonth] = useState(defaultTo);
  // Reset the inputs whenever the fiscal year flips.
  //
  // This effect used to be deliberately OMITTED, on the reasoning that the
  // parent's queryKey busts the cache and remounts the chart anyway. It does
  // not: `useRemoteData` holds a 30s staleTime, so switching BACK to an
  // already-fetched year re-renders from cache without unmounting anything.
  // The inputs then still held the old year, and `parseMonth` answers 12 for
  // any out-of-FY value -- so both ends collapsed onto December and the chart
  // read "Dec-Dec · $0 in range" until you touched a control. Initial state
  // is not a substitute for a value that has to follow a prop.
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
  // Guard against an inverted range — surface a swap rather than erroring.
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
  // Explicit pixel heights — the previous version used `height: X%` against
  // a parent column whose height was auto (sized to its content), so the
  // percentage never resolved and the bars collapsed to 0px. The chart
  // plot area is fixed at 128px (h-32) and the bar floor stays at 4px so
  // a single dollar still produces a visible chip.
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

      {/* Date filter row — preset chips + custom month-range pickers */}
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

// ─── Salesperson tab (cockpit table + hidden leaderboard subtab) ────────────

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

// ─── Axis table (Salesperson / Service / Region all use this) ───────────────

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
  /** Drop the card + empty-state card so the CALLER owns them. Sales
   *  Performance uses this to keep its heading and its Sort / Export
   *  controls INSIDE the same box as the table -- the page's other two
   *  blocks (Revenue Risk, Bookings by month) put their heading inside
   *  their own card, and this one had it floating above a separate
   *  bordered table. The bare usage inside Tabs passes nothing and is
   *  unchanged. */
  bare?: boolean;
}) => {
  if (rows.length === 0) {
    // Bare: a plain message, because the caller's card is already drawn
    // around this and a second bordered card inside it reads as a mistake.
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
              {/* Won ÷ Target — this is Attainment, not Coverage (coverage =
                  weighted pipeline ÷ gap, shown as the headline "Coverage" card). */}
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

// ─── Person leaderboard subtab — wired to /reports/leaderboard ──────────────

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
  // Clicking a card opens a right-side canvas drawer with the rep's full
  // breakdown (targets + attainment + their won deals + open pipeline).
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

// ─── Rep detail drawer — half-canvas, opened from a leaderboard card ────────
// Pulls the rep's GtmTargets (attainment vs. won) and their opportunities
// (won + open pipeline) so a leader gets the full per-rep story without
// leaving the page. Mirrors the Leads/Opportunities canvas-overlay pattern.
// Lighter prop than a full LeaderboardRow so the drawer can be opened from
// anywhere with just an id + name (e.g. the cockpit analytics cards, which
// only carry salesperson_user_id + name). Stat fields are optional overrides:
// when the leaderboard passes its FY-scoped revenue/win-rate we use them;
// otherwise we derive Won / Wins / Losses / Win-rate from the rep's fetched
// opportunities.
type RepDrawerMember = {
  id: string;
  name: string;
  region?: string | null;
  revenue?: string | number | null;
  closed_won_count?: number;
  closed_lost_count?: number;
  win_rate?: number;
  avatar?: string;
  // Server-computed cockpit row (by_salesperson) — when present these are
  // the drawer's stats verbatim: level-selected target, FX-converted firm
  // won, floored gap, weighted forecast, and the row's own currency. The
  // drawer must never re-derive what the server already computed.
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
  // Rep's targets for the FY (collapsed annual-equivalent rows via the API's
  // raw list; we sum them for the headline target + coverage).
  const targetsState = useRemoteData<RemoteRecord[]>(
    ['bob-rep-targets', member.id, fiscalYear],
    async () =>
      (await TargetsApi.list({
        fiscal_year: fiscalYear,
        salesperson_user_id: member.id,
      })) as RemoteRecord[],
  );

  // Rep's opportunities — SERVER-filtered by owner (owner_user_id landed on
  // the list endpoint), used only for the deal LISTS below. Header stats
  // come from server-computed numbers, never from these rows.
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
  // H-8 — the Won list is FIRM wins only; provisional (verbal) wins are
  // their own labeled list, never silently inside "Won".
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

  // Header stats — server-computed, in priority order: the cockpit's
  // by_salesperson row (level-selected / FX-converted / firm-only), then
  // the leaderboard's FY-scoped numbers, then a last-resort derivation
  // from the FIRM listed deals.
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
  // Sum only ANNUAL rows (quarter == null) so we don't double-count a rep who
  // has both an annual plan and its quarterly breakdown.
  const annualTargetRows = targetRows.filter((t) => t.quarter == null);
  const targetTotal =
    member.target != null
      ? num(member.target)
      : annualTargetRows.reduce((s, t) => s + Number(t.target_amount ?? 0), 0);
  const attainment = targetTotal > 0 ? (wonTcv / targetTotal) * 100 : null;
  // Server gap when provided (Library-floored); floored fallback so the
  // drawer can never disagree in SIGN with the cockpit's axis.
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
          {/* Header */}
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
            {/* KPI grid */}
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

            {/* Attainment bar */}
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

            {/* Targets breakdown */}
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

            {/* Won deals — FIRM only (H-8) */}
            <section>
              <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <Trophy className="h-3 w-3 text-success" /> Won Deals ({wonDeals.length})
              </p>
              <RepDealList deals={wonDeals} emptyLabel="No won deals yet." />
            </section>

            {/* Provisional (verbal) wins — labeled apart, never inside Won */}
            {provisionalDeals.length > 0 && (
              <section>
                <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                  <Flag className="h-3 w-3 text-warning" /> Provisional Wins ({provisionalDeals.length}) — not booked
                </p>
                <RepDealList deals={provisionalDeals} emptyLabel="" />
              </section>
            )}

            {/* Open pipeline */}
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

// ─── Set Targets dialog (FR-T-01, FR-T-02) ──────────────────────────────────

// One control shape for the whole form. Seven fields typed at slightly
// different sizes is most of what "the alignment looks off" actually is —
// px-2/py-1.5 here was also tighter than the px-3/py-2 every other form in the
// app uses, so this dialog read as a different product.
// `border-input` (218 20% 84%), NOT `border-border` (218 27% 90%). The latter
// is the hairline used BETWEEN surfaces; on a white field it is so close to the
// background that the controls read as borderless boxes floating on the dialog.
// shadcn's own <Input>/<SelectTrigger> use border-input for exactly this
// reason — a form control has to look like something you can type into.
const tgtField =
  'h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none '
  + 'transition-colors hover:border-primary/40 focus:border-primary focus:ring-2 focus:ring-ring';
const tgtLabel = 'block text-xs font-medium text-foreground';
const tgtHint = 'text-xs text-muted-foreground';

/** A titled group of related fields. The form was a flat stack of seven
 *  controls, which made a two-second toggle look as consequential as the money
 *  field; grouping restores the reading order when → who → what → how much.
 *
 *  Each group is a panel rather than a heading floating over its fields:
 *  spacing alone left the boundaries to be inferred from a gap, which at this
 *  density reads as one long list with occasional headings.
 *
 *  `bg-card` (pure white) + a shadow, NOT a tint. The dialog surface is already
 *  `--background: 222 47% 97%` — a slate wash, not white — so the first attempt
 *  at `bg-muted/20` landed within a couple of percent of the thing it was meant
 *  to sit on and disappeared. This is the theme's own stated pattern for the
 *  same reason: "Cards are pure white on a 97% slate wash + carry a shadow"
 *  (index.css). The fields inside keep `bg-background`, so they read as wells
 *  inset into the white panel and every level of the hierarchy is visible:
 *  wash → white panel → recessed field. */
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
  // Phase-2 dimensions: cadence (Annual vs a single quarter) + region.
  const [cadence, setCadence] = useState<'annual' | 'quarterly'>('annual');
  const [quarter, setQuarter] = useState<number>(1);
  const [regionId, setRegionId] = useState('');
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState<Currency>('USD');
  const [versionLabel, setVersionLabel] = useState('');
  // Inline "+ New offering" — the SHARED quick-create (rule 12), the same
  // component the Opportunity wizard, the deal drawer and Promote-to-
  // Opportunity open. Planning a target for a service the catalogue is missing
  // used to mean abandoning a half-filled form to go and add it in Settings.
  const [showNewOffering, setShowNewOffering] = useState(false);
  const { user } = useAuth();
  const qc = useQueryClient();

  // Service offerings + Users for the pickers. We use useRemoteData but
  // render their state inline (the dialog can't open until they load).
  const offerings = useRemoteData<RemoteRecord[]>(
    ['service-offerings'],
    async () => (await ServiceOfferings.list()) as RemoteRecord[],
    { isEmpty: (d) => !d || (d as unknown[]).length === 0 },
  );

  // Regions for the optional Phase-2 region dimension.
  const regions = useRemoteData<RegionRow[]>(
    ['regions'],
    async () => (await Regions.list()) as RegionRow[],
    { isEmpty: (d) => !d || d.length === 0 },
  );

  // ── Salesperson directory (FR-T-02) ──────────────────────────────────
  // We need every active rep who can carry a quota — not just the ones
  // who happen to have closed-won deals. The previous wiring went via
  // `/reports/leaderboard`, which silently hid:
  //   • brand-new hires (no wins yet)
  //   • reps in the new fiscal year before their first close
  //   • managers / ops who want to capture overlay targets
  // Switching to the real `/users` directory (gated to sales_manager+)
  // and filtering to quota-carrying roles client-side fixes that.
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
  // Disambiguate same-named people (the directory can legitimately hold two
  // active users with identical display names — e.g. dev/test accounts, or a
  // person seeded under two emails). When a "Name — role" label would collide
  // with another row, append the email so the options are distinguishable.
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
      {/* `max-h-[90vh] overflow-y-auto` keeps the dialog scrollable when the
          Current Targets list grows past the viewport — otherwise rows past
          the fold are clipped with no scroll affordance. */}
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
          {/* 1 — WHEN. Cadence first: it is the only choice that changes what
              the rest of the form means (a quarterly number is not an annual
              one), so picking it last invited re-reading the amount. */}
          <TargetSection title="Period">
          <div className="space-y-1.5">
            {/* No inner label — the section heading names this group, and the
                toggle is buttons rather than a labelled control. */}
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
                        // Same active treatment as the Annual/Quarterly toggle
                        // beside it. `bg-accent` was a pale grey barely apart
                        // from its own hover state, so which quarter was
                        // selected read as ambiguous next to a solid blue pill.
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

          {/* 2 — WHO it belongs to. Both optional; both narrow the same plan,
              so they sit together instead of straddling the amount. */}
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

            {/* Region — optional Phase-2 dimension. */}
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
          {/* Hints live BELOW the pair, not inside the labels — "(leave empty
              for company-wide)" in a label made the field name unreadable at a
              glance, and the default option already says it. */}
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

          {/* 3 — WHAT is being sold. The last of the three dimensions that
              identify a target (period × owner × offering) and the only
              required one, so it sits directly above the number it qualifies. */}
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
            {/* Only tell someone to go find an admin when they genuinely
                cannot resolve it themselves — anyone who can add one has the
                button above instead. */}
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

          {/* 4 — THE NUMBER. The point of the form, so it gets its own block
              and the widest control rather than sharing a 50/50 row with a
              three-letter currency code. */}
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
            {/* "FR-T-10" was an internal requirement id sitting in a label a
                CRO reads. Say what it's for instead. */}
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

        {/* FR-T-10 — Current targets list with per-row Re-plan button. */}
        <CurrentTargetsList
          fiscalYear={fiscalYear}
          offerings={offeringRows}
          directory={directoryRows}
        />
      </DialogContent>

      {/* Mounted OUTSIDE DialogContent so it portals as its own layer on top
          rather than nesting inside this dialog's focus trap — the same shape
          the Leads Promote modal uses for its account/offering quick-creates. */}
      <OfferingQuickCreateModal
        open={showNewOffering}
        onClose={() => setShowNewOffering(false)}
        onCreated={(off) => {
          // Refetch THIS query directly rather than trusting a cache-key
          // invalidation to find it. `retry()` is this component's own
          // observer, so the list behind the <select> cannot be missed —
          // invalidateQueries only reaches observers whose key matches
          // exactly, and a silent miss here looks to the user like the create
          // failed. The invalidate stays for the sibling target grids, which
          // read the same catalogue under the same key.
          void qc.invalidateQueries({ queryKey: ['service-offerings'] });
          // Select AFTER the refetch settles: a controlled <select> whose
          // value matches no <option> yet falls back to the placeholder, so
          // selecting first makes the new offering look unpicked. `.finally`
          // so a failed refetch still leaves the intended selection.
          void offerings.retry().finally(() => setServiceOfferingId(off.id));
        }}
      />
    </Dialog>
  );
};

// ─── Current Targets list with Re-plan (FR-T-10) ────────────────────────────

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
          {/* Two inputs share a row (labels above) — replaces the previous
              `[1fr_1fr_auto]` grid that wrapped the left label onto two
              lines inside the narrow dialog, knocking the input row out of
              alignment with the right column. */}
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

