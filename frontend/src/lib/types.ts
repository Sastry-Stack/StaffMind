/**
 * Shared TypeScript interfaces for the live, backend-wired UI.
 *
 * Pass-3 #2: these were previously hung off `src/data/demoData.ts` (which still
 * holds prototype seed arrays). They now live here so pages/components can
 * import a stable type contract without dragging in the demo fixtures.
 *
 * NOTE: these mirror what the API adapters in `lib/api/adapters.ts` produce
 * after coercing the backend response. They are NOT the raw backend record
 * shapes — those stay loosely-typed as `RemoteRecord` in `lib/api/endpoints.ts`.
 */
import type { Currency } from './format';

// Lead status — mirrors the backend LeadStatus enum (src/models/lead.py).
// The legacy 4-value union ('new' | 'contacted' | 'qualified' | 'unqualified')
// drifted from the backend, which is the root cause of the stat-card mismatch
// flagged in the Phase-0 Leads redesign. Now aligned with backend reality.
export type LeadStatus =
  | 'new'
  | 'attempting_contact'
  | 'engaged'
  | 'qualified'
  | 'converted'
  | 'disqualified';

export type LeadMqlStatus =
  | 'pending'
  | 'agent_recommended'
  | 'approved'
  | 'rejected'
  | 'not_applicable';

export type LeadSqlStatus = 'pending' | 'approved' | 'rejected';

export interface Lead {
  id: string;
  name: string;
  company: string;
  email: string;
  phone: string;
  source: string;
  status: LeadStatus;
  // MQL / SQL gates from the backend (src/models/lead.py). Phase 0 surfaces
  // them in the qualification panel so the user can drive the real workflow
  // instead of relying on the client-side BANT checklist (which was advisory).
  mqlStatus: LeadMqlStatus;
  sqlStatus: LeadSqlStatus;
  // MQL score from the backend. Null while the lead has never been scored
  // (V&R FR-Q-02). The UI distinguishes "not scored yet" from "scored 0"
  // — the previous fallback of 50 was misleading.
  score: number | null;
  mqlScoredAt?: string | null;
  // Who decided each gate and when (0059). `mqlApprovedAt` is NOT `mqlScoredAt`:
  // a score can exist with no approval behind it. Null renders as "—" on the
  // Lead Details qualification blocks — never a guessed approver.
  mqlApprovedAt?: string | null;
  mqlApprovedBy?: string | null;
  sqlApprovedAt?: string | null;
  sqlApprovedBy?: string | null;
  assignedTo: string;
  createdAt: string;
  lastActivity: string;
  value: number;
  // ISO 4217 code (USD/EUR/etc) for the estimated value. null means the
  // user hasn't picked one yet — UI falls back to the lead's region's
  // default_currency or to USD as a last resort.
  currency?: string | null;
  region: string;
  // The region UUID — needed when the UI wants to disambiguate by region
  // (e.g. defaulting the convert wizard's currency from the region's
  // default_currency). Falls back to '' if not provided by the backend.
  regionId?: string;
  // Commercial model (t_and_m / fixed_bid / managed_services / mixed). Straight
  // from the backend; null when unset. Rendered as a grid column.
  engagementType?: string | null;
  // Slice B additions — these come straight from the backend response so
  // the Edit dialog can pre-populate, and the side panel can render a
  // "stale Xd" badge against first_contact_at (or created_at as fallback).
  subChannel?: string | null;
  accountId?: string | null;
  primaryContactId?: string | null;
  ownerUserId?: string;
  firstContactAt?: string | null;
  // Slice B.1 — denormalized display labels from the backend (the
  // /api/v1/leads endpoints batch-resolve FKs so the UI doesn't have to).
  // Fall back to '—' / null when the related row is missing.
  accountName?: string | null;
  primaryContactName?: string | null;
  ownerName?: string | null;
  regionName?: string | null;
  // Advisory BANT checklist persisted per lead. Null means no criteria
  // have been ticked yet (treated as all-false by the UI).
  bantState?: Record<string, boolean> | null;
  // Opportunity id created when this lead was promoted (status='converted').
  // Null for leads that haven't been converted. Used by the Leads side panel
  // to surface an "Open opportunity →" link on the terminal banner.
  convertedOpportunityId?: string | null;
  // Inline capture (migration 0043) — the person + company as typed on the
  // lead, before any Contact/Account row exists. On convert they seed the
  // Contact + find-or-create the Account. All optional.
  contactFirstName?: string | null;
  contactLastName?: string | null;
  contactTitle?: string | null;
  description?: string | null;
  // Company details of a new-company lead (carried to the account on convert).
  companyWebsite?: string | null;
  companyIndustryTypeId?: string | null;
  companyEmployeeCount?: number | null;
  companyCity?: string | null;
  companyCountry?: string | null;
}

export interface Opportunity {
  id: string;
  /** Human-readable short id (e.g. OPP-6F08B9) — shown + copyable in the UI. */
  shortId: string;
  name: string;
  company: string;
  value: number;
  currency: Currency;
  // Backend taxonomy is qualifying|developing|proposing|closing + closed_won/
  // closed_lost (derived from close_outcome). The legacy 8-step values are
  // kept as a union so test fixtures still type-check, but the live UI only
  // renders the 4-stage backend taxonomy.
  stage:
    | 'qualifying'
    | 'developing'
    | 'proposing'
    | 'closing'
    | 'closed_won'
    | 'closed_lost'
    | 'prospecting'
    | 'qualification'
    | 'discovery'
    | 'solution_design'
    | 'proposal'
    | 'negotiation';
  // True when the deal is closed_won but only PROVISIONALLY (rep-marked, not yet
  // finalized/booked by a manager or a CLM-executed contract). Both map to the
  // 'closed_won' stage; this flag keeps the "won vs booked" distinction visible.
  wonProvisional?: boolean;
  // RD §H / migration 0071 — the FINAL amount captured at close, distinct from
  // `value` (the pursuit estimate, which survives the close unchanged).
  // `undefined` means NOT CAPTURED, in which case the backend books `value`
  // and every won-revenue read falls back to it — so a missing wonAmount must
  // never be rendered as "won nothing".
  wonAmount?: number;
  wonCurrency?: Currency;
  /** 'rep_entry' | 'clm_contract' | 'd365_import' | 'sister_co' — what lets a
   *  reader tell a human's typed figure from a contracted one. */
  wonAmountSource?: string;
  // RD §G forecast-commit seed (H-8): the rep's promise flag. Weighted
  // pipeline only counts promised open deals.
  hasPromise?: boolean;
  probability: number;
  owner: string;
  team: string[];
  serviceLine: string;
  // Service offering UUID — needed when the user edits the deal's
  // service line from the side panel (the picker emits the id, not name).
  serviceOfferingId?: string;
  // Additional (non-primary) offerings for a multi-service deal — display only;
  // the primary serviceLine above owns the revenue.
  additionalServiceOfferings?: { id: string; name: string }[];
  expectedClose: string;
  createdAt: string;
  lastActivity: string;
  region: string;
  // Region UUID — needed when the user edits the deal's region from the
  // side panel and we need to send the id (not the name) to PATCH /details.
  regionId?: string;
  // Account UUID — needed to scope the ContactPicker when editing the
  // deal's primary contact (contacts belong to an account).
  accountId?: string;
  contacts: string[];
  // Primary contact at the customer for this deal. id + denormalized name
  // for display; backend exposes both on OpportunityResponse.
  primaryContactId?: string | null;
  /** Owner's user id. The adapter has always mapped it (owner_user_id); the
   *  type never declared it, so every use was a TS error — which is why the
   *  Engagement column's own reads were already failing typecheck. Needed by
   *  the grid's inline Owner editor to seed its select. */
  ownerUserId?: string | null;
  /** Commercial model (t_and_m / fixed_bid / managed_services / mixed), also
   *  already mapped by the adapter and previously undeclared. */
  engagementType?: string | null;
  primaryContactName?: string | null;
  daysInStage: number;
  notes: string;
  // Backend `heat` field (Opportunity.heat enum: hot | warm | cold).
  // Optional because the legacy fixtures don't populate it; adapter
  // fills it from r.heat when present.
  heat?: 'hot' | 'warm' | 'cold' | string;
  // The lead this opportunity was promoted from. Null/undefined for
  // opportunities created directly (no lead origin). Used by the Deal
  // detail page to surface a back-link to the originating lead.
  originatingLeadId?: string | null;
  // Audit-trail fields captured by the Mark-Deal-as-Won / Lost modals.
  // Surfaced in the side panel's CLOSE OUTCOME section when the deal is
  // in a terminal stage. Null for active deals.
  /** Multi-valued since 2026-08-13 — a deal is rarely won for one reason. */
  closedWonReasons?: string[];
  closedWonNotes?: string | null;
  closedLostReason?: string | null;
  closedLostCompetitor?: string | null;
  closedLostNotes?: string | null;
  // Live competitor intelligence captured during the active sales cycle.
  // Free-text narrative; surfaced in the side panel's COMPETITOR
  // INTELLIGENCE block as an inline-editable textarea.
  competitorIntel?: string | null;
  // CLM (Contract Lifecycle Management) mirror — populated by the
  // backend's ClaimStatusService from the external CLM tool. Null means
  // no CLM record yet (deal hasn't entered legal review). Read-only —
  // the CLM tool is the source of truth.
  clmStatus?: ClmStatus | null;
}

export interface ClmStatus {
  ndaStatus: string | null;
  msaStatus: string | null;
  sowStatus: string | null;
  redlineState: string | null;
  lastSyncedAt: string | null;
}

export interface Contact {
  id: string;
  name: string;
  title: string;
  company: string;
  email: string;
  phone: string;
  avatar: string;
  role: 'decision-maker' | 'influencer' | 'champion' | 'blocker' | 'user';
  /** Whether this contact is flagged as the primary contact on the account.
   *  Derived from the backend's is_primary boolean by the adapter. */
  isPrimary?: boolean;
  /** The contact's LinkedIn profile. Settable since the account page's
   *  "Add contact" form shipped, and until 2026-11-23 editable NOWHERE —
   *  the value went in and could never be corrected. */
  linkedinUrl?: string | null;
  /** Standing context about the person — what is true until someone changes
   *  it. Not a dated timeline entry; see the model for why the two differ. */
  notes?: string | null;
  lastInteraction: string;
  opportunities: number;
  region: string;
  // Phase-1b denormalized fields for the redesigned Contacts list.
  createdAt?: string;
  ownerUserId?: string | null;
  ownerName?: string | null;
  accountId?: string | null;
  accountName?: string | null;
  lastActivityAt?: string | null;
  /** Derived from the contact's most-recent related lead.
   *  `leadStatus` here mirrors `latest_lead_status` from the API. */
  leadStatus?: string | null;
  leadStatusLabel?: string | null;
  // Migration 0026 — direct contact properties the user sets explicitly.
  lifecycleStage?: string | null;
  /** User-set status on the contact itself (HubSpot pattern), distinct
   *  from `leadStatus` above which is derived from related leads. */
  contactLeadStatus?: string | null;
  preferredChannel?: string | null;
  lastInteractionAt?: string | null;
}

export interface Activity {
  id: string;
  type: 'call' | 'email' | 'meeting' | 'note' | 'task' | 'deal-update';
  title: string;
  description: string;
  date: string;
  user: string;
  /** Human-readable label of the linked entity (e.g. "Acme — Cloud Migration"
   *  or lead subject / account name). Auto-derived in toActivity() from
   *  whichever of the four FK link names is present. */
  relatedTo: string;
  /** Same as `relatedTo` but expressed as { kind, id } so the global
   *  /activities page can render a clickable deep-link back to the linked
   *  entity. Null when the activity has no surviving FK link. */
  relatedLink: { kind: 'requirement' | 'opportunity' | 'lead' | 'account' | 'contact'; id: string; label: string } | null;
  /** Raw FK IDs — every activity must have at least one of these set per
   *  backend ActivityCreate validation. Surfaced so the timeline can do
   *  cross-references without re-fetching. */
  accountId?: string | null;
  contactId?: string | null;
  leadId?: string | null;
  opportunityId?: string | null;
  status: 'completed' | 'pending' | 'overdue';
}

export interface Account {
  id: string;
  name: string;
  industry?: string;
  region?: string;
  size?: string;
  health?: 'healthy' | 'at-risk' | 'critical';
  revenue?: number;
  opportunities?: number;
  contacts?: number;
}

export interface SalesTarget {
  region: string;
  target: number;
  achieved: number;
  pipeline: number;
  deals: number;
}

export interface TeamMember {
  id: string;
  name: string;
  role: string;
  avatar: string;
  region: string;
  deals: number;
  revenue: number;
  target: number;
  winRate: number;
}

// Re-export Currency so callers don't need to know it actually lives in lib/format.
export type { Currency };
