import { useEffect, useState } from 'react';
import { ExternalLink, Pencil, Power, PowerOff, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import {
  useRegionFacet,
  EntityGrid, AmountFacet, decodeAmount,
  type Column, type GridFilterState,
} from '@/components/enterprise';
import { EntityMultiFacet, describeSelection } from '@/components/enterprise';
import { searchAccountFacet, resolveAccountFacet } from '@/components/pickers';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { BulkDeleteAction } from '@/components/shared/BulkDeleteAction';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { AccountEditDrawer } from '@/components/accounts/AccountEditDrawer';
import {
  Accounts as AccountsApi, Users as UsersApi,
  IndustryTypes as IndustryTypesApi, type UserDirectoryItem,
} from '@/lib/api/endpoints';
import { formatCurrency, formatDate, formatDateTime } from '@/lib/format';
import { formatApiError } from '@/lib/api/formatError';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { canWritePipeline, isManagerPlus } from '@/lib/roles';
import { useAuth } from '@/contexts/AuthContext';

type Row = {
  id: string;
  name: string;
  region_id: string | null;
  region_name: string | null;
  industry: string | null;
  industry_type_id: string | null;
  account_status: string | null;
  contacts_count: number;
  open_opportunities: number;
  won_opportunities?: number;
  lost_opportunities?: number;
  total_open_tcv: string;
  public_revenue_usd?: string | null;
  created_at: string | null;
  last_activity_at: string | null;
};

const STATUS_TONE: Record<string, string> = {
  active_customer: 'bg-success/10 text-success',
  prospect: 'bg-info/10 text-info',
  churned: 'bg-destructive/10 text-destructive',
  dormant: 'bg-muted text-muted-foreground',
};
const statusLabel = (s: string | null) =>
  (s || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) || '—';

const REVENUE_FACET_KEY = 'revenue_range';
const REVENUE_FACET = {
  key: REVENUE_FACET_KEY,
  label: 'Revenue',
  options: [],
  render: (v: string, onChange: (nv: string) => void) => (
    <AmountFacet label="Revenue" value={v} onChange={onChange} noun="Accounts" />
  ),
};

const STATUS_FACET = {
  key: 'status',
  label: 'Status',
  options: [
    { value: 'prospect', label: 'Prospect' },
    { value: 'active_customer', label: 'Active Customer' },
    { value: 'inactive', label: 'Inactive' },
    { value: 'lost', label: 'Lost' },
    { value: 'do_not_pursue', label: 'Do Not Pursue' },
  ],
};

const ACCOUNT_MULTI_FACET = {
  key: 'id',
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

export const AccountsGrid = ({ onOpen }: { onOpen: (id: string) => void }) => {
  const { user } = useAuth();
  const canManage = isManagerPlus(user?.role);
  const canWrite = canWritePipeline(user?.role);
  const [reloadKey, setReloadKey] = useState(0);
  const invalidateAccounts = useInvalidateEntity('accounts');
  const [editingAccountId, setEditingAccountId] = useState<string | null>(null);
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
  const [industryTypes, setIndustryTypes] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => {
    IndustryTypesApi.list()
      .then((rs) => setIndustryTypes(rs.map((r) => ({ id: r.id, name: r.name }))))
      .catch(() => { });
  }, []);
  const INDUSTRY_FACET = {
    key: 'industry_type_id',
    label: 'Industry',
    options: industryTypes.map((i) => ({ value: i.id, label: i.name })),
  };

  const saveName = async (accountId: string, name: string) => {
    if (!name.trim()) {
      toast.error('An account needs a name.');
      throw new Error('name required');
    }
    try {
      await AccountsApi.update(accountId, { name: name.trim() });
      toast.success('Account renamed');
      setReloadKey((k) => k + 1);
      invalidateAccounts();
    } catch (err) {
      toast.error(formatApiError(err, 'Rename failed'));
      throw err;
    }
  };

  const saveRegion = async (accountId: string, regionId: string) => {
    if (!regionId) return;
    try {
      await AccountsApi.update(accountId, { region_id: regionId });
      toast.success('Region updated');
      setReloadKey((k) => k + 1);
      invalidateAccounts();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;
    }
  };

  const saveIndustry = async (accountId: string, v: string) => {
    try {
      await AccountsApi.update(accountId, { industry_type_id: v || null });
      toast.success('Account updated');
      setReloadKey((k) => k + 1);
      invalidateAccounts();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;
    }
  };

  const rowActions = (r: Row, ctx: { refetch: () => void }): RowAction[] => {
    const actions: RowAction[] = [
      { key: 'open', label: 'Open account', icon: ExternalLink, run: () => onOpen(r.id) },
      { key: 'edit', label: 'Edit details', icon: Pencil, run: () => setEditingAccountId(r.id) },
    ];
    if (!canManage) return actions;
    const inactive = r.account_status === 'inactive';
    actions.push(inactive
      ? {
          key: 'reactivate', label: 'Reactivate', icon: Power, dividerBefore: true,
          run: async () => {
            try { await AccountsApi.reactivate(r.id); toast.success('Account reactivated'); ctx.refetch(); invalidateAccounts(); }
            catch (err) { toast.error(formatApiError(err, 'Reactivate failed')); }
          },
        }
      : {
          key: 'deactivate', label: 'Deactivate', icon: PowerOff, dividerBefore: true,
          confirm: {
            title: 'Deactivate account?',
            message: `"${r.name}" will be marked inactive (reversible — reactivate any time).`,
            confirmLabel: 'Deactivate',
          },
          run: async () => {
            try { await AccountsApi.deactivate(r.id); toast.success('Account deactivated'); ctx.refetch(); invalidateAccounts(); }
            catch (err) { toast.error(formatApiError(err, 'Deactivate failed')); }
          },
        });
    actions.push({
      key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger',
      confirm: {
        title: 'Delete account?',
        message: `"${r.name}" will be removed from lists and reports. Soft-delete — recoverable, and it never touches revenue history.`,
        confirmLabel: 'Delete', tone: 'danger',
      },
      run: async () => {
        try { await AccountsApi.remove(r.id); toast.success('Account deleted (recoverable)'); ctx.refetch(); invalidateAccounts(); }
        catch (err) { toast.error(formatApiError(err, 'Delete failed')); }
      },
    });
    return actions;
  };

  const columns: Column<Row>[] = [
    {
      key: 'name', header: 'Account', sortKey: 'name', filterKey: 'id',
      exportField: 'name',
      maxWidthPx: 360,
      cell: (r) => {
        const display = <span className="block min-w-0 truncate font-medium text-foreground" title={r.name}>{r.name}</span>;
        return canWrite ? (
          <InlineEditCell
            ariaLabel="account name"
            value={r.name}
            display={display}
            placeholder="Account name"
            onSave={(v) => saveName(r.id, v)}
          />
        ) : display;
      },
    },
    {
      key: 'region', header: 'Region', hideBelow: 'lg', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      cell: (r) => (canWrite && regions.length > 0 ? (
        <InlineEditCell
          type="select"
          ariaLabel="region"
          value={r.region_id ?? ''}
          options={regions.map((x) => ({ value: x.id, label: x.name }))}
          display={r.region_name || '—'}
          onSave={(v) => saveRegion(r.id, v)}
        />
      ) : (r.region_name || '—')),
    },
    {
      key: 'industry', header: 'Industry', filterKey: 'industry_type_id',
      hideBelow: 'xl', defaultHidden: true, exportField: 'industry', maxWidthPx: 200,
      cell: (r) => (canWrite && industryTypes.length > 0 ? (
        <InlineEditCell
          type="select"
          ariaLabel="industry"
          value={r.industry_type_id ?? ''}
          options={[{ value: '', label: '—' },
                   ...industryTypes.map((x) => ({ value: x.id, label: x.name }))]}
          display={r.industry || '—'}
          onSave={(v) => saveIndustry(r.id, v)}
        />
      ) : (r.industry || '—')),
    },
    {
      key: 'status', header: 'Status', sortKey: 'status', exportField: 'account_status', maxWidthPx: 150,
      cell: (r) => <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_TONE[r.account_status || ''] || 'bg-muted text-muted-foreground'}`}>{statusLabel(r.account_status)}</span>,
    },
    { key: 'contacts', header: 'Contacts', align: 'right', hideBelow: 'xl', defaultHidden: true, exportField: 'contacts_count', cell: (r) => <span className="tabular-nums">{r.contacts_count}</span> },
    { key: 'opps', header: 'Open Opps', align: 'right', hideBelow: 'lg', exportField: 'open_opportunities', cell: (r) => <span className="tabular-nums">{r.open_opportunities}</span> },
    { key: 'won', header: 'Won', align: 'right', hideBelow: 'lg', exportField: 'won_opportunities', cell: (r) => <span className="tabular-nums text-emerald-600 dark:text-emerald-400">{r.won_opportunities ?? 0}</span> },
    { key: 'lost', header: 'Lost', align: 'right', hideBelow: 'lg', exportField: 'lost_opportunities', cell: (r) => <span className={`tabular-nums ${r.lost_opportunities ? 'text-destructive' : 'text-muted-foreground'}`}>{r.lost_opportunities ?? 0}</span> },
    { key: 'tcv', header: 'Open TCV', align: 'right', exportField: 'total_open_tcv', cell: (r) => <span className="tabular-nums">{formatCurrency(Number(r.total_open_tcv || 0))}</span> },
    {
      key: 'revenue', header: 'Revenue', align: 'right', hideBelow: 'lg',
      defaultHidden: true, exportField: 'public_revenue_usd',
      cell: (r) => (r.public_revenue_usd
        ? <span className="tabular-nums">{formatCurrency(Number(r.public_revenue_usd))}</span>
        : <span className="text-muted-foreground">—</span>),
    },
    { key: 'created', header: 'Created', sortKey: 'created', hideBelow: 'xl', defaultHidden: true, exportField: 'created_at', cell: (r) => (r.created_at ? formatDateTime(r.created_at) : '—') },
    { key: 'last', header: 'Last Activity', hideBelow: 'lg', exportField: 'last_activity_at', cell: (r) => (r.last_activity_at ? formatDateTime(r.last_activity_at) : '—') },
  ];

  const toApiParams = ({ q, sort, order, dateFrom, dateTo, facets }: GridFilterState) => ({
    revenue_min: decodeAmount(facets[REVENUE_FACET_KEY]).min,
    revenue_max: decodeAmount(facets[REVENUE_FACET_KEY]).max,
    q: q || undefined, sort, order,
    date_from: dateFrom || undefined, date_to: dateTo || undefined,
    status: facets.status || undefined,
    owner_user_id: facets.owner_user_id || undefined,
    region_id: facets.region_id || undefined,
    id: facets.id || undefined,
    industry_type_id: facets.industry_type_id || undefined,
  });

  return (
    <>
    <EntityGrid<Row>
      queryKey={['accounts', 'grid', reloadKey]}
      columns={columns}
      defaultSort={{ key: 'created', order: 'desc' }}
      dateRangeLabel="Created"
      facets={[STATUS_FACET, OWNER_FACET, ACCOUNT_MULTI_FACET, REVENUE_FACET, REGION_FACET, INDUSTRY_FACET]}
      searchPlaceholder="Filter accounts…"
      emptyTitle="No accounts"
      emptyMessage="Nothing matches this filter."
      rowKey={(r) => r.id}
      onRowClick={(r) => onOpen(r.id)}
      rowActions={(r, ctx) => <RowActionsMenu actions={rowActions(r, ctx)} />}
      selectable={canManage}
      bulkActions={({ keys, clear, refetch }) => (
        <BulkDeleteAction
          keys={keys} clear={clear} refetch={refetch} noun="account" entityKey="accounts"
          del={AccountsApi.bulkDelete} restore={AccountsApi.bulkRestore}
        />
      )}
      exportDataset="accounts"
      savedViewsEntity="accounts"
      savedViewsNoun="accounts"
      exportParams={toApiParams}
      fetchPage={async ({ page, pageSize, ...filters }) => {
        const r = (await AccountsApi.list({
          ...toApiParams(filters), page, page_size: pageSize,
        })) as { items: Row[]; total: number };
        return { rows: r.items ?? [], total: r.total ?? 0 };
      }}
    />
    <AccountEditDrawer
      open={!!editingAccountId}
      accountId={editingAccountId}
      onClose={() => setEditingAccountId(null)}
      onSaved={() => { setEditingAccountId(null); setReloadKey((k) => k + 1); invalidateAccounts(); }}
    />
    </>
  );
};

export default AccountsGrid;
