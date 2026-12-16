/**
 * Adapters — coerce backend response shapes into the front-end types
 * the prototype UI was built around (see src/data/demoData.ts).
 *
 * These are defensive: backend records may be missing fields the UI reads,
 * so we fill safe defaults rather than crashing.
 */
import type {
  Lead,
  Opportunity,
  Contact,
  Activity,
  Currency,
} from '../types';

type Any = Record<string, unknown>;

const str = (v: unknown, fallback = ''): string => (typeof v === 'string' ? v : fallback);
const num = (v: unknown, fallback = 0): number => {
  if (typeof v === 'number') return v;
  // Backend serializes Decimal as a string ("123.45"). Accept both.
  if (typeof v === 'string') {
    const parsed = Number(v);
    return Number.isFinite(parsed) ? parsed : fallback;
  }
  return fallback;
};

// Backend LeadStatus mirror — src/models/lead.py:LeadStatus.
const VALID_LEAD_STATUSES = [
  'new',
  'attempting_contact',
  'engaged',
  'qualified',
  'converted',
  'disqualified',
] as const;

const VALID_MQL_STATUSES = [
  'pending',
  'agent_recommended',
  'approved',
  'rejected',
  'not_applicable',
] as const;

const VALID_SQL_STATUSES = ['pending', 'approved', 'rejected'] as const;

export const toLead = (r: Any): Lead => {
  const rawStatus = str(r.status, 'new');
  const status = (VALID_LEAD_STATUSES as readonly string[]).includes(rawStatus)
    ? (rawStatus as Lead['status'])
    : 'new';
  const rawMql = str(r.mql_status, 'pending');
  const mqlStatus = (VALID_MQL_STATUSES as readonly string[]).includes(rawMql)
    ? (rawMql as Lead['mqlStatus'])
    : 'pending';
  const rawSql = str(r.sql_status, 'pending');
  const sqlStatus = (VALID_SQL_STATUSES as readonly string[]).includes(rawSql)
    ? (rawSql as Lead['sqlStatus'])
    : 'pending';
  // The backend returns `subject` as the canonical lead name; older payloads
  // may have a top-level `name` instead. Fall back through both.
  const name = str(r.subject ?? r.name ?? r.full_name ?? r.contact_name, '—');
  // `source_channel` is the backend field; demo payloads use `source`.
  const source = str(r.source_channel ?? r.source, '—');
  // Slice B.1 — preserve null on score so the UI can render "Not scored"
  // instead of a fake 50. Older payloads stored a real numeric `score`
  // we still respect; the backend's nullable `mql_score` takes priority.
  let score: number | null = null;
  if (typeof r.mql_score === 'number') score = r.mql_score;
  else if (typeof r.score === 'number') score = r.score;
  else if (typeof r.lead_score === 'number') score = r.lead_score;
  // Denormalized labels from the new backend response shape.
  const accountName = typeof r.account_name === 'string' && r.account_name.length
    ? r.account_name : null;
  const primaryContactName = typeof r.primary_contact_name === 'string' && r.primary_contact_name.length
    ? r.primary_contact_name : null;
  const ownerName = typeof r.owner_name === 'string' && r.owner_name.length
    ? r.owner_name : null;
  const regionName = typeof r.region_name === 'string' && r.region_name.length
    ? r.region_name : null;
  return {
    id: str(r.id ?? r.lead_id, 'lead'),
    name,
    // Prefer the denormalized account_name from the backend; fall back to
    // legacy `company` / `account_name` strings on older payloads. Em-dash
    // when none is available so the UI doesn't render the literal '—'
    // string but still has a non-empty value for layout.
    company: accountName ?? str(r.company ?? r.company_name, '—'),
    email: str(r.email ?? r.contact_email, ''),
    phone: str(r.phone ?? r.contact_phone, ''),
    source,
    status,
    mqlStatus,
    sqlStatus,
    score,
    mqlScoredAt: str(r.mql_scored_at, '') || null,
    mqlApprovedAt: str(r.mql_approved_at, '') || null,
    mqlApprovedBy: str(r.mql_approved_by_name, '') || null,
    sqlApprovedAt: str(r.sql_approved_at, '') || null,
    sqlApprovedBy: str(r.sql_approved_by_name, '') || null,
    assignedTo: ownerName ?? str(r.assigned_to ?? r.owner, 'Unassigned'),
    createdAt: str(r.created_at ?? r.createdAt, ''),
    lastActivity: str(r.last_activity ?? r.lastActivity, ''),
    // Lead's estimated_value is the backend column (added in migration
    // 0013). Falls back to legacy demo-data names. NULL means "no
    // estimate yet" — the UI renders "—" for unset rather than $0.
    value: num(r.estimated_value ?? r.value ?? r.amount, 0),
    currency: typeof r.currency === 'string' && r.currency.length === 3
      ? r.currency : null,
    region: regionName ?? str(r.region, 'Global'),
    regionId: str(r.region_id, ''),
    // Slice B — fields surfaced for the Edit dialog + Stale badge.
    subChannel: r.source_sub_channel === null
      ? null
      : (typeof r.source_sub_channel === 'string' ? r.source_sub_channel : null),
    accountId: r.account_id === null
      ? null
      : (typeof r.account_id === 'string' ? r.account_id : null),
    primaryContactId: r.primary_contact_id === null
      ? null
      : (typeof r.primary_contact_id === 'string' ? r.primary_contact_id : null),
    ownerUserId: str(r.owner_user_id, ''),
    firstContactAt: r.first_contact_at === null
      ? null
      : (typeof r.first_contact_at === 'string' ? r.first_contact_at : null),
    companyWebsite: typeof r.company_website === 'string' ? r.company_website : null,
    companyIndustryTypeId: typeof r.company_industry_type_id === 'string' ? r.company_industry_type_id : null,
    companyEmployeeCount: typeof r.company_employee_count === 'number' ? r.company_employee_count : null,
    companyCity: typeof r.company_city === 'string' ? r.company_city : null,
    companyCountry: typeof r.company_country === 'string' ? r.company_country : null,
    accountName,
    primaryContactName,
    ownerName,
    regionName,
    bantState: (r.bant_state && typeof r.bant_state === 'object' && !Array.isArray(r.bant_state))
      ? r.bant_state as Record<string, boolean>
      : null,
    convertedOpportunityId: typeof r.converted_opportunity_id === 'string'
      ? r.converted_opportunity_id
      : null,
    contactFirstName: typeof r.contact_first_name === 'string' ? r.contact_first_name : null,
    contactLastName: typeof r.contact_last_name === 'string' ? r.contact_last_name : null,
    contactTitle: typeof r.contact_title === 'string' ? r.contact_title : null,
    description: typeof r.description === 'string' ? r.description : null,
  };
};

// Pass-2 FIX A2: render the backend 4-stage taxonomy verbatim — the lying
// 8-column collapse was removed from Pipeline.tsx. close_outcome derives
// closed_won/closed_lost.
const validStages = [
  'qualifying',
  'developing',
  'proposing',
  'closing',
  'closed_won',
  'closed_lost',
] as const;

// The ONE open-stage order (RD §C stage machine). The server requires a
// recorded REASON for any backward move — callers use this to know when
// to ask for one before calling changeStage.
export const OPEN_STAGE_ORDER = [
  'qualifying', 'developing', 'proposing', 'closing',
] as const;

export const isStageRegression = (from: string, to: string): boolean => {
  const a = (OPEN_STAGE_ORDER as readonly string[]).indexOf(from);
  const b = (OPEN_STAGE_ORDER as readonly string[]).indexOf(to);
  return a !== -1 && b !== -1 && b < a;
};

export const toOpportunity = (r: Any): Opportunity => {
  // Resolve stage from real backend shape — close_outcome takes precedence,
  // otherwise map the 4-stage enum to the UI's 8-step view.
  const closeOutcome = str(r.close_outcome, '');
  let derivedStage: Opportunity['stage'];
  if (closeOutcome === 'won' || closeOutcome === 'won_provisional') {
    derivedStage = 'closed_won';
  } else if (closeOutcome === 'lost') {
    derivedStage = 'closed_lost';
  } else {
    const raw = str(r.stage, 'qualifying');
    derivedStage = (validStages as readonly string[]).includes(raw)
      ? (raw as Opportunity['stage'])
      : 'qualifying';
  }

  const wonProvisional = closeOutcome === 'won_provisional';
  const cur = str(r.tcv_currency ?? r.currency, 'USD') as Currency;
  const value = num(r.tcv_amount ?? r.value ?? r.amount, 0);
  // RD §H — the captured close amount. UNDEFINED, not 0, when absent: `num()`
  // would coerce a missing figure to 0 and the UI would render a real win as
  // "closed at $0". The distinction between "not captured" and "captured as
  // zero" is the entire point of the column.
  const wonAmount =
    r.won_amount === null || r.won_amount === undefined
      ? undefined
      : num(r.won_amount, 0);
  const wonCur = str(r.won_currency ?? '', '') as Currency;
  const probability = num(r.probability_pct ?? r.probability, 0);

  // Display fields denormalized by the backend (FIX-5 backend change).
  // Fall back to '—' / 'Unassigned' / 'Global' if the backend hasn't
  // populated them yet — but DO NOT pull from demoData.
  // `account_name` is the LINKED account's name. An imported deal whose
  // customer is not in the StaffMind yet has none (0076) but does carry the company
  // the file named, and showing "—" there loses the only clue about who the
  // deal is with — which is precisely what somebody needs in order to link it.
  const account = str(r.account_name, '') || str(r.source_account_name, '');
  const owner = str(r.owner_name, '');
  const region = str(r.region_name, '');

  return {
    id: str(r.id ?? r.opportunity_id, 'opp'),
    shortId: str(r.short_id, ''),
    name: str(r.name ?? r.opportunity_name, '—'),
    company: account.length > 0 ? account : '—',
    value,
    currency: ['USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'CHF', 'INR'].includes(cur)
      ? cur
      : 'USD',
    stage: derivedStage,
    wonProvisional,
    wonAmount,
    // Falls back to the deal's own currency, matching the server-side
    // resolver: the DB constraint pairs them, so a captured amount always has
    // one, and this only fills the gap for a payload that predates 0071.
    wonCurrency: wonAmount === undefined ? undefined : (wonCur || cur),
    wonAmountSource:
      typeof r.won_amount_source === 'string' ? r.won_amount_source : undefined,
    hasPromise: r.has_promise === true,
    probability,
    owner: owner.length > 0 ? owner : 'Unassigned',
    // Owner's user id — needed to filter a rep's deals (e.g. the BoB
    // leaderboard rep-detail drawer). Was previously dropped here, so any
    // `ownerUserId`-based filter silently matched nothing.
    ownerUserId: typeof r.owner_user_id === 'string' ? r.owner_user_id : undefined,
    // Backend doesn't expose a deal-team list yet — leave empty rather than fabricate.
    team: Array.isArray(r.team) ? (r.team as string[]) : [],
    serviceLine: str(r.service_offering_name ?? r.service_line ?? r.serviceLine, '—'),
    serviceOfferingId: typeof r.service_offering_id === 'string' ? r.service_offering_id : undefined,
    additionalServiceOfferings: Array.isArray(r.additional_service_offerings)
      ? (r.additional_service_offerings as Any[]).map((o) => ({ id: String(o.id), name: String(o.name ?? '—') }))
      : [],
    // expected_close_date is the backend field (ISO date string).
    expectedClose: str(r.expected_close_date ?? r.expected_close ?? r.close_date, ''),
    createdAt: str(r.created_at ?? r.createdAt, ''),
    lastActivity: str(r.last_activity ?? r.lastActivity, ''),
    region: region.length > 0 ? region : 'Global',
    regionId: typeof r.region_id === 'string' ? r.region_id : undefined,
    engagementType: typeof r.engagement_type === 'string' ? r.engagement_type : null,
    accountId: typeof r.account_id === 'string' ? r.account_id : undefined,
    contacts: Array.isArray(r.contacts) ? (r.contacts as string[]) : [],
    primaryContactId: typeof r.primary_contact_id === 'string'
      ? r.primary_contact_id
      : null,
    primaryContactName: typeof r.primary_contact_name === 'string' && r.primary_contact_name.length
      ? r.primary_contact_name
      : null,
    daysInStage: num(r.days_in_stage ?? r.daysInStage, 0),
    notes: str(r.closed_lost_notes ?? r.notes, ''),
    heat: typeof r.heat === 'string' ? (r.heat as 'hot' | 'warm' | 'cold') : undefined,
    originatingLeadId: typeof r.originating_lead_id === 'string'
      ? r.originating_lead_id
      : null,
    // Multi-valued (0058). Tolerates the legacy scalar so a cached response or
    // an older API still renders instead of showing nothing.
    closedWonReasons: Array.isArray(r.closed_won_reasons)
      ? (r.closed_won_reasons as unknown[]).filter(
          (x): x is string => typeof x === 'string' && x.length > 0)
      : typeof r.closed_won_reason === 'string' && r.closed_won_reason.length
        ? [r.closed_won_reason]
        : [],
    closedWonNotes: typeof r.closed_won_notes === 'string' && r.closed_won_notes.length
      ? r.closed_won_notes : null,
    closedLostReason: typeof r.closed_lost_reason === 'string' && r.closed_lost_reason.length
      ? r.closed_lost_reason : null,
    closedLostCompetitor: typeof r.closed_lost_competitor === 'string' && r.closed_lost_competitor.length
      ? r.closed_lost_competitor : null,
    closedLostNotes: typeof r.closed_lost_notes === 'string' && r.closed_lost_notes.length
      ? r.closed_lost_notes : null,
    competitorIntel: typeof r.competitor_intel === 'string' && r.competitor_intel.length
      ? r.competitor_intel : null,
    clmStatus: (r.clm_status && typeof r.clm_status === 'object' && !Array.isArray(r.clm_status))
      ? {
          ndaStatus: typeof (r.clm_status as Any).nda_status === 'string' ? (r.clm_status as Any).nda_status : null,
          msaStatus: typeof (r.clm_status as Any).msa_status === 'string' ? (r.clm_status as Any).msa_status : null,
          sowStatus: typeof (r.clm_status as Any).sow_status === 'string' ? (r.clm_status as Any).sow_status : null,
          redlineState: typeof (r.clm_status as Any).redline_state === 'string' ? (r.clm_status as Any).redline_state : null,
          lastSyncedAt: typeof (r.clm_status as Any).last_synced_at === 'string' ? (r.clm_status as Any).last_synced_at : null,
        }
      : null,
  };
};

export const toContact = (r: Any): Contact => {
  // Real backend ContactResponse exposes first_name/last_name + the three
  // role flags (is_primary, is_decision_maker, is_influencer). Older /
  // demo payloads might use `name` / `full_name` / `role` — keep those
  // fallbacks so the adapter is resilient. Without these mappings the
  // panel rendered every contact as "—" with role "user".
  const fullName = str(r.full_name, '') || str(r.name, '');
  const first = str(r.first_name, '');
  const last = str(r.last_name, '');
  const composed = `${first} ${last}`.trim();
  const name = composed || fullName || '—';

  const isPrimary = r.is_primary === true;
  const isDecisionMaker = r.is_decision_maker === true;
  const isInfluencer = r.is_influencer === true;
  let role: Contact['role'];
  if (typeof r.role === 'string' && ['decision-maker', 'influencer', 'champion', 'blocker', 'user'].includes(r.role)) {
    role = r.role as Contact['role'];
  } else if (isDecisionMaker) {
    role = 'decision-maker';
  } else if (isInfluencer) {
    role = 'influencer';
  } else {
    role = 'user';
  }

  const avatarFromName = name === '—' ? '??' :
    name.split(/\s+/).map((s) => s[0] ?? '').join('').slice(0, 2).toUpperCase() || '??';

  // Phase-1b denormalized fields. Backend exposes these on /contacts list
  // rows; /contacts/{id} and POST /contacts may still omit them, so each
  // falls back to null/undefined.
  const accountName: string | null = typeof r.account_name === 'string' && r.account_name.length > 0
    ? r.account_name : null;
  const ownerName: string | null = typeof r.owner_name === 'string' && r.owner_name.length > 0
    ? r.owner_name : null;
  const lastActivityAt: string | null = typeof r.last_activity_at === 'string' && r.last_activity_at.length > 0
    ? r.last_activity_at : null;

  return {
    id: str(r.id ?? r.contact_id, 'c'),
    name,
    title: str(r.title ?? r.job_title, ''),
    // Display name: prefer the denormalized account_name when present.
    company: accountName ?? str(r.company, '—'),
    email: str(r.email, ''),
    phone: str(r.phone, ''),
    avatar: typeof r.avatar === 'string' && r.avatar.length > 0 ? r.avatar : avatarFromName,
    role,
    isPrimary,
    linkedinUrl: typeof r.linkedin_url === 'string' ? r.linkedin_url : null,
    notes: typeof r.notes === 'string' ? r.notes : null,
    // `last_interaction` is the legacy demo-payload key; the real backend
    // field is `last_activity_at`. Mirror it into lastInteraction so card
    // view (which renders this) keeps working without extra changes.
    lastInteraction: str(r.last_interaction ?? r.lastInteraction ?? r.last_activity_at, ''),
    opportunities: num(r.opportunities_count ?? r.opportunities, 0),
    // `region_name` is the real value, resolved server-side through the
    // account (2026-11-23). It used to default to the literal 'Global', so
    // every contact in the product reported itself as global — a hardcoded
    // word standing in for data the API never sent. An unparented contact,
    // or one whose account has no region, genuinely has none: that reads as
    // empty and the detail card omits the row, rather than asserting a region
    // nobody chose. `r.region` stays as a fallback for legacy payloads.
    region: str(r.region_name ?? r.region, ''),
    createdAt: typeof r.created_at === 'string' ? r.created_at : undefined,
    ownerUserId: typeof r.owner_user_id === 'string' ? r.owner_user_id : null,
    ownerName,
    accountId: typeof r.account_id === 'string' ? r.account_id : null,
    accountName,
    lastActivityAt,
    leadStatus: typeof r.latest_lead_status === 'string' ? r.latest_lead_status : null,
    leadStatusLabel: typeof r.latest_lead_status_label === 'string' ? r.latest_lead_status_label : null,
    // Migration 0026 — direct contact properties.
    lifecycleStage: typeof r.lifecycle_stage === 'string' ? r.lifecycle_stage : null,
    contactLeadStatus: typeof r.lead_status === 'string' ? r.lead_status : null,
    preferredChannel: typeof r.preferred_channel === 'string' ? r.preferred_channel : null,
    lastInteractionAt: typeof r.last_interaction_at === 'string' ? r.last_interaction_at : null,
  };
};

export const toActivity = (r: Any): Activity => {
  // Backend ActivityRead returns `activity_type` (real field), but legacy
  // demoData payloads used `type` / `kind` — keep all three fallbacks so
  // either source works.
  const type = str(r.activity_type ?? r.type ?? r.kind, 'note');
  const validType = ['call', 'email', 'meeting', 'note', 'task', 'deal-update'].includes(type)
    ? (type as Activity['type'])
    : 'note';
  const status = str(r.status, 'completed');
  const validStatus = ['completed', 'pending', 'overdue'].includes(status)
    ? (status as Activity['status'])
    : 'completed';

  // Raw FK IDs from the backend response.
  const accountId = typeof r.account_id === 'string' ? r.account_id : null;
  const contactId = typeof r.contact_id === 'string' ? r.contact_id : null;
  const leadId = typeof r.lead_id === 'string' ? r.lead_id : null;
  const opportunityId = typeof r.opportunity_id === 'string' ? r.opportunity_id : null;

  // Derive a single human-readable "related to" + a clickable link object
  // from whichever FK is set. Priority: opportunity > lead > account >
  // contact — opp is the most-specific surface a rep cares about, lead
  // is next, account is the umbrella.
  const oppName = typeof r.opportunity_name === 'string' ? r.opportunity_name : null;
  const leadSubject = typeof r.lead_subject === 'string' ? r.lead_subject : null;
  const accountName = typeof r.account_name === 'string' ? r.account_name : null;
  const contactName = typeof r.contact_name === 'string' ? r.contact_name : null;

  // Talent Solutions (2026-12-11): an activity on a Staffing opportunity
  // (a requirement) links there first - it is the most specific record.
  const requirementId = typeof r.requirement_id === 'string' ? r.requirement_id : null;
  const reqTitle = typeof r.requirement_title === 'string' ? r.requirement_title : null;

  let relatedTo = str(r.related_to ?? r.relatedTo, '');
  let relatedLink: Activity['relatedLink'] = null;
  if (requirementId && reqTitle) {
    relatedTo = reqTitle;
    relatedLink = { kind: 'requirement', id: requirementId, label: reqTitle };
  } else if (opportunityId && oppName) {
    relatedTo = oppName;
    relatedLink = { kind: 'opportunity', id: opportunityId, label: oppName };
  } else if (leadId && leadSubject) {
    relatedTo = leadSubject;
    relatedLink = { kind: 'lead', id: leadId, label: leadSubject };
  } else if (accountId && accountName) {
    relatedTo = accountName;
    relatedLink = { kind: 'account', id: accountId, label: accountName };
  } else if (contactId && contactName) {
    relatedTo = contactName;
    relatedLink = { kind: 'contact', id: contactId, label: contactName };
  }

  return {
    id: str(r.id ?? r.activity_id, 'a'),
    type: validType,
    title: str(r.title ?? r.subject ?? r.summary, '—'),
    description: str(r.description ?? r.body, ''),
    date: str(r.date ?? r.occurred_at ?? r.created_at, ''),
    user: str(r.user ?? r.actor ?? r.owner, ''),
    relatedTo,
    relatedLink,
    accountId,
    contactId,
    leadId,
    opportunityId,
    status: validStatus,
  };
};

/** Unwrap a paginated response if present, else assume already a list. */
export const unwrapList = <T>(d: unknown, map: (x: Any) => T): T[] => {
  if (!d) return [];
  if (Array.isArray(d)) return d.map((x) => map(x as Any));
  const o = d as Any;
  if (Array.isArray(o.items)) return (o.items as Any[]).map(map);
  if (Array.isArray(o.results)) return (o.results as Any[]).map(map);
  if (Array.isArray(o.data)) return (o.data as Any[]).map(map);
  return [];
};

/** Generic account shape — the prototype's Account view uses loose fields.
 *
 * Pass-2 FIX (FM-026 / FM-027): the backend now returns aggregations
 * directly (`contacts_count`, `open_opportunities`, `total_open_tcv`,
 * `last_activity_at`, `revenue_band`, `region_name`). The adapter reads
 * them as-is — no demo-name enrichment.
 */
export interface AccountLike {
  id: string;
  name: string;
  // Raw fields from the backend AccountResponse — exposed so the
  // Edit-account modal can pre-fill them. industry/country/domain are
  // genuinely nullable on the model; AccountLike preserves that
  // distinction (vs collapsing null → '—' for display only).
  industry: string;
  industryRaw: string | null;
  // UAT fix 2026-08-25: industry is now a catalog FK. `industry`/`industryRaw`
  // above stay the resolved NAME (for display); this is the id the edit forms
  // and pickers bind to.
  industryTypeId: string | null;
  domain: string | null;
  country: string | null;
  regionId: string;
  revenueBand: string;
  totalOpenTcv: number;
  region: string;
  contacts: number;
  openOpps: number;
  // Closed history (2026-08-04) — won/lost counts from the server aggregate.
  wonOpps: number;
  lostOpps: number;
  status: string;
  lastActivity: string;
  // Account fundamentals (migration 0044) — all nullable; edit forms + the
  // grand detail read these. Names are pre-resolved by the backend.
  website: string | null;
  phone: string | null;
  ownership: string | null;
  employeeCount: number | null;
  annualRevenue: number | null;
  addressStreet1: string | null;
  addressStreet2: string | null;
  addressCity: string | null;
  addressState: string | null;
  addressPostalCode: string | null;
  description: string | null;
  parentAccountId: string | null;
  parentAccountName: string | null;
  primaryContactId: string | null;
  primaryContactName: string | null;
}

export const toAccount = (r: Any): AccountLike => ({
  id: str(r.id ?? r.account_id, 'a'),
  name: str(r.name ?? r.account_name, '—'),
  // Display industry collapses null → "—" for the cards;
  // industryRaw preserves the real null so edit forms don't pre-fill
  // the literal em-dash as if it were the saved value.
  industry: str(r.industry, '—'),
  industryRaw: typeof r.industry === 'string' && r.industry.length > 0 ? r.industry : null,
  industryTypeId: typeof r.industry_type_id === 'string' && r.industry_type_id.length > 0
    ? r.industry_type_id : null,
  domain: typeof r.domain === 'string' && r.domain.length > 0 ? r.domain : null,
  country: typeof r.country === 'string' && r.country.length > 0 ? r.country : null,
  regionId: str(r.region_id, ''),
  revenueBand: str(r.revenue_band, ''),
  totalOpenTcv: num(r.total_open_tcv ?? r.open_tcv, 0),
  region: str(r.region_name ?? r.region, 'Global'),
  contacts: num(r.contacts_count, 0),
  openOpps: num(r.open_opportunities, 0),
  wonOpps: num(r.won_opportunities, 0),
  lostOpps: num(r.lost_opportunities, 0),
  status: str(r.account_status ?? r.status, 'active'),
  lastActivity: str(r.last_activity_at ?? r.last_activity, ''),
  // Account fundamentals (0044).
  website: typeof r.website === 'string' && r.website.length ? r.website : null,
  phone: typeof r.phone === 'string' && r.phone.length ? r.phone : null,
  ownership: typeof r.ownership === 'string' && r.ownership.length ? r.ownership : null,
  employeeCount: typeof r.employee_count === 'number' ? r.employee_count : null,
  annualRevenue: r.public_revenue_usd != null && r.public_revenue_usd !== '' ? Number(r.public_revenue_usd) : null,
  addressStreet1: typeof r.address_street1 === 'string' && r.address_street1.length ? r.address_street1 : null,
  addressStreet2: typeof r.address_street2 === 'string' && r.address_street2.length ? r.address_street2 : null,
  addressCity: typeof r.address_city === 'string' && r.address_city.length ? r.address_city : null,
  addressState: typeof r.address_state === 'string' && r.address_state.length ? r.address_state : null,
  addressPostalCode: typeof r.address_postal_code === 'string' && r.address_postal_code.length ? r.address_postal_code : null,
  description: typeof r.description === 'string' && r.description.length ? r.description : null,
  parentAccountId: typeof r.parent_account_id === 'string' ? r.parent_account_id : null,
  parentAccountName: typeof r.parent_account_name === 'string' && r.parent_account_name.length ? r.parent_account_name : null,
  primaryContactId: typeof r.primary_contact_id === 'string' ? r.primary_contact_id : null,
  primaryContactName: typeof r.primary_contact_name === 'string' && r.primary_contact_name.length ? r.primary_contact_name : null,
});
