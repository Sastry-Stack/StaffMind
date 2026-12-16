/**
 * Shared taxonomy + types for the Contact create/edit form and the Contacts
 * page's own display/sort/filter logic. Split out so both pages/Contacts.tsx
 * and components/contacts/CreateContactModal.tsx can import the SAME source
 * (CLAUDE.md rule 12 — one definition, not two copies drifting apart).
 */
import type { Contact } from '@/lib/types';

export type AccountPickerItem = {
  id: string;
  name: string;
  domain: string | null;
  region_name: string | null;
  industry: string | null;
};

export const ROLE_OPTIONS: { value: Contact['role']; label: string }[] = [
  { value: 'decision-maker', label: 'Decision Maker' },
  { value: 'champion',       label: 'Champion' },
  { value: 'influencer',     label: 'Influencer' },
  { value: 'user',           label: 'User' },
  { value: 'blocker',        label: 'Blocker' },
];

export const ROLE_LABEL: Record<string, string> = Object.fromEntries(
  ROLE_OPTIONS.map((o) => [o.value, o.label]),
);

// Lifecycle stages map onto the app's existing taxonomies:
//   - prospect / active_customer / inactive / lost  → AccountStatus (src/models/account.py)
//   - lead                                          → LeadStatus workflow
//   - opportunity                                   → Opportunity workflow (qualifying → closing)
// "Lost" maps to AccountStatus.LOST / AccountStatus.DO_NOT_PURSUE.
export const LIFECYCLE_OPTIONS: { value: string; label: string }[] = [
  { value: 'prospect',    label: 'Prospect' },
  { value: 'lead',        label: 'Lead' },
  { value: 'opportunity', label: 'Opportunity' },
  { value: 'customer',    label: 'Customer' },
  { value: 'inactive',    label: 'Inactive' },
  { value: 'lost',        label: 'Lost' },
];

// Lead status options are conditional on the chosen lifecycle stage. The
// keys here mirror the LIFECYCLE_OPTIONS values above. Statuses inside
// each bucket map to the app's underlying enums where possible:
//   - "lead" bucket    → LeadStatus enum (src/models/lead.py)
//   - "opportunity"    → OpportunityStage (qualifying / developing / proposing / closing)
//   - "customer"       → post-sale lifecycle (onboarding, active, at-risk, renewal)
export const LEAD_STATUS_BY_LIFECYCLE: Record<string, { value: string; label: string }[]> = {
  prospect: [
    { value: 'new',              label: 'New' },
    { value: 'outreach_pending', label: 'Outreach pending' },
    { value: 'cold_outreach',    label: 'Cold outreach' },
  ],
  lead: [
    { value: 'new',                label: 'New' },
    { value: 'attempting_contact', label: 'Attempting contact' },
    { value: 'engaged',            label: 'Engaged' },
    { value: 'qualified',          label: 'Qualified' },
    { value: 'disqualified',       label: 'Disqualified' },
  ],
  opportunity: [
    { value: 'qualifying', label: 'Qualifying' },
    { value: 'developing', label: 'Developing' },
    { value: 'proposing',  label: 'Proposing' },
    { value: 'closing',    label: 'Closing' },
  ],
  customer: [
    { value: 'onboarding',  label: 'Onboarding' },
    { value: 'active',      label: 'Active' },
    { value: 'at_risk',     label: 'At risk' },
    { value: 'renewal_due', label: 'Renewal due' },
  ],
  inactive: [
    { value: 'nurture',      label: 'Nurture' },
    { value: 're_engagement', label: 'Re-engagement pending' },
  ],
  lost: [
    { value: 'lost_no_decision', label: 'Lost — no decision' },
    { value: 'lost_competitor',  label: 'Lost — to competitor' },
    { value: 'lost_bad_fit',     label: 'Lost — bad fit' },
    { value: 'do_not_pursue',    label: 'Do not pursue' },
  ],
};

// Flattened union — used by the table column display (labelFor) and the
// chip-filter dropdown which lists every distinct status across stages.
export const LEAD_STATUS_OPTIONS: { value: string; label: string }[] = (() => {
  const seen = new Set<string>();
  const out: { value: string; label: string }[] = [];
  Object.values(LEAD_STATUS_BY_LIFECYCLE).forEach((bucket) => {
    bucket.forEach((opt) => {
      if (!seen.has(opt.value)) { seen.add(opt.value); out.push(opt); }
    });
  });
  return out;
})();

export const PREFERRED_CHANNEL_OPTIONS: { value: string; label: string }[] = [
  { value: 'email',    label: 'Email' },
  { value: 'phone',    label: 'Phone' },
  { value: 'sms',      label: 'SMS' },
  { value: 'whatsapp', label: 'WhatsApp' },
  { value: 'teams',    label: 'Microsoft Teams' },
  { value: 'slack',    label: 'Slack' },
  { value: 'linkedin', label: 'LinkedIn' },
  { value: 'other',    label: 'Other' },
];

export const labelFor = (
  opts: { value: string; label: string }[],
  value: string | null | undefined,
): string | null => (value ? opts.find((o) => o.value === value)?.label ?? value : null);

/** Make a typed URL storable, accepting the form people actually type.
 *
 *  Nobody types the scheme. "linkedin.com/in/jane" is what comes off a business
 *  card, and the field used to be `type="url"`, so the browser silently refused
 *  to submit the whole form until you went back and added "https://" — with a
 *  tooltip that says "Please enter a URL" over something that plainly is one.
 *
 *  The rule is deliberately "prepend unless it ALREADY starts http(s)://",
 *  not "unless it has some scheme". A stored `javascript:...` reaching an
 *  `href` is an XSS vector, and this way it becomes `https://javascript:...`
 *  — inert, and nothing the person typed is thrown away without telling them.
 *  Leading slashes go first so a protocol-relative "//host/path" does not
 *  become "https:////host/path".
 */
export const normalizeUrl = (raw: string | null | undefined): string | null => {
  const v = (raw ?? '').trim().replace(/^\/+/, '');
  if (!v) return null;
  return /^https?:\/\//i.test(v) ? v : `https://${v}`;
};

export const roleColors: Record<string, string> = {
  'decision-maker': 'bg-primary/10 text-primary',
  influencer: 'bg-info/10 text-info',
  champion: 'bg-success/10 text-success',
  blocker: 'bg-destructive/10 text-destructive',
  user: 'bg-muted text-muted-foreground',
};
