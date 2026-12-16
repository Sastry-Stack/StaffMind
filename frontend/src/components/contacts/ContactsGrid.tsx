/**
 * ContactsGrid — the clean Contacts listing on the shared enterprise grid.
 * Server-driven keyword + column sort + a Created date-range quick-filter +
 * CSV export, PLUS row selection with a bulk "Assign owner" action (the one
 * contact workflow that mutates data). Row → the grand Contact detail (onOpen).
 *
 * This replaces the old client-side table that capped at 200 rows — the grid
 * now pages on the server (no client-side row caps).
 */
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
  // Nullable since 0075 — a migrated contact may carry only a last name, or
  // only an email. `fullName` below falls back so a row never reads "null".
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
  /** Resolved through the OWNING ACCOUNT — contacts have no region column of
   *  their own (models/contact.py). Null for an unparented contact, which is
   *  why the cell must show a dash and not invent a region. */
  region_name: string | null;
  created_at: string | null;
  last_activity_at: string | null;
};

const fullName = (r: Row) =>
  `${r.first_name ?? ''} ${r.last_name ?? ''}`.trim() || r.email || 'Unnamed contact';

/**
 * Two-field name editor for the grid cell.
 *
 * A real component with real state, NOT a render-prop closure mutated on blur.
 * The first cut did the latter and silently did nothing on Save, for two
 * reasons that hid each other:
 *   1. `onMouseDown={preventDefault}` on the Save button (there to stop the
 *      cell losing focus) also stopped the inputs from BLURRING — so the
 *      onBlur handlers that captured what you typed never ran.
 *   2. The closure object was rebuilt on every re-render of the render prop,
 *      so anything it had captured was thrown away anyway.
 * The commit therefore carried the ORIGINAL name, the cell's
 * unchanged-saves-nothing rule matched, and it closed without a request.
 */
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
        // Keeps the cell from closing on focus loss before the click lands.
        // Safe now: the values come from state, not from a blur handler.
        onMouseDown={(e) => e.preventDefault()}
        onClick={submit}
        className="shrink-0 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent"
      >
        Save
      </button>
    </span>
  );
};

/** Unpack the JSON the name editor carries. Falls back to the row (or empty
 *  strings) rather than throwing — a malformed value should degrade to an
 *  editable pair, never blow up a grid cell. */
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

// Bulk owner-assign bar — loads the user directory on first open, then applies
// the chosen owner to every selected contact via the existing bulk endpoint.
const BulkAssignOwner = ({ keys, clear, onDone }: {
  keys: string[]; clear: () => void; onDone: () => void;
}) => {
  const [dir, setDir] = useState<UserDirectoryItem[]>([]);
  const [ownerId, setOwnerId] = useState('');
  const guard = useFieldGuard<'owner'>();
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // A rep is correctly denied the full directory (sales_manager+ gated);
    // suppressErrorToast keeps that anticipated 403 from popping a scary
    // "Permission denied" toast — the owner select just stays empty for them.
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then((list) => { if (!cancelled) setDir(list ?? []); })
      .catch(() => { /* directory optional; select stays empty */ });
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
  // SEARCHABLE multi-select, not a checklist: an org has thousands of
  // accounts, so the list has to be searched. Filters by ID rather than name
  // because two companies can share a fragment - "Ridge" matches Ridgeline
  // AND Ridgeway, which quietly widens the answer. The picker's own search box
  // is what replaced the old "contains" input.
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
  /** External bump (e.g. after a create) to force a refetch. */
  reloadSignal?: number;
  /** Deep-link filter — show only this account's contacts (from an account's "View all"). */
  accountId?: string;
}) => {
  // Bumps to force a grid refetch after a bulk mutation lands.
  const [reloadKey, setReloadKey] = useState(0);
  const { user } = useAuth();
  const canDelete = isManagerPlus(user?.role);
  // Contacts have their own write set server-side (CONTACT_WRITE_ROLES adds
  // Marketing + Pre-Sales to the pipeline roles). Gating on it stops a
  // read-only role seeing a pencil the server would refuse.
  const canWrite = canWriteContacts(user?.role);
  // Every grid-local mutation below only refetches THIS grid's own query —
  // invalidate the page-level ['contacts','list'] query too, or the header
  // count / filter chips go stale (found live).
  const invalidateContacts = useInvalidateEntity('contacts');
  // Row-action "Edit details" — the SAME ContactEditDrawer the record page
  // uses, so a manager can fix a field without leaving the grid.
  const [editingContactId, setEditingContactId] = useState<string | null>(null);
  // Owner filter — fetched once for the Filters picker. No facet existed on
  // this grid before; Owner is the only one configured, so it's the default-
  // visible facet (EntityGrid shows facets[0] by default).
  const [filterOwners, setFilterOwners] = useState<UserDirectoryItem[]>([]);
  useEffect(() => {
    // A rep is correctly denied the full directory (sales_manager+ gated);
    // suppressErrorToast keeps that anticipated 403 from popping a scary
    // "Permission denied" toast — the filter just stays empty for them.
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then(setFilterOwners)
      .catch(() => { /* owner filter stays empty */ });
  }, []);
  // Region filter — the ONE shared facet (rule 12). On contacts it narrows on
  // the OWNING ACCOUNT's region, which is exactly what the Region column shows.
  const { facet: REGION_FACET } = useRegionFacet();
  const OWNER_FACET = {
    key: 'owner_user_id',
    label: 'Owner',
    options: filterOwners.map((u) => ({ value: u.id, label: u.full_name })),
  };
  // The Account filter is `ACCOUNT_MULTI_FACET` above — one searchable
  // multi-select serving BOTH the toolbar and the column funnel. It
  // replaced a single-select `EntityPickerFacet` on the same `account_id`
  // key on 2026-11-18: with the column filter also pointed at that key,
  // the two were the same filter rendered twice, and the toolbar showed
  // both.

  // Inline edit (safe scalars): title / email / phone via the existing
  // PATCH /contacts/{id}. Owner-or-manager enforced server-side; a refused
  // edit surfaces the 403 honestly. Email format is validated by the backend
  // (EmailStr) — a bad address comes back as a clear 422, never saved.
  const saveName = async (contactId: string, packed: string) => {
    const { first, last } = safeName(packed, null);
    // Both are min_length=1 server-side; an empty box is a slip, not a request
    // to erase someone's name, so it never leaves the client.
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
      throw err;  // keeps the cell open + red — see the inline-edit contract
    }
  };

  const patchField = async (contactId: string, field: 'title' | 'email' | 'phone', v: string) => {
    // email is NOT NULL on the model — an empty value can't clear it.
    // THROW rather than return: a bare return closed the editor and put the
    // address back, so the toast described a cell that had already reverted.
    // Throwing keeps it open and red with the empty box the user must fill.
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
      // Rethrow so the cell STAYS OPEN and turns red with what was typed
      // still in it (InlineEditCell.settle). Swallowing here closed the editor
      // and reverted the value, leaving a toast that pointed at a cell no
      // longer showing the rejected input — nothing the user could act on.
      throw err;
    }
  };

  // Per-row lifecycle. Contacts have no active/inactive state, so no
  // deactivate (mirrors the Contact detail page); delete = admin-only
  // soft-delete via the shared bulk endpoint applied to a single id.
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
      // Widened to show the whole name. These columns are the thing a person
      // scans a list for, and they were the ones being cut.
      exportField: ['first_name', 'last_name'], maxWidthPx: 340,
      cell: (r) => {
        const display = (
          <span className="block min-w-0 truncate font-medium text-foreground" title={fullName(r) || undefined}>
            {fullName(r) || '—'}
          </span>
        );
        // TWO inputs, not one. A person's name is first_name + last_name on the
        // model, and splitting a typed string on whitespace guesses wrong the
        // moment someone is "van der Berg" or "Maria del Carmen Sanchez" — it
        // would silently file people under the wrong surname. The cell editor
        // carries a single value, so the pair travels as JSON and is unpacked
        // on save; the pencil, the red-on-refusal state and the
        // unchanged-saves-nothing rule all still come from the shared cell.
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
      // Same visibility defaults as the Accounts / Opportunities Region
      // columns. Display-only: a contact's region is its ACCOUNT's, so it is
      // changed by moving the account, never from here.
      key: 'region', header: 'Region', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      cell: (r) => r.region_name || '—',
    },
    // Account deal tallies (2026-08-04) — the business behind this person:
    // the linked account's open / won / lost opportunity counts.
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
      // Same write gate as Name — these three showed their pencil to every
      // role, including ones the server refuses.
      cell: (r) => (canWrite ? (
        <InlineEditCell
          ariaLabel="title" value={r.title} display={r.title || '—'}
          onSave={(v) => patchField(r.id, 'title', v)}
        />
      ) : (r.title || '—')),
    },
    {
      key: 'email', header: 'Email', sortKey: 'email', filterKey: 'email_contains', exportField: 'email', maxWidthPx: 220,
      // Same write gate as Name — these three showed their pencil to every
      // role, including ones the server refuses.
      cell: (r) => (canWrite ? (
        <InlineEditCell
          type="email" ariaLabel="email" value={r.email} display={r.email || '—'}
          onSave={(v) => patchField(r.id, 'email', v)}
        />
      ) : (r.email || '—')),
    },
    {
      key: 'phone', header: 'Phone', hideBelow: 'xl', exportField: 'phone',
      // Same write gate as Name — these three showed their pencil to every
      // role, including ones the server refuses.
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

  // ONE mapping from grid filter state to contacts API params — shared by the
  // page fetch and the export so they can never diverge (rule 12).
  const toApiParams = ({ q, sort, order, dateFrom, dateTo, facets }: GridFilterState) => ({
    q: q || undefined, sort, order,
    date_from: dateFrom || undefined, date_to: dateTo || undefined,
    // The accountId PROP (deep-link scoping) always wins over the interactive
    // Account facet — the facet is only ever offered when there's no prop to
    // conflict with (see `facets` on the grid below).
    account_id: accountId || facets.account_id || undefined,
    owner_user_id: facets.owner_user_id || undefined,
    // Per-column text filters. Each narrows ONE column; `q` above spans
    // first name, last name, email and title together.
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
      // No Region facet in the single-account case, for the same reason the
      // Account facet is absent: every contact under one account shares that
      // account's region, so the filter could only return all rows or none.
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
