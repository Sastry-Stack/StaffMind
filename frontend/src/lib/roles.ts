/**
 * Role helpers — the ONE place the frontend mirrors the server-side RBAC gates
 * (CLAUDE.md rule 12: no per-page role literals scattered around). These must
 * track the backend: MANAGER_PLUS_ROLES mirrors `DELETE_ROLES` in services/base.py —
 * rule 13's ONE soft-delete standard for every business record.
 *
 * The UI only *hides* actions the user can't perform — the server enforces the
 * real gate (a hidden button is convenience, not security).
 */
export const MANAGER_PLUS_ROLES = ['sales_manager', 'exec', 'org_admin', 'super_admin', 'staffing_head'] as const;
export const ADMIN_ROLES = ['org_admin', 'super_admin'] as const;

export const isManagerPlus = (role?: string | null): boolean =>
  !!role && (MANAGER_PLUS_ROLES as readonly string[]).includes(role);

export const isAdmin = (role?: string | null): boolean =>
  !!role && (ADMIN_ROLES as readonly string[]).includes(role);

// ─── RBAC WRITE gates — mirror src/services/base.py (keep in lock-step) ──────
// These decide whether the UI shows create/edit affordances. The SERVER is the
// real gate; hiding a button the user can't use is convenience, not security.
// Policy (2026-07-16): Marketing owns lead-gen → Leads + Contacts, never
// Opportunities/Accounts. Pre-Sales → view + Contacts. Sales Ops → full write.
// Delivery PMO → no pipeline writes.
export const PIPELINE_WRITE_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin', 'restricted_partner',
  // Staffing roles (2026-11-25) write STAFFING accounts / contacts / leads.
  // The division partition keeps every Services record out of their reach.
  'staffing_head', 'account_manager', 'recruiter',
] as const;

// ─── Staffing division (2026-11-25) — mirrors src/core/division.py ───────────
export const STAFFING_ROLES = ['staffing_head', 'account_manager', 'recruiter'] as const;
/** Staffing Head + admins: undo a won position, delete Staffing records. */
export const STAFFING_MANAGER_ROLES = ['staffing_head', 'org_admin', 'super_admin'] as const;
export const isStaffingRole = (role?: string | null): boolean =>
  !!role && (STAFFING_ROLES as readonly string[]).includes(role);
export const isStaffingManager = (role?: string | null): boolean =>
  !!role && (STAFFING_MANAGER_ROLES as readonly string[]).includes(role);
export const LEAD_WRITE_ROLES = [...PIPELINE_WRITE_ROLES, 'marketing_lead'] as const;
export const CONTACT_WRITE_ROLES = [...PIPELINE_WRITE_ROLES, 'marketing_lead', 'pre_sales'] as const;

// ─── Who may RECEIVE a pipeline record on reassignment ──────────────────────
// Mirrors OPPORTUNITY_OWNER_ROLES / LEAD_OWNER_ROLES in services/base.py.
// The TARGET of a reassignment, not the actor — the actor is manager+
// (isManagerPlus). These narrow the owner picker so a deal can't be handed to
// someone who has no permission to work it, which would strand it silently.
// Written as literals because the mirror test parses this file; the backend
// DERIVES the same sets from the write lists, and the test compares the two.
export const OPPORTUNITY_OWNER_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin',
] as const;
/** Leads add Marketing — lead-gen is their job. Not opportunities: marketing
 *  owns leads, sales owns deals (the split MQL/SQL already encodes). */
export const LEAD_OWNER_ROLES = [...OPPORTUNITY_OWNER_ROLES, 'marketing_lead'] as const;

/** May create/edit Accounts + Opportunities (the pipeline). */
export const canWritePipeline = (role?: string | null): boolean =>
  !!role && (PIPELINE_WRITE_ROLES as readonly string[]).includes(role);
/** May create/edit Leads (pipeline roles + Marketing). */
export const canWriteLeads = (role?: string | null): boolean =>
  !!role && (LEAD_WRITE_ROLES as readonly string[]).includes(role);
/** May create/edit Contacts (pipeline roles + Marketing + Pre-Sales). */
export const canWriteContacts = (role?: string | null): boolean =>
  !!role && (CONTACT_WRITE_ROLES as readonly string[]).includes(role);

// ─── DOCUMENT self-delete — mirrors `self_delete_refusal` in
// src/services/document_rules.py. Four conditions, all required. The button is
// hidden rather than shown-and-403'd, so this HAS to track the backend: a
// divergence here is a control the user can see and cannot use.
//
// Deliberately NOT a second rule. If the backend's fence changes, change it
// there first and mirror it here — the server is the authority; this only
// decides whether to draw a button.

/** A never-completed upload: the uploader's own housekeeping, not a document. */
export const DOCUMENT_INCOMPLETE_STATUSES = ['pending_upload', 'failed'] as const;

/** A `contract` document in one of these states is read elsewhere as evidence
 *  the deal is real (the closed-won readiness rung, the Living Timeline). */
export const DOCUMENT_CONTRACT_EVIDENCE_STATUSES = [
  'uploaded', 'ready', 'archived',
] as const;

/** May this person remove THIS document under the self-delete rule?
 *  Manager+ is a separate, wider path — see `canRemoveDocument`. */
export const canSelfDeleteDocument = (
  doc: { status: string; category?: string | null;
         owner_user_id?: string | null; uploaded_by_user_id?: string | null },
  user: { id?: string | null; role?: string | null } | null | undefined,
  entityWriteRoles: readonly string[],
): boolean => {
  if (!user?.id || !user?.role) return false;
  // Keyed on BOTH columns, as the server is: they are equal today, but
  // "I uploaded it" is the fact that should carry the right if ownership is
  // ever reassigned.
  const mine = doc.uploaded_by_user_id === user.id || doc.owner_user_id === user.id;
  if (!mine) return false;
  if (user.role === 'restricted_partner') return false;
  if (!entityWriteRoles.includes(user.role)) return false;
  if (
    (doc.category ?? '') === 'contract'
    && (DOCUMENT_CONTRACT_EVIDENCE_STATUSES as readonly string[]).includes(doc.status)
  ) return false;
  return true;
};

// ─── BULK IMPORT gate — mirrors `_IMPORT_ROLES` / `_roles_for` in
// src/services/bulk_import_service.py. It IS the create gate now, per entity:
// 2026-08-19 opened leads ("people who can create leads can import them"), and
// 2026-11-17 extended the same principle to the rest — whoever may create one
// record may create many. Opportunities included at the org's instruction;
// they stay behind duplicate review (AUTO_COMMIT_ENTITIES) so widening WHO may
// upload never widened WHAT lands unreviewed.
//
// `restricted_partner` is carved out of the three NEW entities and left alone
// on leads, exactly as the server does: an external, account-scoped actor gets
// no bulk-write path into the org's own records, but a live permission is not
// removed on the way past. Keep both sides in step — this helper exists so a
// page cannot offer an Import button the server will 403.
const IMPORT_EXTERNAL_ROLES: readonly string[] = ['restricted_partner'];

export const canImport = (entity: 'account' | 'contact' | 'lead' | 'opportunity',
                          role?: string | null): boolean => {
  if (entity === 'lead') return canWriteLeads(role);
  if (!!role && IMPORT_EXTERNAL_ROLES.includes(role)) return false;
  return entity === 'contact' ? canWriteContacts(role) : canWritePipeline(role);
};

// ─── Catalogue ADD (service offering, lead source) ───────────────────────────
// Mirrors CATALOG_CREATE_ROLES in src/services/base.py. 2026-08-12: whoever
// captures a lead or deal can ADD a missing offering / source inline, instead of
// dead-ending until an admin does it.
//
// ADD only. Renaming or deleting a catalogue row rewrites how every historical
// record reports, so those stay admin-only (`isAdmin`) on both sides.
//
// `restricted_partner` is excluded even though it can write pipeline — an
// external, account-scoped actor does not extend the org's own catalogue.
export const CATALOG_CREATE_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'marketing_lead',
  'exec', 'org_admin', 'super_admin',
] as const;

/** May ADD a service offering / lead source inline while capturing a record. */
export const canAddCatalogEntry = (role?: string | null): boolean =>
  !!role && (CATALOG_CREATE_ROLES as readonly string[]).includes(role);

// ─── Region scope ────────────────────────────────────────────────────────────
// Mirrors REGION_SCOPED_ROLES in src/services/base.py. These roles may only
// WRITE records in their own region — `LeadService.create` and
// `OpportunityService.create` both refuse any other region outright.
//
// `sales_rep` and `sales_manager` were removed 2026-08-12 to follow the backend
// amendment made the same day: they are cross-region now. While this list still
// named them, the region picker narrowed to the signed-in user's own region and
// hid the "+ Add new region" footer — showing a rep ONE region the API would
// have accepted any of. A mirror that lags the thing it mirrors is worse than
// no mirror: it refuses in the UI what the server permits, with no error to
// explain it.
export const REGION_SCOPED_ROLES = [
  'pre_sales', 'restricted_partner',
] as const;

/** True when this role can only ever file records in its OWN region. */
export const isRegionLocked = (role?: string | null): boolean =>
  !!role && (REGION_SCOPED_ROLES as readonly string[]).includes(role);

/**
 * May ADD a region. Narrower than `canAddCatalogEntry` — and the reason is Iron
 * Rule 4, not trust: a region-locked role could create a region and then be
 * refused every attempt to file anything under it, so the control would be a
 * button that always fails. Derived from the same two lists as the backend's
 * REGION_CREATE_ROLES so the two cannot drift.
 */
export const canAddRegion = (role?: string | null): boolean =>
  canAddCatalogEntry(role) && !isRegionLocked(role);

// ─── Lead qualification at CREATE time (2026-08-13 spec §3) ──────────────────
// Mirrors MQL_APPROVE_ROLES / SQL_APPROVE_AT_CREATE_ROLES in src/services/base.py.
// The create screen shows only the gate the signed-in role can actually decide;
// the SERVICE refuses anything else, so a mismatch here is a visible 403 rather
// than a silently dropped tick.
export const MQL_APPROVE_ROLES = [
  'marketing_lead', 'sales_manager', 'exec', 'org_admin', 'super_admin',
] as const;

// `marketing_lead` is absent on purpose: the spec puts MQL with Marketing and
// SQL with Sales, and letting lead-gen sales-qualify its own leads would erase
// the separation the two gates exist to maintain.
export const SQL_APPROVE_AT_CREATE_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin',
] as const;

/** May tick "MQL Approval" (and give a score) on the lead create form. */
export const canApproveMqlAtCreate = (role?: string | null): boolean =>
  !!role && (MQL_APPROVE_ROLES as readonly string[]).includes(role);

/** May tick "SQL Approval" on the lead create form. No score — SQL is yes/no. */
export const canApproveSqlAtCreate = (role?: string | null): boolean =>
  !!role && (SQL_APPROVE_AT_CREATE_ROLES as readonly string[]).includes(role);

// ─── Roles a person may REQUEST while waiting for access ────────────────────
//
// Mirrors `_SELF_REGISTRATION_FORBIDDEN_ROLES` in src/routers/auth.py, which
// is the authority — the server refuses anything outside it, so this list only
// decides what the picker OFFERS. Keep the two in lock-step
// (frontend/src/lib/roles.requestable.test.ts pins the exclusions).
//
// Excluded, and why:
//   super_admin          — tenant-wide authority is never self-selected
//   platform_admin       — IAM-04: a platform role is never grantable from
//                          inside a tenant, and this is the widest such path
//   delivery_pmo_system  — a machine actor for the nightly feed; it never
//                          signs in, so offering it would be nonsense
//
// `org_admin` and `exec` ARE offered on purpose. It is only ever a REQUEST —
// an administrator still decides — and the case where somebody genuinely is
// the new admin is exactly when saying so is most useful.
export const NEVER_REQUESTABLE_ROLES = [
  'super_admin', 'platform_admin', 'delivery_pmo_system',
] as const;

export const REQUESTABLE_ROLES: readonly { value: string; label: string }[] = [
  { value: 'sales_rep', label: 'Sales Rep' },
  { value: 'pre_sales', label: 'Pre-Sales' },
  { value: 'marketing_lead', label: 'Marketing Lead' },
  { value: 'sales_ops', label: 'Sales Ops' },
  { value: 'sales_manager', label: 'Sales Manager' },
  { value: 'exec', label: 'Executive' },
  { value: 'delivery_pmo_user', label: 'Delivery PMO' },
  { value: 'restricted_partner', label: 'Restricted Partner' },
  { value: 'org_admin', label: 'Org Admin' },
] as const;

// ─── Role NAMES — the one place a role code becomes words ────────────────────
/** What every screen calls each role. The CODE (`staffing_head`, …) is what the
 *  server and database store and never changes; only these words do. One list,
 *  so a rename reaches every screen at once. It once didn't: `staffing_head`
 *  was renamed "Head of Operations" in the Staffing dropdown, while the user
 *  menu still built its label from the code and said "Staffing Head" — one
 *  role, two names (2026-12-03). Tombstone: `roles.label.test.ts`. */
export const USER_ROLE_LABEL: Record<string, string> = {
  sales_rep: 'Sales Rep',
  pre_sales: 'Pre-Sales',
  marketing_lead: 'Marketing Lead',
  sales_ops: 'Sales Ops',
  sales_manager: 'Sales Manager',
  exec: 'Executive',
  restricted_partner: 'Restricted Partner',
  org_admin: 'Org Admin',
  super_admin: 'Super Admin',
  delivery_pmo_user: 'Delivery PMO',
  delivery_pmo_system: 'Delivery PMO (System)',
  staffing_head: 'Head of Operations',
  account_manager: 'Account Executive',
  recruiter: 'Recruiter',
};

/** A role's name for display. An unknown code (a role added on the server and
 *  not yet named here) falls back to its words, never to a blank. */
export const roleLabel = (code?: string | null): string => {
  if (!code) return '—';
  return USER_ROLE_LABEL[code]
    ?? code.split('_').map((w) => (w ? w[0].toUpperCase() + w.slice(1) : '')).join(' ');
};
