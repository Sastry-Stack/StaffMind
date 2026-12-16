/**
 * AccountsGrid — the clean Accounts listing on the shared EntityGrid.
 * Keyword + column sort + a Created date-range quick-filter + CSV export.
 * Row → the page's grand Account detail (via onOpen).
 */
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
  /** Region UUID — AccountResponse has always returned it; the row type never
   *  declared it, so the inline Region editor had nothing to seed its select
   *  with (region_name alone can't identify which option is current). */
  region_id: string | null;
  region_name: string | null;
  /** Resolved display name (AccountResponse.industry). */
  industry: string | null;
  /** Catalog FK — what the inline select binds to (UAT fix 2026-08-25). */
  industry_type_id: string | null;
  account_status: string | null;
  contacts_count: number;
  open_opportunities: number;
  won_opportunities?: number;
  lost_opportunities?: number;
  total_open_tcv: string;
  /** The company's own published revenue (AccountResponse serialises the
   *  NUMERIC as a string). Distinct from total_open_tcv, which aggregates the
   *  account's OPEN pipeline -- these are two different numbers and the grid
   *  now shows both, because the Revenue filter needs its column. */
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

// AccountStatus enum (src/models/account.py) — server-side status filter values.
// Public-revenue range. `render` because this is not a select -- AmountFacet is
// the ONE amount control (rule 12). Unlike a deal or a lead, this column has no
// currency sibling: public_revenue_usd carries its unit in its own name, so the
// note can state USD flatly rather than hedging.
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
  // The Accounts grid filtering ITSELF, by id. `name_contains` stayed as the
  // toolbar keyword box - this answers the different question "show me these
  // specific companies", which text never could.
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
  // Accounts are pipeline records — PIPELINE_WRITE_ROLES server-side. Without
  // this the inline editors showed a pencil to read-only roles that would 403
  // on save (the same defect the Leads grid had before it was gated).
  const canWrite = canWritePipeline(user?.role);
  // Bumped after an inline save so the grid refetches server truth.
  const [reloadKey, setReloadKey] = useState(0);
  // Every grid-local mutation below only refetches THIS grid's own query —
  // invalidate the page-level ['accounts','list'] query too, or the header
  // count / filter chips go stale (found live).
  const invalidateAccounts = useInvalidateEntity('accounts');
  // Row-action "Edit details" — the SAME AccountEditDrawer the record page
  // uses, so a manager can fix a field (e.g. Region) without leaving the grid.
  const [editingAccountId, setEditingAccountId] = useState<string | null>(null);
  // Owner filter — fetched once for the Filters picker. A rep is correctly
  // denied the full directory (sales_manager+ gated); suppressErrorToast
  // keeps that anticipated 403 from popping a scary "Permission denied"
  // toast on an ordinary page load — the filter just stays empty for them.
  const [owners, setOwners] = useState<UserDirectoryItem[]>([]);
  useEffect(() => {
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then(setOwners)
      .catch(() => { /* owner filter stays empty */ });
  }, []);
  const OWNER_FACET = {
    key: 'owner_user_id',
    label: 'Owner',
    options: owners.map((u) => ({ value: u.id, label: u.full_name })),
  };
  // Region filter + the Region column's inline-edit options, from the ONE
  // shared facet (rule 12) — not a per-grid copy of the same fetch.
  const { regions, facet: REGION_FACET } = useRegionFacet();
  // Industry catalog (UAT fix 2026-08-25) — powers the inline-edit select.
  // Includes inactive rows so a row already on a retired industry can still
  // show its current value (same reasoning as loadIndustryTypesFor).
  const [industryTypes, setIndustryTypes] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => {
    IndustryTypesApi.list()
      .then((rs) => setIndustryTypes(rs.map((r) => ({ id: r.id, name: r.name }))))
      .catch(() => { /* stays empty — the cell then renders read-only text */ });
  }, []);
  // Industry is a CATALOGUE, so unlike Account it is enumerable and gets the
  // plain checklist. It had no filter at all before 2026-11-18 — the column
  // showed a sort arrow and nothing else. Reuses the list already loaded for
  // the inline-edit select rather than fetching it twice.
  const INDUSTRY_FACET = {
    key: 'industry_type_id',
    label: 'Industry',
    options: industryTypes.map((i) => ({ value: i.id, label: i.name })),
  };

  // Inline edit (safe scalar): industry via the existing PATCH /accounts/{id}.
  // Name is deliberately NOT inline-editable — it is the account's identity
  // (dedup + normalized_name) and belongs to the record page's edit form.
  const saveName = async (accountId: string, name: string) => {
    // name is NOT NULL and min_length=1 server-side; an empty box is a slip,
    // not an instruction to blank the account, so it never leaves the client.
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
      throw err;  // keeps the cell open + red — see the inline-edit contract
    }
  };

  const saveRegion = async (accountId: string, regionId: string) => {
    // The COLUMN is nullable since 0077 (an imported account may carry no
    // territory), but a person editing one may not blank it: `AccountUpdate`
    // requires a region, and an empty inline select is a mis-click far more
    // often than an intention. Set it, or leave it as it is.
    if (!regionId) return;
    try {
      await AccountsApi.update(accountId, { region_id: regionId });
      toast.success('Region updated');
      setReloadKey((k) => k + 1);
      invalidateAccounts();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;  // keeps the cell open + red — see the inline-edit contract
    }
  };

  const saveIndustry = async (accountId: string, v: string) => {
    try {
      // UAT fix 2026-08-25: sends the catalog id, not free text. `v` is '' when
      // the "—" option is picked, which clears the industry (the column is
      // nullable, unlike region_id above).
      await AccountsApi.update(accountId, { industry_type_id: v || null });
      toast.success('Account updated');
      setReloadKey((k) => k + 1);
      invalidateAccounts();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      // Rethrow so the cell STAYS OPEN and turns red with what was typed
      // still in it (InlineEditCell.settle). Swallowing here closed the editor
      // and reverted the value, leaving a toast that pointed at a cell no
      // longer showing the rejected input — nothing the user could act on.
      throw err;
    }
  };

  // Per-row lifecycle (Accounts is the reference — the only business record
  // with a real active/inactive state). Deactivate⇄Reactivate is a reversible
  // status flip; Delete is a recoverable soft-delete. Both manager+ (the UI
  // subset of the server gate — owners can still deactivate from the record).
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
      // Widened to show the whole name. These columns are the thing a person
      // scans a list for, and they were the ones being cut.
      maxWidthPx: 360,
      cell: (r) => {
        const display = <span className="block min-w-0 truncate font-medium text-foreground" title={r.name}>{r.name}</span>;
        // The server already guards renames: AccountService.update recomputes
        // `normalized_name` and runs the SAME exact-match dedup as create, so a
        // rename onto an existing account is a 409 rather than a silent
        // duplicate. That refusal now keeps the cell open and red with the
        // typed name still in it, which is the whole point of routing it
        // through the shared editor rather than a bespoke one.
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
      // Options are the catalogue the Region FILTER already loaded — no second
      // fetch, and an empty catalogue means no editor rather than a blank list.
      // The server still enforces Iron Rule 4: a region-scoped actor cannot
      // move an account into a region outside their scope.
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
      // `sortKey` dropped (UAT fix 2026-08-25): industry is now a catalog FK,
      // so the server can no longer sort by it without a join — see
      // AccountService._SORT_COLUMNS. Offering a sort the API ignores is worse
      // than not offering one.
      key: 'industry', header: 'Industry', filterKey: 'industry_type_id',
      hideBelow: 'xl', defaultHidden: true, exportField: 'industry', maxWidthPx: 200,
      // Same write gate as Region — this editor previously showed its pencil to
      // every role, including ones the server would refuse. A SELECT over the
      // catalog now, not free text: the whole point of the fix is that the two
      // capture paths (grid + form) can't produce different spellings.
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
    // Closed history (2026-08-04) — won/lost counts per account, visible by
    // default: post-D365-import most account books are closed deals.
    { key: 'won', header: 'Won', align: 'right', hideBelow: 'lg', exportField: 'won_opportunities', cell: (r) => <span className="tabular-nums text-emerald-600 dark:text-emerald-400">{r.won_opportunities ?? 0}</span> },
    { key: 'lost', header: 'Lost', align: 'right', hideBelow: 'lg', exportField: 'lost_opportunities', cell: (r) => <span className={`tabular-nums ${r.lost_opportunities ? 'text-destructive' : 'text-muted-foreground'}`}>{r.lost_opportunities ?? 0}</span> },
    { key: 'tcv', header: 'Open TCV', align: 'right', exportField: 'total_open_tcv', cell: (r) => <span className="tabular-nums">{formatCurrency(Number(r.total_open_tcv || 0))}</span> },
    // The company's own published revenue -- NOT an aggregate over its deals
    // (that is 'Open TCV' above). It exists on the grid because the Revenue
    // filter needs something visible to filter: a filter on a value the user
    // cannot see, and cannot get into the export, is a half-cooked surface
    // (rule 11). defaultHidden so density is unchanged until someone asks for
    // it in Columns, and exportField so hiding it also drops it from the file.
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

  // The ONE place the grid's filter state becomes accounts API params. Used by
  // both the page fetch and the export, so a filtered download can never
  // disagree with the filtered list (rule 12).
  const toApiParams = ({ q, sort, order, dateFrom, dateTo, facets }: GridFilterState) => ({
    // No `name_contains` here. The Name column's funnel is the SEARCHABLE
    // account picker (`filterKey: 'id'`), which answers "show me these
    // companies" by name and is the one control the column has. A
    // `name_contains` line sat here for a while sourcing `facets.name_contains`
    // — a key no facet declares, so it was permanently undefined: a filter the
    // API supports, the UI advertised in code, and no user could ever set.
    // Re-adding it means REPLACING the picker, not sitting beside it: a column
    // has exactly one `filterKey`.
    // Public-revenue range -> the two INCLUSIVE bounds the API takes (see
    // AmountFacet). Shared decoder so fetch and export agree.
    revenue_min: decodeAmount(facets[REVENUE_FACET_KEY]).min,
    revenue_max: decodeAmount(facets[REVENUE_FACET_KEY]).max,
    q: q || undefined, sort, order,
    date_from: dateFrom || undefined, date_to: dateTo || undefined,
    status: facets.status || undefined,
    owner_user_id: facets.owner_user_id || undefined,
    region_id: facets.region_id || undefined,
    // The grid filtering ITSELF by account id, and the new Industry facet.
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
