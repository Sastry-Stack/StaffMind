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

const _oppOption = (o: Record<string, unknown>): EntityOption => ({
  id: String(o.id ?? ''),
  label: String(o.name ?? '—'),
  hint: o.account_name ? String(o.account_name) : null,
});

const loadOpportunities = (): Promise<EntityOption[]> =>
  Opportunities.list({ page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, _oppOption),
  );

const searchOpportunities = (q: string): Promise<EntityOption[]> =>
  Opportunities.list({ page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, _oppOption),
  );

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

const loadLeads = (): Promise<EntityOption[]> =>
  Leads.list({ page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, _leadOption),
  );

const searchLeads = (q: string): Promise<EntityOption[]> =>
  Leads.list({ page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, _leadOption),
  );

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

const _accountOption = (a: Record<string, unknown>): EntityOption => ({
  id: String(a.id ?? ''),
  label: String(a.name ?? a.account_name ?? '—'),
  hint: a.region_name ? String(a.region_name) : null,
  regionId: a.region_id ? String(a.region_id) : null,
});

export const loadAccounts = (): Promise<EntityOption[]> =>
  Accounts.list({ page_size: 200 }).then((resp) =>
    unwrapList<EntityOption>(resp, _accountOption),
  );

const searchAccounts = (q: string): Promise<EntityOption[]> =>
  Accounts.list({ page_size: 50, q }).then((resp) =>
    unwrapList<EntityOption>(resp, _accountOption),
  );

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
  reloadKey?: string | number;
  onAddNew?: () => void;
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
      hint: typeof c.title === 'string' && c.title.length > 0
        ? c.title
        : typeof c.email === 'string' && c.email.length > 0
          ? c.email
          : null,
    })),
  );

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
  reloadKey?: string | number;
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

const loadUsers = (roleFilter?: string, roles?: readonly string[]) => (): Promise<EntityOption[]> =>
  Users.directory(roles ? undefined : roleFilter).then((rows) => {
    const all = Array.isArray(rows) ? rows : [];
    const list = roles
      ? all.filter((u) => !!u.role && (roles as readonly string[]).includes(u.role))
      : all;
    const nameOf = (u: UserDirectoryItem) =>
      u.full_name || `${u.first_name} ${u.last_name}`.trim() || u.email;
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
  role?: string;
  roles?: readonly string[];
  disabled?: boolean;
  testid?: string;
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
  reloadKey?: string | number;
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
  reloadKey?: string | number;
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

const toRegionOption = (r: RegionRow): EntityOption => ({
  id: r.id,
  label: `${r.name} — ${r.code}`,
  hint: `Currency: ${r.default_currency}`,
  currency: r.default_currency,
});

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
    return mine;
  });

export const RegionPicker = ({
  value, onChange, disabled, testid, reloadKey, onAddNew,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  testid?: string;
  reloadKey?: string | number;
  onAddNew?: () => void;
}) => {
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

const _countryOptions: EntityOption[] = COUNTRIES.map((c) => ({
  id: c.name,
  label: c.name,
  hint: c.code,
}));
const loadCountries = (): Promise<EntityOption[]> => Promise.resolve(_countryOptions);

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

export { EntityPicker, type EntityOption };
