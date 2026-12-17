import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ExternalLink, Pencil, Trash2, ArrowRight, Check, X } from 'lucide-react';
import { toast } from 'sonner';

import {
  EntityGrid, AmountFacet, AmountFacetBody, decodeAmount, summarizeAmount, TextFilterBody,
  type Column, type GridFilterState,
} from '@/components/enterprise';
import { EntityMultiFacet, describeSelection } from '@/components/enterprise';
import { useRegionFacet } from '@/components/enterprise';
import {
  searchAccountFacet, resolveAccountFacet,
  searchContactFacet, resolveContactFacet,
} from '@/components/pickers';
import { LifecycleStateCell } from '@/components/shared/LifecycleStateCell';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { BulkDeleteAction } from '@/components/shared/BulkDeleteAction';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { AccountPicker, UserPicker } from '@/components/pickers';
import { LeadEditDrawer } from '@/components/leads/LeadEditDrawer';
import { LeadAnalyticsDrawer } from '@/components/leads/LeadAnalyticsDrawer';
import { Leads as LeadsApi, Users as UsersApi, LeadSources as LeadSourcesApi, type UserDirectoryItem } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { formatCurrency, formatDate, formatDateTime, type Currency } from '@/lib/format';
import { nextStepFor } from '@/lib/leadNextStep';
import { canWriteLeads, isManagerPlus } from '@/lib/roles';
import { useAuth } from '@/contexts/AuthContext';

type Row = {
  id: string;
  subject: string;
  source_channel: string | null;
  status: string;
  mql_status: string | null;
  sql_status: string | null;
  converted_opportunity_id: string | null;
  account_id: string | null;
  account_name: string | null;
  owner_user_id: string | null;
  owner_name: string | null;
  region_id: string | null;
  region_name: string | null;
  primary_contact_id: string | null;
  primary_contact_name: string | null;
  contact_first_name: string | null;
  contact_last_name: string | null;
  contact_email: string | null;
  estimated_value: string | null;
  currency: string | null;
  created_at: string | null;
  is_deleted?: boolean;
};

const NEXT_STEP_TONE: Record<string, string> = {
  primary: 'bg-primary/10 text-primary',
  success: 'bg-success/10 text-success',
  muted: 'bg-muted text-muted-foreground',
};

const humanize = (s: string | null | undefined) =>
  (s || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) || '—';

const NEEDS_ATTENTION_STALE_DAYS = 7;
const needsAttention = (r: Row): boolean => {
  if (r.status === 'converted' || r.status === 'disqualified') return false;
  if (r.sql_status === 'pending') return true;
  if (!r.created_at) return false;
  const ms = Date.parse(r.created_at);
  return Number.isFinite(ms) && (Date.now() - ms) / 86_400_000 >= NEEDS_ATTENTION_STALE_DAYS;
};

const STATUS_DOT: Record<string, string> = {
  new: 'bg-info',
  attempting_contact: 'bg-warning',
  engaged: 'bg-warning',
  qualified: 'bg-success',
  converted: 'bg-primary',
  disqualified: 'bg-destructive',
};

const isTerminalStatus = (s: string) => s === 'converted' || s === 'disqualified';

const STATUS_FACET = {
  key: 'status',
  label: 'Status',
  options: [
    { value: 'new', label: 'New' },
    { value: 'attempting_contact', label: 'Attempting Contact' },
    { value: 'engaged', label: 'Engaged' },
    { value: 'qualified', label: 'Qualified' },
    { value: 'converted', label: 'Converted' },
    { value: 'disqualified', label: 'Disqualified' },
  ],
};

const VALUE_FACET_KEY = 'value_range';
const VALUE_FACET = {
  key: VALUE_FACET_KEY,
  label: 'Est. Value',
  options: [],
  render: (v: string, onChange: (nv: string) => void) => (
    <AmountFacet label="Est. Value" value={v} onChange={onChange} noun="Leads" />
  ),
  headerBody: (v: string, onChange: (nv: string) => void) => (
    <AmountFacetBody label="Est. Value" value={v} onChange={onChange} noun="Leads" />
  ),
  summarize: (v: string) => summarizeAmount(v, 'USD', 'money'),
};

const SUBJECT_TEXT_FACET = {
  key: 'subject_contains',
  label: 'Lead',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Lead contains…" />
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

const CONTACT_TEXT_FACET = {
  key: 'contact_contains',
  label: 'Contact',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Person contains…" />
  ),
  summarize: (v: string) => `contains “${v}”`,
};

const CONTACT_MULTI_FACET = {
  key: 'primary_contact_id',
  label: 'Linked contact',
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

const MQL_STATUS_FACET = {
  key: 'mql_status',
  label: 'MQL status',
  options: [
    { value: 'pending', label: 'Pending' },
    { value: 'agent_recommended', label: 'Agent recommended' },
    { value: 'approved', label: 'Approved' },
    { value: 'rejected', label: 'Rejected' },
    { value: 'not_applicable', label: 'Not applicable' },
  ],
};
const SQL_STATUS_FACET = {
  key: 'sql_status',
  label: 'SQL status',
  options: [
    { value: 'pending', label: 'Pending' },
    { value: 'approved', label: 'Approved' },
    { value: 'rejected', label: 'Rejected' },
  ],
};

export const LeadsGrid = ({
  onOpen, reloadSignal = 0, funnelFacets, analyticsOpen = false, onCloseAnalytics,
  deepLinked = false,
}: {
  onOpen: (id: string) => void;
  deepLinked?: boolean;
  reloadSignal?: number;
  funnelFacets?: Record<string, string>;
  analyticsOpen?: boolean;
  onCloseAnalytics?: () => void;
}) => {
  const { user } = useAuth();
  const navigate = useNavigate();
  const canDelete = isManagerPlus(user?.role);
  const ownerHiddenByDefault = !isManagerPlus(user?.role);
  const [reloadKey, setReloadKey] = useState(0);
  const invalidateLeads = useInvalidateEntity('leads');
  const [editingLeadId, setEditingLeadId] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Row | null>(null);
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof LeadsApi.removalPreview>> | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [attnCount, setAttnCount] = useState<number | null>(null);
  const [gridFacets, setGridFacets] = useState<Record<string, string>>({});
  const closeAnalytics = () => { onCloseAnalytics?.(); setGridFacets({}); };
  const gridRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (Object.keys(gridFacets).length > 0) {
      gridRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [gridFacets]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const snap = (await LeadsApi.list({ page_size: 200, include_terminal: false })) as { items: Row[] };
        if (!cancelled) setAttnCount((snap.items ?? []).filter(needsAttention).length);
      } catch { if (!cancelled) setAttnCount(null); }
    })();
    return () => { cancelled = true; };
  }, [reloadSignal, reloadKey]);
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
  const [sources, setSources] = useState<{ code: string; label: string }[]>([]);
  useEffect(() => {
    LeadSourcesApi.list()
      .then((rows) => setSources(rows.filter((r) => r.is_active).map((r) => ({ code: r.code, label: r.label }))))
      .catch(() => { });
  }, []);
  const SOURCE_FACET = {
    key: 'source_channel',
    label: 'Source',
    options: sources.map((s) => ({ value: s.code, label: s.label })),
  };
  const { facet: REGION_FACET } = useRegionFacet();

  const canWrite = canWriteLeads(user?.role);
  const canEditRow = (r: Row) => canWrite && !isTerminalStatus(r.status);

  const saveField = async (
    leadId: string, patch: Record<string, unknown>, label: string,
  ) => {
    try {
      await LeadsApi.update(leadId, patch as Parameters<typeof LeadsApi.update>[1]);
      toast.success(`${label} updated`);
      setReloadKey((k) => k + 1);
      invalidateLeads();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;
    }
  };

  const IN_FLIGHT: { value: string; label: string }[] = [
    { value: 'new', label: 'New' },
    { value: 'attempting_contact', label: 'Attempting Contact' },
    { value: 'engaged', label: 'Engaged' },
  ];
  const isInFlight = (s: string) => IN_FLIGHT.some((o) => o.value === s);

  const statusOptionsFor = (current: string) => {
    if (canDelete) return IN_FLIGHT;
    const at = IN_FLIGHT.findIndex((o) => o.value === current);
    return at < 0 ? IN_FLIGHT : IN_FLIGHT.slice(at);
  };

  const saveStatus = async (leadId: string, next: string) => {
    try {
      await LeadsApi.changeStatus(leadId, { new_status: next });
      toast.success('Status updated');
      setReloadKey((k) => k + 1);
      invalidateLeads();
    } catch (err) {
      toast.error(formatApiError(err, 'Status change failed'));
      throw err;
    }
  };

  const saveOwner = async (leadId: string, userId: string) => {
    if (!userId) return;
    try {
      await LeadsApi.reassign(leadId, { new_owner_user_id: userId });
      toast.success('Owner updated');
      setReloadKey((k) => k + 1);
      invalidateLeads();
    } catch (err) {
      toast.error(formatApiError(err, 'Reassign failed'));
      throw err;
    }
  };

  const rowActions = (r: Row, ctx: { refetch: () => void }): RowAction[] => {
    const isTerminal = isTerminalStatus(r.status);
    const actions: RowAction[] = [
      { key: 'open', label: 'Open lead', icon: ExternalLink, run: () => onOpen(r.id) },
    ];
    if (!isTerminal) {
      actions.push({ key: 'edit', label: 'Edit details', icon: Pencil, run: () => setEditingLeadId(r.id) });
    } else {
      const why = r.status === 'converted'
        ? 'Converted — this lead now lives on as its opportunity.'
        : 'Disqualified — closed leads are kept as pipeline history.';
      actions.push({
        key: 'edit', label: 'Edit details', icon: Pencil, disabled: true, disabledReason: why,
      });
    }
    if (canDelete && r.is_deleted && r.status === 'converted') {
      actions.push({
        key: 'delete', label: 'Delete…', icon: Trash2,
        tone: 'danger', dividerBefore: true,
        run: async () => {
          setRemoving(r);
          setPreviewBusy(true);
          setPreview(null);
          try {
            setPreview(await LeadsApi.removalPreview(r.id));
          } catch (err) {
            toast.error(formatApiError(err, 'Could not check what would be removed'));
            setRemoving(null);
          } finally {
            setPreviewBusy(false);
          }
        },
      });
    } else if (canDelete && r.is_deleted) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete this disqualified lead?',
          message: `"${r.subject || 'This lead'}" is closed pipeline history. Deleting removes it from the Leads list; it stays recoverable in Settings → Deleted records until purged.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await LeadsApi.removeConverted(r.id, 'lead_only');
            toast.success('Lead removed — recoverable in Settings → Deleted records');
            ctx.refetch();
            invalidateLeads();
          } catch (err) {
            toast.error(formatApiError(err, 'Remove failed'));
          }
        },
      });
    }
    if (!isTerminal && !canDelete) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, dividerBefore: true,
        disabled: true,
        disabledReason: 'Managers only. Open the lead and use “Close without conversion” to take it off your list.',
      });
    }
    if (canDelete && !r.is_deleted) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete lead?',
          message: `"${r.subject || 'This lead'}" will drop out of every list and board. Soft-delete — recoverable by an admin.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await LeadsApi.delete(r.id);
            toast.success('Lead deleted (recoverable)');
            ctx.refetch();
            invalidateLeads();
          } catch (err) {
            toast.error(err && typeof err === 'object' && 'message' in err ? String((err as { message?: string }).message) : 'Delete failed');
          }
        },
      });
    }
    return actions;
  };

  const columns: Column<Row>[] = [
    {
      key: 'subject', header: 'Lead', sortKey: 'subject', filterKey: 'subject_contains',
      exportField: 'subject', maxWidthPx: 400,
      cell: (r) => {
        const display = (
          <span className="block min-w-0 truncate font-medium text-foreground" title={r.subject || undefined}>
            {r.subject || '—'}
          </span>
        );
        return canEditRow(r) ? (
          <InlineEditCell
            ariaLabel="lead subject"
            value={r.subject ?? ''}
            display={display}
            placeholder="Lead subject"
            onSave={(v) => saveField(r.id, { subject: v }, 'Lead')}
          />
        ) : display;
      },
    },
    {
      key: 'account', header: 'Account', sortKey: 'account', filterKey: 'account_id',
      hideBelow: 'md',
      exportField: ['account_name', 'company_name'], maxWidthPx: 200,
      cell: (r) => {
        const display = r.account_id && r.account_name
          ? <Link to={`/accounts?account_id=${r.account_id}`} onClick={(e) => e.stopPropagation()} className="block truncate text-primary hover:underline" title={r.account_name}>{r.account_name}</Link>
          : <span className="block truncate" title={r.account_name || undefined}>{r.account_name || '—'}</span>;
        return canEditRow(r) ? (
          <InlineEditCell
            ariaLabel="account"
            value={r.account_id ?? ''}
            display={display}
            editor={({ value, commit }) => (
              <AccountPicker
                value={value}
                clearable={false}
                onChange={(id) => { if (id) commit(id); }}
              />
            )}
            onSave={(id) => saveField(r.id, { account_id: id }, 'Account')}
          />
        ) : display;
      },
    },
    {
      key: 'contact', header: 'Contact', filterKey: 'contact_contains',
      hideBelow: 'lg',
      exportField: ['primary_contact_name', 'contact_first_name', 'contact_last_name'],
      maxWidthPx: 190,
      cell: (r) => {
        if (r.primary_contact_id && r.primary_contact_name) {
          return (
            <Link
              to={`/contacts?contact_id=${r.primary_contact_id}`}
              onClick={(e) => e.stopPropagation()}
              className="block truncate text-primary hover:underline"
              title={r.primary_contact_name}
            >
              {r.primary_contact_name}
            </Link>
          );
        }
        const typed = [r.contact_first_name, r.contact_last_name]
          .filter(Boolean).join(' ').trim();
        if (typed) {
          return (
            <span
              className="block truncate"
              title={`${typed}${r.contact_email ? ` · ${r.contact_email}` : ''} — captured on this lead, not yet a contact record`}
            >
              {typed}
            </span>
          );
        }
        return <span className="block truncate text-muted-foreground">—</span>;
      },
    },
    {
      key: 'source', header: 'Source', sortKey: 'source', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'source_channel', exportField: 'source_channel', maxWidthPx: 170,
      cell: (r) => (canEditRow(r) && sources.length > 0 ? (
        <InlineEditCell
          type="select"
          ariaLabel="source channel"
          value={r.source_channel ?? ''}
          options={sources.map((s) => ({ value: s.code, label: s.label }))}
          display={humanize(r.source_channel)}
          onSave={(v) => saveField(r.id, { source_channel: v }, 'Source')}
        />
      ) : humanize(r.source_channel)),
    },
    {
      key: 'status', header: 'Status', sortKey: 'status', exportField: 'status', maxWidthPx: 160,
      cell: (r) => {
        const display = (
          <LifecycleStateCell
            state={r.status}
            label={humanize(r.status)}
            dotClass={STATUS_DOT[r.status]}
            terminal={isTerminalStatus(r.status)}
          />
        );
        return canWrite && isInFlight(r.status) ? (
          <InlineEditCell
            type="select"
            ariaLabel="lead status"
            value={r.status}
            options={statusOptionsFor(r.status)}
            display={display}
            onSave={(v) => saveStatus(r.id, v)}
          />
        ) : display;
      },
    },
    {
      key: 'qualification', header: 'Qualification', hideBelow: 'lg', exportField: ['mql_status', 'sql_status'], maxWidthPx: 200,
      cell: (r) => {
        const gate = (label: string, status: string | null) => {
          const s = (status || '').toLowerCase();
          if (s === 'approved') return <span className="inline-flex items-center gap-0.5 text-foreground">{label} <Check className="h-3 w-3 text-success" /></span>;
          if (s === 'rejected') return <span className="inline-flex items-center gap-0.5 text-foreground">{label} <X className="h-3 w-3 text-destructive" /></span>;
          return <span className="text-muted-foreground">{label} {s || '—'}</span>;
        };
        const vals = [r.mql_status, r.sql_status].map((x) => (x || '').toLowerCase());
        const dot = vals.includes('rejected') ? 'bg-destructive'
          : vals.every((v) => v === 'approved') ? 'bg-success'
          : vals.includes('pending') ? 'bg-warning'
          : 'bg-muted-foreground';
        return (
          <span className="inline-flex items-center gap-1.5 text-xs">
            <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
            {gate('MQL', r.mql_status)}
            <span className="text-muted-foreground/50">·</span>
            {gate('SQL', r.sql_status)}
          </span>
        );
      },
    },
    {
      key: 'next_step', header: 'Next Step', maxWidthPx: 200,
      cell: (r) => {
        const ns = nextStepFor({
          status: r.status, mqlStatus: r.mql_status, sqlStatus: r.sql_status,
          convertedOpportunityId: r.converted_opportunity_id,
        });
        const toOpp = ns.ctaKind === 'view_opp' && r.converted_opportunity_id;
        return (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              if (toOpp) navigate(`/deals/${r.converted_opportunity_id}`);
              else onOpen(r.id);
            }}
            title={toOpp ? 'Open the opportunity' : `Open — ${ns.hint}`}
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium transition-transform hover:scale-[1.03] ${NEXT_STEP_TONE[ns.tone]}`}
          >
            {toOpp ? 'View opportunity' : ns.hint}
            <ArrowRight className="h-3 w-3 opacity-60" />
          </button>
        );
      },
    },
    {
      key: 'region', header: 'Region', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      cell: (r) => r.region_name || '—',
    },
    {
      key: 'owner', header: 'Owner', sortKey: 'owner', hideBelow: 'lg',
      defaultHidden: ownerHiddenByDefault, filterKey: 'owner_user_id',
      exportField: 'owner_name', maxWidthPx: 180,
      cell: (r) => (canEditRow(r) && owners.length > 0 ? (
        <InlineEditCell
          ariaLabel="owner"
          value={r.owner_user_id ?? ''}
          display={r.owner_name || '—'}
          editor={({ value, commit }) => (
            <UserPicker
              value={value}
              clearable={false}
              onChange={(id) => { if (id) commit(id); }}
            />
          )}
          onSave={(v) => saveOwner(r.id, v)}
        />
      ) : (r.owner_name || '—')),
    },
    {
      key: 'value', header: 'Est. Value', align: 'right', sortKey: 'value',
      filterKey: VALUE_FACET_KEY,
      hideBelow: 'lg', defaultHidden: true, exportField: ['estimated_value', 'currency'],
      cell: (r) => {
        const displayVal = r.estimated_value && Number(r.estimated_value) > 0
          ? <span className="tabular-nums">{formatCurrency(Number(r.estimated_value), ((r.currency as string) ?? 'USD') as Currency)}</span> : '—';
        return canEditRow(r) ? (
          <InlineEditCell
            type="number"
            align="right"
            ariaLabel="estimated value"
            value={r.estimated_value ? Number(r.estimated_value) : ''}
            display={displayVal}
            onSave={(v) => saveField(r.id, { estimated_value: v === '' ? 0 : Number(v) }, 'Est. value')}
          />
        ) : displayVal;
      },
    },
    { key: 'created', header: 'Created', sortKey: 'created', hideBelow: 'xl', defaultHidden: true, exportField: 'created_at', cell: (r) => (r.created_at ? formatDateTime(r.created_at) : '—') },
  ];

  const toApiParams = ({ q, sort, order, dateFrom, dateTo, facets }: GridFilterState) => ({
    value_min: decodeAmount(facets[VALUE_FACET_KEY]).min,
    value_max: decodeAmount(facets[VALUE_FACET_KEY]).max,
    q: q || undefined, sort, order,
    date_from: dateFrom || undefined, date_to: dateTo || undefined,
  subject_contains: facets.subject_contains || undefined,
  account_contains: facets.account_contains || undefined,
  account_id: facets.account_id || undefined,
    status: facets.status || undefined,
    owner_user_id: facets.owner_user_id || undefined,
    source_channel: facets.source_channel || undefined,
    region_id: facets.region_id || undefined,
    mql_status: facets.mql_status || undefined,
    sql_status: facets.sql_status || undefined,
    include_terminal: true,
  });

  return (
    <>
    {analyticsOpen && (
      <div className="mb-3">
        <LeadAnalyticsDrawer
          open
          onClose={closeAnalytics}
          onOpen={onOpen}
          onFilterGrid={setGridFacets}
          gridFacets={gridFacets}
        />
      </div>
    )}
    <div ref={gridRef}>
    <EntityGrid<Row>
      queryKey={['leads', 'grid', reloadSignal, reloadKey]}
      columns={columns}
      defaultSort={{ key: 'created', order: 'desc' }}
      dateRangeLabel="Created"
      facets={[STATUS_FACET, OWNER_FACET, SUBJECT_TEXT_FACET, ACCOUNT_MULTI_FACET, CONTACT_TEXT_FACET, CONTACT_MULTI_FACET, VALUE_FACET, SOURCE_FACET, REGION_FACET, MQL_STATUS_FACET, SQL_STATUS_FACET]}
      searchPlaceholder="Filter leads…"
      emptyTitle="No leads"
      emptyMessage="Nothing matches this filter."
      rowKey={(r) => r.id}
      onRowClick={(r) => onOpen(r.id)}
      rowActions={(r, ctx) => <RowActionsMenu actions={rowActions(r, ctx)} />}
      selectable={canDelete}
      bulkActions={({ keys, clear, refetch }) => (
        <BulkDeleteAction
          keys={keys} clear={clear} refetch={refetch} noun="lead" entityKey="leads"
          del={LeadsApi.bulkDelete} restore={LeadsApi.bulkRestore}
        />
      )}
      exportDataset="leads"
      exportParams={toApiParams}
      exportDisabledReason={({ attentionActive }) => (attentionActive
        ? 'Turn off "Needs you now" to export — that chip is applied in the browser over a 200-row snapshot, so the server cannot reproduce it and the file would not match this list.'
        : null)}
      savedViewsEntity="leads"
      savedViewsNoun="leads"
      deepLinked={deepLinked}
      fetchPage={async ({ page, pageSize, ...filters }) => {
        if (filters.attentionActive) {
          const snap = (await LeadsApi.list({
            q: filters.q || undefined, sort: filters.sort, order: filters.order,
            page: 1, page_size: 200, include_terminal: false,
          })) as { items: Row[] };
          const filtered = (snap.items ?? []).filter(needsAttention);
          const start = (page - 1) * pageSize;
          return { rows: filtered.slice(start, start + pageSize), total: filtered.length };
        }
        const r = (await LeadsApi.list({
          ...toApiParams(filters), page, page_size: pageSize,
        })) as { items: Row[]; total: number };
        return { rows: r.items ?? [], total: r.total ?? 0 };
      }}
      externalFacets={{ ...gridFacets, ...(funnelFacets ?? {}) }}
    />
    </div>
    <ConfirmActionDialog
      open={!!removing}
      onClose={() => { setRemoving(null); setPreview(null); }}
      tone="danger"
      title="Delete this converted lead"
      confirmLabel="Delete lead + opportunity"
      confirmDisabled={!!preview?.blocked_reason || previewBusy}
      secondary={{
        label: 'Delete lead only',
        onClick: async () => {
          if (!removing) return;
          try {
            await LeadsApi.removeConverted(removing.id, 'lead_only');
            toast.success('Lead removed — its opportunity was kept');
            setRemoving(null); setPreview(null);
            setReloadKey((k) => k + 1); invalidateLeads();
          } catch (err) {
            toast.error(formatApiError(err, 'Remove failed'));
          }
        },
      }}
      onConfirm={async () => {
        if (!removing || preview?.blocked_reason) return;
        try {
          const res = await LeadsApi.removeConverted(removing.id, 'lead_and_opportunity');
          toast.success(`Removed the lead and “${res.opportunity_name}” — both recoverable in Settings → Deleted records`);
          setRemoving(null); setPreview(null);
          setReloadKey((k) => k + 1); invalidateLeads();
        } catch (err) {
          toast.error(formatApiError(err, 'Remove failed'));
        }
      }}
      message={
        previewBusy ? (
          <>Checking what this would affect…</>
        ) : (
          <>
            <span className="block">
              Lead{' '}
              <span className="font-medium text-foreground">
                {preview?.lead_subject || removing?.subject}
              </span>{' '}
              will be removed either way. Choose what happens to the deal it became:
            </span>
            <span className="mt-3 block font-medium text-foreground">Delete lead only</span>
            <span className="block text-muted-foreground">
              {preview?.opportunity
                ? <>Keeps the opportunity “{preview.opportunity.name}”. No effect on pipeline, forecast or revenue.</>
                : <>No opportunity is affected.</>}
            </span>
            <span className="mt-3 block font-medium text-foreground">Delete lead + opportunity</span>
            {preview?.blocked_reason ? (
              <span className="block text-destructive">
                Not available — {preview.blocked_reason} You can still delete the lead only.
              </span>
            ) : (
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
                {(preview?.cascade_effects ?? []).map((e) => <li key={e}>{e}</li>)}
              </ul>
            )}
            {preview?.not_removed?.length ? (
              <span className="mt-3 block text-muted-foreground">
                Never affected: {preview.not_removed.join(', ')}. Soft-delete — recoverable
                from Settings → Deleted records.
              </span>
            ) : null}
          </>
        )
      }
    />
    <LeadEditDrawer
      open={!!editingLeadId}
      leadId={editingLeadId}
      onClose={() => setEditingLeadId(null)}
      onSaved={() => { setEditingLeadId(null); setReloadKey((k) => k + 1); invalidateLeads(); }}
    />
    </>
  );
};

export default LeadsGrid;
