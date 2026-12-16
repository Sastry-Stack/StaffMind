/**
 * Staffing — shared vocabulary, pickers and small display helpers.
 *
 * The labels mirror src/services/staffing_rules.py (the server is the source
 * of truth and returns `*_label` fields on every row; these are for the
 * create/edit forms, which need the options before a row exists).
 *
 * Pickers are thin configs of the ONE EntityPicker (rule 12) — never a
 * second dropdown implementation.
 */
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
// A lead ends the way an opportunity ends (Srikanth, 2026-11-30: "the lead
// will be closed as won. Let's call it closed won, closed lost"). "Converted"
// named the MECHANISM — requirements were created; "Closed Won" names the
// OUTCOME, which is what a salesperson is measured on and what the word has
// to carry on a card. These values are the server's emitted vocabulary
// (staffing_rules.LEAD_STATUS_LABELS), not the stored enum, so the Services
// Leads page keeps its own "converted" meaning untouched.
export const LEAD_STATUSES: { value: string; label: string; tone: Tone }[] = [
  { value: 'new', label: 'New', tone: 'info' },
  // 2026-12-10: the middle stage is the first meeting, where discovery
  // happens - the server's label (staffing_rules.LEAD_STATUS_LABELS).
  { value: 'working', label: 'First meeting / Discovery', tone: 'warning' },
  { value: 'closed_won', label: 'Closed Won', tone: 'success' },
  // Destructive, not neutral: a lost pursuit reads as a loss everywhere else
  // in the platform (StatusBadge's shared dictionary agrees), and grey made
  // it look like an administrative state rather than an outcome.
  { value: 'closed_lost', label: 'Closed Lost', tone: 'destructive' },
];
const LEAD_TONE: Record<string, Tone> = Object.fromEntries(LEAD_STATUSES.map((s) => [s.value, s.tone]));

/** The Staffing roles' names — a slice of the ONE list (`USER_ROLE_LABEL` in
 *  lib/roles.ts), so a rename there reaches every Staffing screen too. The
 *  value stays `staffing_head` (RBAC sets, seeds, the users table); only the
 *  words change. */
export const STAFFING_ROLE_LABEL: Record<string, string> = Object.fromEntries(
  ['staffing_head', 'account_manager', 'recruiter', 'org_admin', 'super_admin']
    .map((r) => [r, USER_ROLE_LABEL[r]]),
);

/** Shared form-control classes, identical to the Services create forms. */
export const INPUT_CLS =
  'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
export const LABEL_CLS = 'mb-1 block text-xs font-medium text-muted-foreground';

// ─── Pickers ─────────────────────────────────────────────────────────────────

const loadHiringManagers = (accountId: string) => (): Promise<EntityOption[]> =>
  Contacts.list({ account_id: accountId, is_hiring_manager: true, page_size: 200 }).then((resp) => {
    const items = ((resp as { items?: Record<string, unknown>[] }).items ?? []) as Record<string, unknown>[];
    return items.map((c) => ({
      id: String(c.id ?? ''),
      label: `${c.first_name ?? ''} ${c.last_name ?? ''}`.trim() || String(c.email ?? 'Contact'),
      hint: (c.contact_department as string) || (c.title as string) || null,
    }));
  });

/** Only the HIRING MANAGERS on one account — a Staffing lead or requirement
 *  is raised against the person who owns the role. */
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

/** People in the Staffing division — who a lead or requirement may be
 *  assigned to. Open to every Staffing role (GET /users/staffing-team). */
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

/** A labelled read-only field on a detail page. */
export const Field = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <div className="flex items-start justify-between gap-4 border-b border-border/60 py-2 text-sm last:border-b-0">
    <span className="shrink-0 text-muted-foreground">{label}</span>
    <span className="min-w-0 text-right font-medium text-foreground">{children ?? '—'}</span>
  </div>
);
