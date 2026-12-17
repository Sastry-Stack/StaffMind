import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { returnToState } from '@/lib/navigation/returnTo';
import { ExternalLink, Pencil, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import {
  useRegionFacet,
  EntityGrid, AmountFacet, AmountFacetBody, decodeAmount, summarizeAmount, TextFilterBody,
  DateRangeFacetBody, decodeDateFacet, dayAfter,
  type Column, type GridFilterState,
} from '@/components/enterprise';
import { EntityMultiFacet, describeSelection } from '@/components/enterprise';
import {
  searchAccountFacet, resolveAccountFacet,
  searchContactFacet, resolveContactFacet,
} from '@/components/pickers';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { BulkDeleteAction } from '@/components/shared/BulkDeleteAction';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { AccountPicker, ContactPicker, UserPicker } from '@/components/pickers';
import { LifecycleStateCell } from '@/components/shared/LifecycleStateCell';
import {
  STAGE_DOT, closedStageLabel, isClosedStage, stageLabel,
} from '@/lib/opportunityStages';
import { EditDealDrawer } from '@/components/deal/EditDealDrawer';
import { OpportunityAnalyticsDrawer } from '@/components/opportunities/OpportunityAnalyticsDrawer';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { Opportunities as OpportunitiesApi, Users as UsersApi, type UserDirectoryItem } from '@/lib/api/endpoints';
import { toOpportunity } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import { formatCurrency, formatDate } from '@/lib/format';
import { canWritePipeline, isManagerPlus } from '@/lib/roles';
import { useAuth } from '@/contexts/AuthContext';
import type { Opportunity } from '@/lib/types';

const HEAT_LEVEL: Record<string, number> = {
  comatose: 0, cold: 1, warm: 2, hot: 3, sizzling: 4,
};
const HEAT_BAR_HEIGHTS = [5, 9, 13, 17];
const HeatMeter = ({ heat }: { heat?: string }) => {
  const level = HEAT_LEVEL[(heat ?? '').toLowerCase()] ?? 0;
  return (
    <span className="inline-flex h-[17px] items-end gap-[2.5px]" aria-hidden>
      {HEAT_BAR_HEIGHTS.map((h, i) => (
        <i
          key={i}
          className={`w-1 rounded-sm ${level >= i + 1 ? 'bg-primary' : 'bg-muted-foreground/25'}`}
          style={{ height: h }}
        />
      ))}
    </span>
  );
};
const accountDisplay = (o: Opportunity) => (o.accountId && o.company && o.company !== '—' ? (
  <Link
    to={`/accounts?account_id=${o.accountId}`}
    onClick={(e) => e.stopPropagation()}
    className="text-primary hover:underline"
    title={`Open ${o.company}`}
  >
    {o.company}
  </Link>
) : (o.company || '—'));

const ENGAGEMENT_LABEL: Record<string, string> = {
  t_and_m: 'T&M', fixed_bid: 'Fixed Bid',
  managed_services: 'Managed Svcs', mixed: 'Mixed',
};

const OUTCOME_VALUES = new Set(['won', 'won_provisional', 'lost']);
const STAGE_FACET = {
  key: 'stage',
  label: 'Stage',
  options: [
    { value: 'qualifying', label: 'Qualifying' },
    { value: 'developing', label: 'Developing' },
    { value: 'proposing', label: 'Proposing' },
    { value: 'closing', label: 'Closing' },
    { value: 'won', label: 'Closed Won' },
    { value: 'won_provisional', label: 'Closed Won (provisional)' },
    { value: 'lost', label: 'Closed Lost' },
  ],
};

const NAME_TEXT_FACET = {
  key: 'name_contains',
  label: 'Opportunity',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Name contains…" />
  ),
  summarize: (v: string) => `contains “${v}”`,
};

const ACCOUNT_MULTI_FACET = {
  key: 'account_id',
  label: 'Account',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <EntityMultiFacet
      value={v}
      onChange={on}
      search={searchAccountFacet}
      resolve={resolveAccountFacet}
      placeholder="Search accounts…"
      emptyLabel="No accounts match."
    />
  ),
  summarize: (v: string) => describeSelection(v),
};

const CONTACT_MULTI_FACET = {
  key: 'primary_contact_id',
  label: 'Contact',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <EntityMultiFacet
      value={v}
      onChange={on}
      search={searchContactFacet}
      resolve={resolveContactFacet}
      placeholder="Search contacts…"
      emptyLabel="No contacts match."
    />
  ),
  summarize: (v: string) => describeSelection(v),
};

const CLOSE_FACET_KEY = 'close_range';
const CLOSE_FACET = {
  key: CLOSE_FACET_KEY,
  label: 'Est. Close',
  options: [],
  headerBody: (v: string, onChange: (nv: string) => void) => (
    <DateRangeFacetBody label="Est. Close" value={v} onChange={onChange} />
  ),
  summarize: (v: string) => {
    const r = decodeDateFacet(v);
    return r.from || r.to ? `${r.from ?? '…'} → ${r.to ?? '…'}` : 'set';
  },
};

const HAS_PROMISE_FACET = {
  key: 'has_promise',
  label: 'Promise',
  multi: false,
  options: [
    { value: 'true', label: 'Has promise' },
    { value: 'false', label: 'No promise' },
  ],
};

const HEAT_FACET = {
  key: 'heat',
  label: 'Deal Heat',
  options: [
    { value: 'sizzling', label: 'Sizzling' },
    { value: 'hot', label: 'Hot' },
    { value: 'warm', label: 'Warm' },
    { value: 'cold', label: 'Cold' },
    { value: 'comatose', label: 'Comatose' },
  ],
};

const ENGAGEMENT_FACET = {
  key: 'engagement_type',
  label: 'Engagement',
  options: [
    { value: 't_and_m', label: 'T&M' },
    { value: 'fixed_bid', label: 'Fixed Bid' },
    { value: 'managed_services', label: 'Managed Svcs' },
    { value: 'mixed', label: 'Mixed' },
  ],
};

const PAGE_SIZE = 25;

const TCV_FACET_KEY = 'tcv_range';

const PROB_FACET_KEY = 'prob_range';
const PROB_NOTE = 'Won deals sit at 100% and lost at 0% — add a Stage filter to '
  + 'see only live deals.';

const BOOKED_FACET_KEY = 'booked_range';
const BOOKED_NOTE = 'Shows won deals only — an open deal has no closed amount. '
  + 'A win that captured none is matched on its pursuit estimate, the figure '
  + 'the column shows as “est.”.';

export const OpportunitiesGrid = ({
  accountId, reloadSignal = 0, funnelFacets, appliedFilterChips,
  analyticsOpen = false, onCloseAnalytics, deepLinked = false, currencyMix,
}: {
  accountId?: string;
  currencyMix?: Record<string, number>;
  deepLinked?: boolean;
  reloadSignal?: number;
  funnelFacets?: Record<string, string>;
  appliedFilterChips?: React.ReactNode;
  analyticsOpen?: boolean;
  onCloseAnalytics?: () => void;
} = {}) => {
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();
  const [owners, setOwners] = useState<UserDirectoryItem[]>([]);
  useEffect(() => {
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then(setOwners)
      .catch(() => { });
  }, []);
  const OWNER_FACET = {
    key: 'owner_user_id',
    label: 'Owner',
    options: owners.map((u) => ({ value: u.id, label: u.full_name })),
  };
  const { regions, facet: REGION_FACET } = useRegionFacet();
  const TCV_FACET = {
    key: TCV_FACET_KEY,
    label: 'Expected TCV',
    options: [],
    render: (v: string, onChange: (nv: string) => void) => (
      <AmountFacet
        label="Expected TCV" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Deals"
      />
    ),
    headerBody: (v: string, onChange: (nv: string) => void) => (
      <AmountFacetBody
        label="Expected TCV" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Deals"
      />
    ),
    summarize: (v: string) => summarizeAmount(v, 'USD', 'money'),
  };
  const PROB_FACET = {
    key: PROB_FACET_KEY,
    label: 'Probability',
    options: [],
    render: (v: string, onChange: (nv: string) => void) => (
      <AmountFacet
        label="Probability" value={v} onChange={onChange}
        format="percent" note={PROB_NOTE}
      />
    ),
    headerBody: (v: string, onChange: (nv: string) => void) => (
      <AmountFacetBody
        label="Probability" value={v} onChange={onChange}
        format="percent" note={PROB_NOTE}
      />
    ),
    summarize: (v: string) => summarizeAmount(v, 'USD', 'percent'),
  };
  const BOOKED_FACET = {
    key: BOOKED_FACET_KEY,
    label: 'Closed Amount',
    options: [],
    render: (v: string, onChange: (nv: string) => void) => (
      <AmountFacet
        label="Closed Amount" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Won deals" noteExtra={BOOKED_NOTE}
      />
    ),
    headerBody: (v: string, onChange: (nv: string) => void) => (
      <AmountFacetBody
        label="Closed Amount" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Won deals" noteExtra={BOOKED_NOTE}
      />
    ),
    summarize: (v: string) => summarizeAmount(v, 'USD', 'money'),
  };
  const canDelete = isManagerPlus(user?.role);
  const ownerHiddenByDefault = !isManagerPlus(user?.role);
  const [reloadKey, setReloadKey] = useState(0);
  const [editingOpp, setEditingOpp] = useState<Opportunity | null>(null);
  const invalidateOpportunities = useInvalidateEntity('opportunities');
  const [gridFacets, setGridFacets] = useState<Record<string, string>>({});
  const closeAnalytics = () => { onCloseAnalytics?.(); setGridFacets({}); };
  const gridRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (Object.keys(gridFacets).length > 0) {
      gridRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [gridFacets]);

  const isOpen = (o: Opportunity) => o.stage !== 'closed_won' && o.stage !== 'closed_lost';
  const saveName = async (oppId: string, name: string) => {
    const next = name.trim();
    if (next.length < 3) {
      toast.error('A deal needs a name of at least 3 characters.');
      throw new Error('name required');
    }
    try {
      await OpportunitiesApi.updateDetails(oppId, { name: next });
      toast.success('Deal renamed');
      setReloadKey((k) => k + 1);
      invalidateOpportunities();
    } catch (err) {
      toast.error(formatApiError(err, 'Rename failed'));
      throw err;
    }
  };

  const patchDetails = async (
    oppId: string,
    body: { tcv_amount?: number | null; expected_close_date?: string | null },
  ) => {
    try {
      await OpportunitiesApi.updateDetails(oppId, body);
      toast.success('Deal updated');
      setReloadKey((k) => k + 1);
      invalidateOpportunities();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;
    }
  };

  const canWrite = canWritePipeline(user?.role);
  const editable = (o: Opportunity) => canWrite && isOpen(o);

  const runEdit = async (fn: () => Promise<unknown>, label: string) => {
    try {
      await fn();
      toast.success(`${label} updated`);
      setReloadKey((k) => k + 1);
      invalidateOpportunities();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;
    }
  };

  const STAGE_ORDER = ['qualifying', 'developing', 'proposing', 'closing'];
  const stageOptionsFor = (current: string) => {
    const at = STAGE_ORDER.indexOf(current);
    if (at < 0) return [];
    return STAGE_ORDER
      .filter((_, i) => Math.abs(i - at) <= 1)
      .map((v) => ({ value: v, label: stageLabel(v) }));
  };

  const rowActions = (o: Opportunity, ctx: { refetch: () => void }): RowAction[] => {
    const actions: RowAction[] = [
      { key: 'open', label: 'Open deal', icon: ExternalLink, run: () => navigate(`/deals/${o.id}`) },
    ];
    if (isOpen(o)) {
      actions.push({ key: 'edit', label: 'Edit details', icon: Pencil, run: () => setEditingOpp(o) });
    }
    if (!canDelete && isOpen(o)) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, dividerBefore: true,
        disabled: true,
        disabledReason: 'Managers only. Open the deal and close it as Lost to take it out of your pipeline.',
      });
    }
    if (canDelete) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete opportunity?',
          message: `"${o.name}" will be removed from lists, boards, and reports. This is a soft-delete — recoverable by an admin.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await OpportunitiesApi.delete(o.id);
            toast.success('Opportunity deleted (recoverable)');
            ctx.refetch();
            invalidateOpportunities();
          } catch (err) {
            toast.error(err && typeof err === 'object' && 'message' in err ? String((err as { message?: string }).message) : 'Delete failed');
          }
        },
      });
    }
    return actions;
  };

  const columns: Column<Opportunity>[] = [
    {
      key: 'name', header: 'Opportunity', sortKey: 'name', filterKey: 'name_contains',
      exportField: ['short_id', 'name'],
      maxWidthPx: 400,
      cell: (o) => (editable(o) ? (
        <InlineEditCell
          ariaLabel="deal name"
          value={o.name}
          placeholder="Deal name"
          display={(
            <span className="block min-w-0 truncate font-medium text-foreground" title={o.name}>
              {o.name}
            </span>
          )}
          onSave={(v) => saveName(o.id, v)}
        />
      ) : (
        <span className="block min-w-0 truncate font-medium text-foreground" title={o.name}>
          {o.name}
        </span>
      )),
    },
    {
      key: 'account', header: 'Account', sortKey: 'account', filterKey: 'account_id',
      hideBelow: 'md', exportField: 'account_name', maxWidthPx: 200,
      cell: (o) => (editable(o) ? (
        <InlineEditCell
          ariaLabel="account"
          value={o.accountId ?? ''}
          display={accountDisplay(o)}
          editor={({ value, commit }) => (
            <AccountPicker
              value={value}
              clearable={false}
              onChange={(id) => { if (id) commit(id); }}
            />
          )}
          onSave={(id) => runEdit(
            () => OpportunitiesApi.updateDetails(o.id, { account_id: id }), 'Account')}
        />
      ) : accountDisplay(o)),
    },
    {
      key: 'stage', header: 'Stage', sortKey: 'stage', exportField: ['stage', 'close_outcome'], maxWidthPx: 170,
      cell: (o) => {
        const badge = (
        <LifecycleStateCell
          state={o.stage}
          label={isClosedStage(o.stage) ? closedStageLabel(o.stage, o.wonProvisional) : stageLabel(o.stage)}
          dotClass={STAGE_DOT[o.stage]}
          terminal={isClosedStage(o.stage)}
          tone={o.stage === 'closed_won' && o.wonProvisional ? 'warning' : undefined}
          title={o.wonProvisional ? 'Won provisionally — revenue is not booked until it is finalized' : undefined}
        />
        );
        const options = editable(o) ? stageOptionsFor(o.stage) : [];
        return options.length > 1 ? (
          <InlineEditCell
            type="select"
            ariaLabel="stage"
            value={o.stage}
            options={options}
            display={badge}
            onSave={(v) => runEdit(() => OpportunitiesApi.changeStage(o.id, v), 'Stage')}
          />
        ) : badge;
      },
    },
    {
      key: 'close', header: 'Est. Close', sortKey: 'close_date', filterKey: CLOSE_FACET_KEY,
      hideBelow: 'lg', exportField: 'expected_close_date',
      cell: (o) => (isOpen(o) ? (
        <InlineEditCell
          type="date"
          ariaLabel="expected close date"
          value={(o.expectedClose || '').slice(0, 10)}
          display={o.expectedClose ? formatDate(o.expectedClose) : '—'}
          onSave={(v) => patchDetails(o.id, { expected_close_date: v || null })}
        />
      ) : (o.expectedClose ? formatDate(o.expectedClose) : '—')),
    },
    {
      key: 'tcv', header: 'Expected TCV', align: 'right', sortKey: 'tcv',
      filterKey: TCV_FACET_KEY, exportField: ['tcv_amount', 'tcv_currency'],
      cell: (o) => (isOpen(o) ? (
        <InlineEditCell
          type="number"
          align="right"
          ariaLabel="expected TCV"
          value={o.value ?? 0}
          display={<span className="tabular-nums">{formatCurrency(o.value ?? 0, o.currency)}</span>}
          onSave={(v) => patchDetails(o.id, { tcv_amount: v === '' ? null : Number(v) })}
        />
      ) : (
        <span className="tabular-nums">{formatCurrency(o.value ?? 0, o.currency)}</span>
      )),
    },
    {
      key: 'booked', header: 'Closed Amount', align: 'right', sortKey: 'booked',
      filterKey: BOOKED_FACET_KEY,
      hideBelow: 'lg',
      exportField: ['won_amount', 'won_currency', 'won_amount_source'],
      cell: (o) => {
        if (isOpen(o)) return <span className="text-muted-foreground">—</span>;
        if (o.stage === 'closed_lost') {
          return <span className="text-muted-foreground">—</span>;
        }
        if (o.wonAmount !== undefined) {
          return (
            <span className="tabular-nums font-medium">
              {formatCurrency(o.wonAmount, o.wonCurrency ?? o.currency)}
            </span>
          );
        }
        return (
          <span
            className="tabular-nums text-muted-foreground"
            title="No closed amount was captured — this deal books its pursuit estimate"
          >
            {formatCurrency(o.value ?? 0, o.currency)}
            <span className="ml-1 text-[10px] uppercase">est.</span>
          </span>
        );
      },
    },
    {
      key: 'contact', header: 'Contact', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'primary_contact_id',
      exportField: 'primary_contact_name', maxWidthPx: 200,
      cell: (o) => (editable(o) && o.accountId ? (
        <InlineEditCell
          ariaLabel="primary contact"
          value={o.primaryContactId ?? ''}
          display={o.primaryContactName || '—'}
          editor={({ value, commit }) => (
            <ContactPicker
              accountId={o.accountId ?? null}
              value={value}
              onChange={(id) => commit(id)}
            />
          )}
          onSave={(id) => runEdit(
            () => OpportunitiesApi.updateDetails(
              o.id, { primary_contact_id: id || null }), 'Contact')}
        />
      ) : (o.primaryContactName || '—')),
    },
    {
      key: 'engagement', header: 'Engagement', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'engagement_type', exportField: 'engagement_type', maxWidthPx: 150,
      cell: (o) => {
        const label = o.engagementType ? (ENGAGEMENT_LABEL[o.engagementType] || o.engagementType) : '—';
        return editable(o) ? (
          <InlineEditCell
            type="select"
            ariaLabel="engagement type"
            value={o.engagementType ?? ''}
            options={ENGAGEMENT_FACET.options}
            display={label}
            onSave={(v) => runEdit(
              () => OpportunitiesApi.updateDetails(o.id, { engagement_type: v }), 'Engagement')}
          />
        ) : label;
      },
    },
    {
      key: 'prob', header: 'Prob.', align: 'right', sortKey: 'probability',
      filterKey: PROB_FACET_KEY,
      hideBelow: 'lg', exportField: 'probability_pct',
      cell: (o) => {
        const label = <span className="tabular-nums">{o.probability ?? 0}%</span>;
        return editable(o) ? (
          <InlineEditCell
            type="number"
            align="right"
            ariaLabel="probability"
            value={o.probability ?? 0}
            display={label}
            onSave={(v) => runEdit(
              () => OpportunitiesApi.changeProbability(o.id, Number(v || 0)), 'Probability')}
          />
        ) : label;
      },
    },
    {
      key: 'heat', header: 'Deal Heat', sortKey: 'heat', hideBelow: 'lg', defaultHidden: true, exportField: 'heat', maxWidthPx: 160,
      cell: (o) => o.heat ? (
        <span className="inline-flex items-center gap-2 whitespace-nowrap text-xs font-medium capitalize text-foreground/80">
          <HeatMeter heat={o.heat} /> {o.heat}
        </span>
      ) : '—',
    },
    {
      key: 'region', header: 'Region', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      cell: (o) => (editable(o) && regions.length > 0 ? (
        <InlineEditCell
          type="select"
          ariaLabel="region"
          value={o.regionId ?? ''}
          options={regions.map((r) => ({ value: r.id, label: r.name }))}
          display={o.region || '—'}
          onSave={(v) => runEdit(
            () => OpportunitiesApi.updateDetails(o.id, { region_id: v }), 'Region')}
        />
      ) : (o.region || '—')),
    },
    {
      key: 'owner', header: 'Owner', sortKey: 'owner',
      hideBelow: 'lg', defaultHidden: ownerHiddenByDefault,
      filterKey: 'owner_user_id', exportField: 'owner_name', maxWidthPx: 180,
      cell: (o) => (editable(o) && canDelete && owners.length > 0 ? (
        <InlineEditCell
          ariaLabel="owner"
          value={o.ownerUserId ?? ''}
          display={o.owner || '—'}
          editor={({ value, commit }) => (
            <UserPicker
              value={value}
              clearable={false}
              onChange={(id) => { if (id) commit(id); }}
            />
          )}
          onSave={(v) => runEdit(
            () => OpportunitiesApi.reassign(o.id, { new_owner_user_id: v }), 'Owner')}
        />
      ) : (o.owner || '—')),
    },
    {
      key: 'created', header: 'Created', sortKey: 'created', hideBelow: 'xl',
      exportField: 'created_at', maxWidthPx: 140,
      cell: (o) => (o.createdAt
        ? <span className="whitespace-nowrap" title={o.createdAt}>{formatDate(o.createdAt)}</span>
        : '—'),
    },
  ];

  const toApiParams = ({ q, sort, order, facets, dateFrom, dateTo }: GridFilterState) => {
    const closeRange = decodeDateFacet(facets[CLOSE_FACET_KEY]);
    const stageVals = (facets.stage || '').split(',').filter(Boolean);
    const openStages = stageVals.filter((v) => !OUTCOME_VALUES.has(v));
    const outcomes = stageVals.filter((v) => OUTCOME_VALUES.has(v));
    return {
      q: q || undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      name_contains: facets.name_contains || undefined,
      account_contains: facets.account_contains || undefined,
      account_id: accountId || facets.account_id || undefined,
      stage: openStages.length ? openStages.join(',') : undefined,
      open_only: openStages.length || facets.open_only ? true : undefined,
      close_outcome: outcomes.length ? outcomes.join(',') : undefined,
      owner_user_id: facets.owner_user_id || undefined,
      heat: facets.heat || undefined,
      engagement_type: facets.engagement_type || undefined,
      region_id: facets.region_id || undefined,
      primary_contact_id: facets.primary_contact_id || undefined,
      service_offering_id: facets.service_offering_id || undefined,
      has_promise: facets.has_promise === 'true' ? true : facets.has_promise === 'false' ? false : undefined,
      tcv_min: decodeAmount(facets[TCV_FACET_KEY]).min,
      tcv_max: decodeAmount(facets[TCV_FACET_KEY]).max,
      prob_min: decodeAmount(facets[PROB_FACET_KEY]).min,
      prob_max: decodeAmount(facets[PROB_FACET_KEY]).max,
      booked_min: decodeAmount(facets[BOOKED_FACET_KEY]).min,
      booked_max: decodeAmount(facets[BOOKED_FACET_KEY]).max,
      close_date_from: facets.close_date_from || closeRange.from || undefined,
      close_date_to:
        facets.close_date_to || (closeRange.to ? dayAfter(closeRange.to) : undefined),
      outcome_from: facets.outcome_from || undefined,
      outcome_to: facets.outcome_to || undefined,
      sort, order,
    };
  };

  return (
    <>
    {analyticsOpen && (
      <div className="mb-3">
        <OpportunityAnalyticsDrawer
          open
          onClose={closeAnalytics}
          onOpen={(id) => navigate(`/deals/${id}`)}
          onFilterGrid={setGridFacets}
          gridFacets={gridFacets}
        />
      </div>
    )}
    <div ref={gridRef}>
    <EntityGrid<Opportunity>
      queryKey={['opportunities', 'grid', accountId ?? '', reloadKey, reloadSignal]}
      columns={columns}
      defaultSort={{ key: 'close_date', order: 'asc' }}
      pageSize={PAGE_SIZE}
      dateRangeLabel="Created"
      facets={[STAGE_FACET, OWNER_FACET, NAME_TEXT_FACET, ACCOUNT_MULTI_FACET, CONTACT_MULTI_FACET, CLOSE_FACET, TCV_FACET, BOOKED_FACET, PROB_FACET, HEAT_FACET, ENGAGEMENT_FACET, REGION_FACET, HAS_PROMISE_FACET]}
      externalFacets={{ ...gridFacets, ...(funnelFacets ?? {}) }}
      toolbarActions={appliedFilterChips}
      searchPlaceholder="Filter by keyword…"
      emptyTitle="No opportunities"
      emptyMessage="Nothing matches this filter. Clear the keyword or create a new opportunity."
      rowKey={(o) => o.id}
      onRowClick={(o) => navigate(`/deals/${o.id}`, returnToState(location))}
      rowActions={(o, ctx) => <RowActionsMenu actions={rowActions(o, ctx)} />}
      selectable={canDelete}
      bulkActions={({ keys, clear, refetch }) => (
        <BulkDeleteAction
          keys={keys} clear={clear} refetch={refetch} noun="opportunity" entityKey="opportunities"
          del={OpportunitiesApi.bulkDelete} restore={OpportunitiesApi.bulkRestore}
        />
      )}
      exportDataset="opportunities"
      exportParams={toApiParams}
      savedViewsEntity="opportunities"
      savedViewsNoun="opportunities"
      deepLinked={deepLinked}
      fetchPage={async ({ page, pageSize, ...filters }) => {
        const r = (await OpportunitiesApi.list({
          ...toApiParams(filters), page, page_size: pageSize,
        })) as { items: Record<string, unknown>[]; total: number };
        return { rows: (r.items ?? []).map(toOpportunity), total: r.total ?? 0 };
      }}
    />
    </div>
    <EditDealDrawer
      open={!!editingOpp}
      opportunity={editingOpp}
      onClose={() => setEditingOpp(null)}
      onSaved={() => { setEditingOpp(null); setReloadKey((k) => k + 1); invalidateOpportunities(); }}
    />
    </>
  );
};

export default OpportunitiesGrid;
