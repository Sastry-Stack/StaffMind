/**
 * Phase 1 Slice A — entity-specific picker wrappers.
 *
 * Each wrapper hides the loader + adapter so call sites just say:
 *   <AccountPicker value={id} onChange={setId} />
 *
 * If you need a custom filter (e.g. ContactPicker filtered by account_id),
 * use the dedicated component below — it expects the dependency to be
 * passed in and disables itself until it's present.
 */
import {
  Accounts,
  Contacts,
  IndustryTypes,
  Leads,
  Opportunities,
  Regions,
  ServiceOfferings,
  Staffing,
  Users,
  type RegionRow,
  type UserDirectoryItem,
} from '@/lib/api/endpoints';
import { unwrapList } from '@/lib/api/adapters';
import { COUNTRIES } from '@/lib/countries';
import { useAuth } from '@/contexts/AuthContext';
import { isRegionLocked, roleLabel } from '@/lib/roles';
import { EntityPicker, type EntityOption } from './EntityPicker';

// ─── Opportunities ──────────────────────────────────────────────────────────

const _oppOption = (o: Record<string, unknown>): EntityOption => ({
  id: String(o.id ?? ''),
  label: String(o.name ?? '—'),
  hint: o.account_name ? String(o.account_name) : null,
});

const loadOpportunities = (): Promise<EntityOption[]> =>
  Opportunities.list({ page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, _oppOption),
  );

// Server type-ahead over the full population (see AccountPicker note).
const searchOpportunities = (q: string): Promise<EntityOption[]> =>
  Opportunities.list({ page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, _oppOption),
  );

/** Picks an OPEN opportunity to anchor work to (e.g. a captured meeting). */
export const OpportunityPicker = ({
  value, onChange, disabled, testid, reloadKey,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  reloadKey?: string | number;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadOpportunities}
    searchLoader={searchOpportunities}
    placeholder="Pick a deal (optional)"
    emptyMessage="No open opportunities yet."
    disabled={disabled}
    reloadKey={reloadKey}
    testid={testid ?? 'picker-opportunity'}
  />
);

// ─── Leads ──────────────────────────────────────────────────────────────────

// Backend LeadResponse: `subject` is the canonical lead name; `account_name`
// is the denormalized company label (legacy payloads carry `company` /
// `company_name` strings instead — same fallback chain as adapters.toLead).
const _leadOption = (l: Record<string, unknown>): EntityOption => ({
  id: String(l.id ?? ''),
  label: String(l.subject ?? l.name ?? '—'),
  hint: l.account_name
    ? String(l.account_name)
    : l.company_name
      ? String(l.company_name)
      : l.company
        ? String(l.company)
        : null,
});

// Terminal (converted / disqualified) leads are excluded by the API default
// (include_terminal=false) — only in-flight leads are anchorable.
const loadLeads = (): Promise<EntityOption[]> =>
  Leads.list({ page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, _leadOption),
  );

// Server type-ahead over the full population (see AccountPicker note).
const searchLeads = (q: string): Promise<EntityOption[]> =>
  Leads.list({ page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, _leadOption),
  );

/** Picks an in-flight LEAD to anchor work to (e.g. a pre-deal next step). */
export const LeadPicker = ({
  value, onChange, disabled, testid, reloadKey,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  reloadKey?: string | number;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadLeads}
    searchLoader={searchLeads}
    placeholder="Pick a lead"
    emptyMessage="No open leads yet."
    disabled={disabled}
    reloadKey={reloadKey}
    testid={testid ?? 'picker-lead'}
  />
);

// ─── Accounts ───────────────────────────────────────────────────────────────

const _accountOption = (a: Record<string, unknown>): EntityOption => ({
  id: String(a.id ?? ''),
  label: String(a.name ?? a.account_name ?? '—'),
  hint: a.region_name ? String(a.region_name) : null,
  // The account's own region, so a caller can default a region field to it
  // instead of leaving the user to re-pick what the account already knows.
  // `AccountResponse` has carried region_id all along; only the option shape
  // was dropping it.
  regionId: a.region_id ? String(a.region_id) : null,
});

// Exported for its own test, the same way `loadRegionsFor` is: the option shape
// is what every caller relies on (an account's region now rides on it), and a
// private mapper would have to be verified through a full picker render.
export const loadAccounts = (): Promise<EntityOption[]> =>
  Accounts.list({ page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, _accountOption),
  );

// Server-side type-ahead: the base loader is one 200-row page, so account
// #201 was unpickable ANYWHERE. Typing now searches the full population.
const searchAccounts = (q: string): Promise<EntityOption[]> =>
  Accounts.list({ page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, _accountOption),
  );

// ── For the Account column's searchable MULTI-select filter ────────────────
// Same two queries, in the {value,label} shape that facet speaks, exported so
// all four grids share one implementation rather than each writing its own
// (rule 12). `resolveAccountFacet` is what turns the ids in a restored saved
// view back into company names - it rides the `id` comma-list filter added to
// the accounts list for exactly this.
export const searchAccountFacet = (q: string) =>
  Accounts.list(q ? { page_size: 50, q } : { page_size: 50 }).then((resp) =>
    unwrapList<EntityOption>(resp, _accountOption).map(
      (a) => ({ value: a.id, label: a.label }),
    ),
  );

export const resolveAccountFacet = (ids: string[]) =>
  Accounts.list({ page_size: 200, id: ids.join(',') }).then((resp) =>
    unwrapList<EntityOption>(resp, _accountOption).map(
      (a) => ({ value: a.id, label: a.label }),
    ),
  );

export const AccountPicker = ({
  value, onChange, disabled, testid, reloadKey, onAddNew, clearable,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  /** Bump to force a re-fetch of the dropdown options — used by callers
   *  that create a new account inline and want it to appear immediately. */
  reloadKey?: string | number;
  /** Optional "+ New account" footer — wire to the shared
   *  AccountQuickCreateModal so account creation lives inside the picker. */
  onAddNew?: () => void;
  /** Show the inline "×". Pass false where the underlying column is NOT NULL —
   *  a clear affordance that the caller then has to ignore is a dead control,
   *  and the user reasonably reports it as broken. */
  clearable?: boolean;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    clearable={clearable}
    loader={loadAccounts}
    searchLoader={searchAccounts}
    placeholder="Pick an account"
    emptyMessage="No accounts yet. Use + New account to create one."
    disabled={disabled}
    reloadKey={reloadKey}
    onAddNew={onAddNew}
    addNewLabel="New account"
    testid={testid ?? 'picker-account'}
  />
);

// ─── Contacts (filtered by account) ─────────────────────────────────────────

// Backend ContactResponse has `first_name` + `last_name` as separate fields
// (no combined `name`). Build the display label from both, falling back
// through full_name → name → email so legacy / partial payloads still work.
const _contactLabel = (c: Record<string, unknown>): string => {
  const first = typeof c.first_name === 'string' ? c.first_name.trim() : '';
  const last = typeof c.last_name === 'string' ? c.last_name.trim() : '';
  const combined = `${first} ${last}`.trim();
  if (combined.length > 0) return combined;
  if (typeof c.full_name === 'string' && c.full_name.length > 0) return c.full_name;
  if (typeof c.name === 'string' && c.name.length > 0) return c.name;
  if (typeof c.email === 'string' && c.email.length > 0) return c.email;
  return '—';
};

// ── For the Contact column's searchable MULTI-select filter ───────────────
// The twin of the two above, and shaped the same way for the same reasons:
// an org has thousands of contacts so the list must be SEARCHED, and the
// filter travels as IDs rather than a name fragment because two people share
// a surname far more often than two companies share a name.
// `resolveContactFacet` rides the `id` comma-list on the contacts list, added
// alongside it — without that, a saved view reloads as bare uuids.
export const searchContactFacet = (q: string) =>
  Contacts.list(q ? { page_size: 50, q } : { page_size: 50 }).then((resp) =>
    unwrapList<EntityOption>(resp, (c) => ({
      id: String(c.id ?? ''), label: _contactLabel(c as Record<string, unknown>),
    })).map((c) => ({ value: c.id, label: c.label })),
  );

export const resolveContactFacet = (ids: string[]) =>
  Contacts.list({ page_size: 200, id: ids.join(',') }).then((resp) =>
    unwrapList<EntityOption>(resp, (c) => ({
      id: String(c.id ?? ''), label: _contactLabel(c as Record<string, unknown>),
    })).map((c) => ({ value: c.id, label: c.label })),
  );

const searchContactsForAccount = (accountId: string) => (q: string): Promise<EntityOption[]> =>
  Contacts.list({ account_id: accountId, page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, (c) => ({
      id: String(c.id ?? ''),
      label: _contactLabel(c as Record<string, unknown>),
      hint: typeof c.title === 'string' && c.title.length > 0
        ? c.title
        : typeof c.email === 'string' && c.email.length > 0
          ? c.email
          : null,
    })),
  );

const loadContactsForAccount = (accountId: string) => (): Promise<EntityOption[]> =>
  Contacts.list({ account_id: accountId, page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, (c) => ({
      id: String(c.id ?? ''),
      label: _contactLabel(c as Record<string, unknown>),
      // Surface the title (or email as fallback) as a secondary hint so the
      // picker still shows context even when two contacts share a first name.
      hint: typeof c.title === 'string' && c.title.length > 0
        ? c.title
        : typeof c.email === 'string' && c.email.length > 0
          ? c.email
          : null,
    })),
  );

// ─── Any contact (not limited to one account) ───────────────────────────────
// For anchoring work to a PERSON when no account is picked first - a Talent
// Solutions task (2026-12-11). Same list, label and hint as ContactPicker,
// without the account filter; the server already limits it to the viewer's
// division and scope.
const _anyContactOption = (c: Record<string, unknown>): EntityOption => ({
  id: String(c.id ?? ''),
  label: _contactLabel(c),
  hint: typeof c.account_name === 'string' && c.account_name ? c.account_name : null,
});

export const AnyContactPicker = ({
  value, onChange, disabled, testid,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={() => Contacts.list({ page_size: 200 }).then((r) => unwrapList<EntityOption>(r, _anyContactOption))}
    searchLoader={(q) => Contacts.list({ page_size: 50, q }).then((r) => unwrapList<EntityOption>(r, _anyContactOption))}
    placeholder="Pick a contact"
    emptyMessage="No contacts yet."
    disabled={disabled}
    testid={testid ?? 'picker-any-contact'}
  />
);

// ─── Talent Solutions leads and opportunities ───────────────────────────────
// The Staffing lists (`/staffing/leads`, `/staffing/requirements`): the
// Services Lead / Opportunity pickers read routes Staffing cannot reach.
const _staffingLeadOption = (l: Record<string, unknown>): EntityOption => ({
  id: String(l.id ?? ''),
  label: String(l.subject ?? '—'),
  hint: l.account_name ? String(l.account_name) : null,
});

export const StaffingLeadPicker = ({
  value, onChange, disabled, testid,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={() => Staffing.leads({ status: 'new,working', page_size: 200 }).then((r) => unwrapList<EntityOption>(r, _staffingLeadOption))}
    searchLoader={(q) => Staffing.leads({ status: 'new,working', page_size: 50, q }).then((r) => unwrapList<EntityOption>(r, _staffingLeadOption))}
    placeholder="Pick a lead"
    emptyMessage="No open leads yet."
    disabled={disabled}
    testid={testid ?? 'picker-staffing-lead'}
  />
);

const _requirementOption = (q: Record<string, unknown>): EntityOption => ({
  id: String(q.id ?? ''),
  label: String(q.title ?? '—'),
  hint: [q.short_id, q.account_name].filter(Boolean).join(' · ') || null,
});

export const StaffingOpportunityPicker = ({
  value, onChange, disabled, testid,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={() => Staffing.requirements({ status: 'open', page_size: 200 }).then((r) => unwrapList<EntityOption>(r, _requirementOption))}
    searchLoader={(q) => Staffing.requirements({ status: 'open', page_size: 50, q }).then((r) => unwrapList<EntityOption>(r, _requirementOption))}
    placeholder="Pick an opportunity"
    emptyMessage="No open opportunities yet."
    disabled={disabled}
    testid={testid ?? 'picker-staffing-opportunity'}
  />
);

export const ContactPicker = ({
  accountId, value, onChange, disabled, testid, reloadKey, onAddNew,
}: {
  accountId: string | null;
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  /** Bump to force a re-fetch — used by callers that create a new contact
   *  inline and want it to appear in the dropdown immediately. Combined
   *  with accountId so an account switch still refetches. */
  reloadKey?: string | number;
  /** Optional "+ Add new" footer — wire to an inline create-contact modal. */
  onAddNew?: () => void;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadContactsForAccount(accountId ?? '')}
    searchLoader={accountId ? searchContactsForAccount(accountId) : undefined}
    placeholder={accountId ? 'Pick a contact' : 'Pick an account first'}
    emptyMessage="No contacts on this account."
    dependencyKey={accountId}
    reloadKey={`${accountId ?? ''}::${reloadKey ?? ''}`}
    onAddNew={onAddNew}
    addNewLabel="Add new contact"
    disabled={disabled}
    testid={testid ?? 'picker-contact'}
  />
);

// ─── Users (directory) ──────────────────────────────────────────────────────

const loadUsers = (roleFilter?: string, roles?: readonly string[]) => (): Promise<EntityOption[]> =>
  // `GET /users` filters by ONE role only, so a multi-role ask is fetched whole
  // and narrowed here. Safe: the directory is already manager+ gated to read,
  // and every caller passing `roles` is itself behind a manager+ gate.
  Users.directory(roles ? undefined : roleFilter).then((rows) => {
    const all = Array.isArray(rows) ? rows : [];
    const list = roles
      ? all.filter((u) => !!u.role && (roles as readonly string[]).includes(u.role))
      : all;
    const nameOf = (u: UserDirectoryItem) =>
      u.full_name || `${u.first_name} ${u.last_name}`.trim() || u.email;
    // A real directory legitimately holds two people with the SAME name (and
    // dev/test accounts seeded twice under different emails). Rendering both
    // as "Kannan Virdhagiri" makes the picker unusable at the exact moment it
    // matters — you cannot tell which one you are assigning work to. Where a
    // name collides, the email disambiguates; where it doesn't, the label stays
    // clean. Fixed HERE so every UserPicker in the app inherits it.
    const counts = list.reduce<Record<string, number>>((acc, u) => {
      const n = nameOf(u);
      acc[n] = (acc[n] ?? 0) + 1;
      return acc;
    }, {});
    return list.map((u: UserDirectoryItem): EntityOption => {
      const name = nameOf(u);
      return {
        id: String(u.id ?? ''),
        label: counts[name] > 1 ? `${name} · ${u.email}` : name,
        hint: u.role ? roleLabel(u.role) : null,
      };
    });
  });

export const UserPicker = ({
  value, onChange, role, roles, disabled, testid, clearable,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  /** Narrow to ONE role, server-side. */
  role?: string;
  /** Narrow to SEVERAL roles. Takes precedence over `role`. Added for owner
   *  reassignment, where the valid set is "roles that may own this record"
   *  (OPPORTUNITY_OWNER_ROLES / LEAD_OWNER_ROLES) rather than a single role —
   *  the old single-role filter meant a deal could not be handed to a sales
   *  manager, who own deals routinely. */
  roles?: readonly string[];
  disabled?: boolean;
  testid?: string;
  /** Show the inline "×". False where the column is NOT NULL — see
   *  AccountPicker. */
  clearable?: boolean;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    clearable={clearable}
    loader={loadUsers(role, roles)}
    placeholder="Pick a user"
    emptyMessage="No eligible users found."
    reloadKey={roles ? roles.join(',') : (role ?? '')}
    disabled={disabled}
    testid={testid ?? 'picker-user'}
  />
);

// ─── Service Offerings ──────────────────────────────────────────────────────

const loadServiceOfferings = (): Promise<EntityOption[]> =>
  ServiceOfferings.list().then((rows) =>
    (Array.isArray(rows) ? rows : []).map((so): EntityOption => ({
      id: String(so.id ?? ''),
      label: `${so.code ?? ''} — ${so.name ?? ''}`.replace(/^ — /, ''),
      hint: null,
    })),
  );

export const ServiceOfferingPicker = ({
  value, onChange, disabled, testid, reloadKey, onAddNew,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  /** Bump to force a re-fetch — used by callers that create a new
   *  offering inline and want it to appear in the dropdown immediately. */
  reloadKey?: string | number;
  /** Optional footer action — appears as "+ Add new" inside the picker
   *  popover. Wire to an inline-create modal in the parent component. */
  onAddNew?: () => void;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadServiceOfferings}
    placeholder="Pick a service offering"
    emptyMessage="No service offerings configured."
    disabled={disabled}
    reloadKey={reloadKey}
    onAddNew={onAddNew}
    addNewLabel="Add service offering"
    testid={testid ?? 'picker-service-offering'}
  />
);

// ─── Industry Types ─────────────────────────────────────────────────────────

/**
 * Industries offered for NEW/EDITED accounts (UAT fix 2026-08-25).
 *
 * Disabled rows are dropped, with the same deliberate exception RegionPicker
 * makes: the industry an account is ALREADY on stays listed (`selectedId`), or
 * editing that account would show an empty picker and a save could blank a
 * field the user never touched.
 */
export const loadIndustryTypesFor = (selectedId?: string | null) => (): Promise<EntityOption[]> =>
  IndustryTypes.list().then((rows) =>
    (Array.isArray(rows) ? rows : [])
      .filter((r) => r.is_active !== false || (selectedId && r.id === selectedId))
      .map((r): EntityOption => ({ id: String(r.id ?? ''), label: String(r.name ?? '—'), hint: null })),
  );

export const IndustryTypePicker = ({
  value, onChange, disabled, testid, reloadKey, onAddNew,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  /** Bump to force a re-fetch — used by callers that create a new industry
   *  inline and want it to appear in the dropdown immediately. */
  reloadKey?: string | number;
  /** Optional footer action — renders "+ Add new industry" in the popover.
   *  Caller decides role gating before passing this. */
  onAddNew?: () => void;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadIndustryTypesFor(value)}
    placeholder="Pick an industry"
    emptyMessage="No industries match."
    disabled={disabled}
    reloadKey={reloadKey}
    onAddNew={onAddNew}
    addNewLabel="Add new industry"
    testid={testid ?? 'picker-industry-type'}
  />
);

// ─── Regions ────────────────────────────────────────────────────────────────

const toRegionOption = (r: RegionRow): EntityOption => ({
  id: r.id,
  label: `${r.name} — ${r.code}`,
  hint: `Currency: ${r.default_currency}`,
  currency: r.default_currency,
});

/**
 * Regions this ACTOR may actually file a record under.
 *
 * A REGION_SCOPED role (rep, pre-sales, manager, restricted partner) may only
 * write in its OWN region — `LeadService.create` and `OpportunityService.create`
 * both raise "Cannot create a … outside your region". Listing every region for
 * those users offered a choice the API was guaranteed to refuse: pick a
 * neighbouring region, fill the whole form, submit, get a permission error on a
 * field the form itself presented. So the list is narrowed to the one region
 * they can use, rather than left wide and enforced only on submit.
 *
 * Non-scoped roles (exec, sales ops, marketing, admins) still see all regions.
 *
 * DISABLED regions are also dropped (2026-08-20). `GET /regions` returns every
 * row including `is_active: false`, and nothing filtered it — so an admin who
 * retired a region saw no effect anywhere, and `delete_region`'s own advice
 * ("or disable this region instead") did nothing. A disabled region must stop
 * being OFFERED for new records; that is what disabling means.
 *
 * Two deliberate exceptions:
 *   - the region a record is ALREADY in stays listed (`selectedId`), or editing
 *     that record would show an empty picker and a save could blank a field the
 *     user never touched;
 *   - FILTER dropdowns (Accounts/Opportunities grids) call `Regions.list()`
 *     directly and are NOT touched — hiding a disabled region there would make
 *     the records still sitting in it unfindable.
 */
export const loadRegionsFor = (
  role?: string | null, ownRegionId?: string | null, selectedId?: string | null,
) => (): Promise<EntityOption[]> =>
  Regions.list().then((rows) => {
    const usable = (Array.isArray(rows) ? rows : []).filter(
      (r) => r.is_active !== false || (selectedId && r.id === selectedId),
    );
    const all = usable.map(toRegionOption);
    if (!isRegionLocked(role) || !ownRegionId) return all;
    const mine = all.filter((o) => o.id === ownRegionId);
    // If a region-LOCKED actor's own region is not in the list, show NOTHING.
    //
    // This used to fall back to the full list, reasoning that an empty picker
    // is a worse dead end than a refused submit. That was defensible while
    // every region was visible to everyone. It is not now: `/regions` returns
    // only this org's rows, so the case this fallback fires on — "your region
    // isn't here" — is exactly the case where showing everything hands a
    // region-locked user the whole catalogue, which is the opposite of what
    // locking them means.
    //
    // The honest dead end is better than the quiet widening: the user sees an
    // empty picker and an administrator fixes their region, rather than the
    // user filing a record in a territory they were never scoped to.
    return mine;
  });

export const RegionPicker = ({
  value, onChange, disabled, testid, reloadKey, onAddNew,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  /** Bump to force a re-fetch — used by callers that create a new region
   *  inline and want it to appear in the dropdown immediately. */
  reloadKey?: string | number;
  /** Optional callback to surface a "+ Add new region" footer in the
   *  popover. Caller decides role gating (`canAddRegion`) before passing this. */
  onAddNew?: () => void;
}) => {
  // Read the actor here rather than making every call site pass it: the scoping
  // rule is a property of WHO IS SIGNED IN, not of the form, and threading it
  // through six call sites is six chances to forget one.
  const { user } = useAuth();
  return (
    <EntityPicker
      value={value}
      onChange={onChange}
      loader={loadRegionsFor(user?.role, user?.region_id, value)}
      placeholder="Pick a region"
      emptyMessage="No regions configured."
      disabled={disabled}
      reloadKey={reloadKey}
      onAddNew={onAddNew}
      addNewLabel="Add new region"
      testid={testid ?? 'picker-region'}
    />
  );
};

// ─── Country (static ISO 3166-1 list) ───────────────────────────────────────

// Backed by the static country list (no server call) — same combobox UX as
// every other picker. The option id IS THE FULL NAME since 0074, because that
// is what `accounts.country` stores (org, 2026-09-09): a code here would have
// meant the picker writing "US" while an import wrote "United States", and one
// country would show as two values in the filter. The hint keeps the code so
// typing either "United States" or "US" still matches — the code remains the
// fast way to type, it is just no longer what gets saved.
const _countryOptions: EntityOption[] = COUNTRIES.map((c) => ({
  id: c.name,
  label: c.name,
  hint: c.code,
}));
const loadCountries = (): Promise<EntityOption[]> => Promise.resolve(_countryOptions);

/** Picks a country, storing the full country NAME (value === name). */
export const CountryPicker = ({
  value, onChange, disabled, testid,
}: {
  value: string;
  onChange: (name: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadCountries}
    placeholder="Select a country"
    emptyMessage="No matching country."
    disabled={disabled}
    testid={testid ?? 'picker-country'}
  />
);

// Re-export the base for callers that need a custom loader.
export { EntityPicker, type EntityOption };
