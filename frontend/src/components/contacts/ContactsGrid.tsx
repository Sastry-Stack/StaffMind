import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { UserPlus2, Loader2, ExternalLink, Pencil, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { EntityGrid, EntityPickerFacet, TextFilterBody, type Column, type GridFilterState } from '@/components/enterprise';
import { EntityMultiFacet, describeSelection } from '@/components/enterprise';
import { useRegionFacet } from '@/components/enterprise';
import { searchAccountFacet, resolveAccountFacet } from '@/components/pickers';
import { AccountPicker } from '@/components/pickers';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { BulkDeleteAction } from '@/components/shared/BulkDeleteAction';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { ContactEditDrawer } from '@/components/contacts/ContactEditDrawer';
import {
  Contacts as ContactsApi,
  Users as UsersApi,
  type UserDirectoryItem,
} from '@/lib/api/endpoints';
import { formatDate, formatDateTime } from '@/lib/format';
import { formatApiError } from '@/lib/api/formatError';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { canWriteContacts, isManagerPlus } from '@/lib/roles';
import { useAuth } from '@/contexts/AuthContext';

type Row = {
  id: string;
  first_name: string | null;
  last_name: string | null;
  email: string;
  phone: string | null;
  title: string | null;
  account_id: string | null;
  account_name: string | null;
  account_open_opps?: number;
  account_won_opps?: number;
  account_lost_opps?: number;
  region_name: string | null;
  created_at: string | null;
  last_activity_at: string | null;
};

const fullName = (r: Row) =>
  `${r.first_name ?? ''} ${r.last_name ?? ''}`.trim() || r.email || 'Unnamed contact';

const NameEditor = ({ first, last, onCommit }: {
  first: string; last: string; onCommit: (packed: string) => void;
}) => {
  const [f, setF] = useState(first);
  const [l, setL] = useState(last);
  const submit = () => onCommit(JSON.stringify({ first: f, last: l }));
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') { e.preventDefault(); submit(); }
  };
  const box = 'h-7 w-full min-w-16 rounded-md border border-primary/50 bg-background px-1.5 text-sm outline-none focus:ring-2 focus:ring-ring';
  return (
    <span className="flex min-w-0 items-center gap-1">
      <input autoFocus value={f} aria-label="first name" placeholder="First"
        onChange={(e) => setF(e.target.value)} onKeyDown={onKey} className={box} />
      <input value={l} aria-label="last name" placeholder="Last"
        onChange={(e) => setL(e.target.value)} onKeyDown={onKey} className={box} />
      <button
        type="button"
        aria-label="Save name"
        onMouseDown={(e) => e.preventDefault()}
        onClick={submit}
        className="shrink-0 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
      >
        Save
      </button>
    </span>
  );
};

const safeName = (packed: string, row: Row | null): { first: string; last: string } => {
  try {
    const o = JSON.parse(packed) as { first?: unknown; last?: unknown };
    return {
      first: typeof o.first === 'string' ? o.first : (row?.first_name ?? ''),
      last: typeof o.last === 'string' ? o.last : (row?.last_name ?? ''),
    };
  } catch {
    return { first: row?.first_name ?? '', last: row?.last_name ?? '' };
  }
};

const BulkAssignOwner = ({ keys, clear, onDone }: {
  keys: string[]; clear: () => void; onDone: () => void;
}) => {
  const [dir, setDir] = useState<UserDirectoryItem[]>([]);
  const [ownerId, setOwnerId] = useState('');
  const guard = useFieldGuard<'owner'>();
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then((list) => { if (!cancelled) setDir(list ?? []); })
      .catch(() => { });
    return () => { cancelled = true; };
  }, []);

  const assign = async () => {
    if (!ownerId) return guard.block('owner', 'Pick an owner first.');
    guard.clear();
    setSaving(true);
    try {
      const assignments = keys.map((id) => ({ contact_id: id, owner_user_id: ownerId }));
      const { updated } = await ContactsApi.bulkAssignOwner(assignments);
      toast.success(`Assigned ${updated} contact${updated === 1 ? '' : 's'}`);
      clear();
      onDone();
    } catch (err) {
      toast.error(formatApiError(err, 'Bulk assign failed'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex items-center gap-2">
      <UserPlus2 className="h-4 w-4 text-primary" />
      <select
        value={ownerId}
        onChange={(e) => setOwnerId(e.target.value)}
        {...guard.mark('owner')}
        className={cn('h-8 rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                      guard.bad('owner'))}
      >
        <option value="">Assign owner…</option>
        {dir.map((u) => (
          <option key={u.id} value={u.id}>{u.full_name}</option>
        ))}
      </select>
      <button
        onClick={assign}
        disabled={saving || !ownerId}
        className="inline-flex items-center gap-1.5 rounded-md gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
      >
        {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null} Assign
      </button>
    </div>
  );
};

const NAME_CONTAINS_TEXT_FACET = {
  key: 'name_contains',
  label: 'Name',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Name contains…" />
  ),
  summarize: (v: string) => `contains “${v}”`,
};
const EMAIL_CONTAINS_TEXT_FACET = {
  key: 'email_contains',
  label: 'Email',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Email contains…" />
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

export const ContactsGrid = ({ onOpen, reloadSignal = 0, accountId }: {
  onOpen: (id: string) => void;
  reloadSignal?: number;
  accountId?: string;
}) => {
  const [reloadKey, setReloadKey] = useState(0);
  const { user } = useAuth();
  const canDelete = isManagerPlus(user?.role);
  const canWrite = canWriteContacts(user?.role);
  const invalidateContacts = useInvalidateEntity('contacts');
  const [editingContactId, setEditingContactId] = useState<string | null>(null);
  const [filterOwners, setFilterOwners] = useState<UserDirectoryItem[]>([]);
  useEffect(() => {
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then(setFilterOwners)
      .catch(() => { });
  }, []);
  const { facet: REGION_FACET } = useRegionFacet();
  const OWNER_FACET = {
    key: 'owner_user_id',
    label: 'Owner',
    options: filterOwners.map((u) => ({ value: u.id, label: u.full_name })),
  };

  const saveName = async (contactId: string, packed: string) => {
    const { first, last } = safeName(packed, null);
    if (!first.trim() || !last.trim()) {
      toast.error('A contact needs both a first and last name.');
      throw new Error('name required');
    }
    try {
      await ContactsApi.update(contactId, {
        first_name: first.trim(), last_name: last.trim(),
      });
      toast.success('Contact renamed');
      setReloadKey((k) => k + 1);
      invalidateContacts();
    } catch (err) {
      toast.error(formatApiError(err, 'Rename failed'));
      throw err;
    }
  };

  const patchField = async (contactId: string, field: 'title' | 'email' | 'phone', v: string) => {
    if (field === 'email' && !v) {
      toast.error('A contact needs an email — enter a new address instead of clearing it.');
      throw new Error('email required');
    }
    try {
      await ContactsApi.update(contactId, { [field]: v || null });
      toast.success('Contact updated');
      setReloadKey((k) => k + 1);
      invalidateContacts();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;
    }
  };

  const rowActions = (r: Row, ctx: { refetch: () => void }): RowAction[] => {
    const actions: RowAction[] = [
      { key: 'open', label: 'Open contact', icon: ExternalLink, run: () => onOpen(r.id) },
      { key: 'edit', label: 'Edit details', icon: Pencil, run: () => setEditingContactId(r.id) },
    ];
    if (canDelete) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete contact?',
          message: `"${fullName(r) || 'This contact'}" will be removed from lists. Soft-delete — recoverable by an admin.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await ContactsApi.bulkDelete([r.id]);
            toast.success('Contact deleted (recoverable)');
            ctx.refetch();
            invalidateContacts();
          } catch (err) {
            toast.error(formatApiError(err, 'Delete failed'));
          }
        },
      });
    }
    return actions;
  };

  const columns: Column<Row>[] = [
    {
      key: 'name', header: 'Name', sortKey: 'name', filterKey: 'name_contains',
      exportField: ['first_name', 'last_name'], maxWidthPx: 340,
      cell: (r) => {
        const display = (
          <span className="block min-w-0 truncate font-medium text-foreground" title={fullName(r) || undefined}>
            {fullName(r) || '—'}
          </span>
        );
        return canWrite ? (
          <InlineEditCell
            ariaLabel="contact name"
            value={JSON.stringify({ first: r.first_name, last: r.last_name })}
            display={display}
            editor={({ value, commit }) => {
              const seed = safeName(value, r);
              return <NameEditor first={seed.first} last={seed.last} onCommit={commit} />;
            }}
            onSave={(v) => saveName(r.id, v)}
          />
        ) : display;
      },
    },
    { key: 'account', header: 'Account', sortKey: 'account', filterKey: 'account_id', hideBelow: 'md', exportField: 'account_name', maxWidthPx: 200, cell: (r) => (r.account_id && r.account_name
      ? <Link to={`/accounts?account_id=${r.account_id}`} onClick={(e) => e.stopPropagation()} className="text-primary hover:underline" title={r.account_name}>{r.account_name}</Link>
      : (r.account_name || '—')) },
    {
      key: 'region', header: 'Region', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      cell: (r) => r.region_name || '—',
    },
    {
      key: 'accountDeals', header: 'Account Deals', hideBelow: 'lg',
      exportField: ['account_open_opps', 'account_won_opps', 'account_lost_opps'],
      cell: (r) => (
        <span className="whitespace-nowrap text-xs tabular-nums">
          {r.account_open_opps ?? 0} open
          <span className="mx-1 text-muted-foreground">·</span>
          <span className="text-emerald-600 dark:text-emerald-400">{r.account_won_opps ?? 0} won</span>
          <span className="mx-1 text-muted-foreground">·</span>
          <span className={r.account_lost_opps ? 'text-destructive' : 'text-muted-foreground'}>{r.account_lost_opps ?? 0} lost</span>
        </span>
      ),
    },
    {
      key: 'title', header: 'Title', sortKey: 'title', hideBelow: 'lg', exportField: 'title', maxWidthPx: 200,
      cell: (r) => (canWrite ? (
        <InlineEditCell
          ariaLabel="title" value={r.title} display={r.title || '—'}
          onSave={(v) => patchField(r.id, 'title', v)}
        />
      ) : (r.title || '—')),
    },
    {
      key: 'email', header: 'Email', sortKey: 'email', filterKey: 'email_contains', exportField: 'email', maxWidthPx: 220,
      cell: (r) => (canWrite ? (
        <InlineEditCell
          type="email" ariaLabel="email" value={r.email} display={r.email || '—'}
          onSave={(v) => patchField(r.id, 'email', v)}
        />
      ) : (r.email || '—')),
    },
    {
      key: 'phone', header: 'Phone', hideBelow: 'xl', exportField: 'phone',
      cell: (r) => (canWrite ? (
        <InlineEditCell
          ariaLabel="phone" value={r.phone} display={r.phone || '—'}
          onSave={(v) => patchField(r.id, 'phone', v)}
        />
      ) : (r.phone || '—')),
    },
    { key: 'created', header: 'Created', sortKey: 'created', hideBelow: 'xl', defaultHidden: true, exportField: 'created_at', cell: (r) => (r.created_at ? formatDateTime(r.created_at) : '—') },
    { key: 'last', header: 'Last Activity', hideBelow: 'lg', defaultHidden: true, exportField: 'last_activity_at', cell: (r) => (r.last_activity_at ? formatDateTime(r.last_activity_at) : '—') },
  ];

  const toApiParams = ({ q, sort, order, dateFrom, dateTo, facets }: GridFilterState) => ({
    q: q || undefined, sort, order,
    date_from: dateFrom || undefined, date_to: dateTo || undefined,
    account_id: accountId || facets.account_id || undefined,
    owner_user_id: facets.owner_user_id || undefined,
    name_contains: facets.name_contains || undefined,
    email_contains: facets.email_contains || undefined,
    account_contains: facets.account_contains || undefined,
    region_id: facets.region_id || undefined,
  });

  return (
    <>
    <EntityGrid<Row>
      queryKey={['contacts', 'grid', reloadKey, reloadSignal, accountId ?? '']}
      columns={columns}
      defaultSort={{ key: 'created', order: 'desc' }}
      dateRangeLabel="Created"
      facets={accountId
        ? [OWNER_FACET, NAME_CONTAINS_TEXT_FACET, EMAIL_CONTAINS_TEXT_FACET]
        : [OWNER_FACET, NAME_CONTAINS_TEXT_FACET, EMAIL_CONTAINS_TEXT_FACET, ACCOUNT_MULTI_FACET, REGION_FACET]}
      searchPlaceholder="Filter contacts…"
      emptyTitle="No contacts"
      emptyMessage="Nothing matches this filter."
      rowKey={(r) => r.id}
      onRowClick={(r) => onOpen(r.id)}
      rowActions={(r, ctx) => <RowActionsMenu actions={rowActions(r, ctx)} />}
      selectable
      bulkActions={({ keys, clear, refetch }) => (
        <>
          <BulkAssignOwner keys={keys} clear={clear} onDone={() => { setReloadKey((k) => k + 1); invalidateContacts(); }} />
          <BulkDeleteAction
            keys={keys} clear={clear} refetch={refetch} noun="contact" entityKey="contacts"
            del={ContactsApi.bulkDelete} restore={ContactsApi.bulkRestore}
            disabled={!canDelete}
          />
        </>
      )}
      exportDataset="contacts"
      savedViewsEntity="contacts"
      savedViewsNoun="contacts"
      exportParams={toApiParams}
      fetchPage={async ({ page, pageSize, ...filters }) => {
        const r = (await ContactsApi.list({
          ...toApiParams(filters), page, page_size: pageSize,
        })) as { items: Row[]; total: number };
        return { rows: r.items ?? [], total: r.total ?? 0 };
      }}
    />
    <ContactEditDrawer
      open={!!editingContactId}
      contactId={editingContactId}
      defaultOwnerId={user?.id ?? null}
      onClose={() => setEditingContactId(null)}
      onSaved={() => { setEditingContactId(null); setReloadKey((k) => k + 1); invalidateContacts(); }}
    />
    </>
  );
};

export default ContactsGrid;
