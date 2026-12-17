import { EntityPicker, type EntityOption } from '@/components/pickers/EntityPicker';
import { StatusBadge } from '@/components/enterprise';
import { Contacts, Staffing } from '@/lib/api/endpoints';
import type { Tone } from '@/components/enterprise/tone';
import { USER_ROLE_LABEL } from '@/lib/roles';
import { cn } from '@/lib/utils';

export const STAFFING_TYPES: { value: string; label: string }[] = [
  { value: 'tm_consulting', label: 'T&M / Consulting' },
  { value: 'full_time', label: 'Full-Time' },
  { value: 'sow_package', label: 'SOW / Package' },
  { value: 'enterprise_account', label: 'Enterprise Account' },
];
export const STAFFING_TYPE_LABEL: Record<string, string> = Object.fromEntries(
  STAFFING_TYPES.map((t) => [t.value, t.label]),
);

export const LEAD_ORIGINS: { value: string; label: string }[] = [
  { value: 'sales_outreach', label: 'Sales outreach' },
  { value: 'hiring_manager', label: 'Hiring manager' },
];

export const WORK_MODES: { value: string; label: string }[] = [
  { value: 'onsite', label: 'Onsite' },
  { value: 'hybrid', label: 'Hybrid' },
  { value: 'remote', label: 'Remote' },
];
export const LEAD_STATUSES: { value: string; label: string; tone: Tone }[] = [
  { value: 'new', label: 'New', tone: 'info' },
  { value: 'working', label: 'First meeting / Discovery', tone: 'warning' },
  { value: 'closed_won', label: 'Closed Won', tone: 'success' },
  { value: 'closed_lost', label: 'Closed Lost', tone: 'destructive' },
];
const LEAD_TONE: Record<string, Tone> = Object.fromEntries(LEAD_STATUSES.map((s) => [s.value, s.tone]));

export const STAFFING_ROLE_LABEL: Record<string, string> = Object.fromEntries(
  ['staffing_head', 'account_manager', 'recruiter', 'org_admin', 'super_admin']
    .map((r) => [r, USER_ROLE_LABEL[r]]),
);

export const INPUT_CLS =
  'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
export const LABEL_CLS = 'mb-1 block text-xs font-medium text-muted-foreground';


const loadHiringManagers = (accountId: string) => (): Promise<EntityOption[]> =>
  Contacts.list({ account_id: accountId, is_hiring_manager: true, page_size: 200 }).then((resp) => {
    const items = ((resp as { items?: Record<string, unknown>[] }).items ?? []) as Record<string, unknown>[];
    return items.map((c) => ({
      id: String(c.id ?? ''),
      label: `${c.first_name ?? ''} ${c.last_name ?? ''}`.trim() || String(c.email ?? 'Contact'),
      hint: (c.contact_department as string) || (c.title as string) || null,
    }));
  });

export const HiringManagerPicker = ({
  accountId, value, onChange, disabled, reloadKey, onAddNew,
}: {
  accountId: string | null;
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  reloadKey?: string | number;
  onAddNew?: () => void;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadHiringManagers(accountId ?? '')}
    placeholder={accountId ? 'Pick the hiring manager' : 'Pick an account first'}
    emptyMessage="No hiring managers on this account yet."
    dependencyKey={accountId}
    reloadKey={`${accountId ?? ''}::${reloadKey ?? ''}`}
    onAddNew={onAddNew}
    addNewLabel="Add hiring manager"
    disabled={disabled}
    testid="picker-hiring-manager"
  />
);

const loadTeam = (): Promise<EntityOption[]> =>
  Staffing.team().then((rows) =>
    rows.map((u) => ({ id: u.id, label: u.name, hint: STAFFING_ROLE_LABEL[u.role] ?? u.role })),
  );

export const StaffingOwnerPicker = ({
  value, onChange, disabled, clearable = false,
}: {
  value: string;
  onChange: (id: string, opt: EntityOption | null) => void;
  disabled?: boolean;
  clearable?: boolean;
}) => (
  <EntityPicker
    value={value}
    onChange={onChange}
    loader={loadTeam}
    placeholder="Pick a person"
    emptyMessage="No Staffing users yet."
    disabled={disabled}
    clearable={clearable}
    testid="picker-staffing-owner"
  />
);

export const Field = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="flex items-start justify-between gap-4 border-b border-border/60 py-2 text-sm last:border-b-0">
    <span className="shrink-0 text-muted-foreground">{label}</span>
    <span className="min-w-0 text-right font-medium text-foreground">{children ?? '—'}</span>
  </div>
);
