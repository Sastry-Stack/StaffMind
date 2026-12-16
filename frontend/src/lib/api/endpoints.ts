/**
 * Central registry of every backend endpoint as typed wrappers.
 *
 * Verified against /src/main.py and /src/routers/*.py.
 * If an endpoint isn't here, the call site isn't allowed.
 */
import { api, IMPORT_TIMEOUT_MS, unwrap, Paginated, type RequestOptions } from './client';

// ─── Shared shapes ───────────────────────────────────────────────────────────

// Mirror src/schemas/auth.py — TokenResponse uses `expires_in_seconds`,
// NOT `expires_in`. UserMe is flat first/last name + role (singular) per backend.
export type TokenResponse = {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
};

export type UserMe = {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  role: string;            // matches backend UserRole enum (src/models/user.py): 'sales_rep' | 'pre_sales' | 'marketing_lead' | 'sales_ops' | 'sales_manager' | 'exec' | 'restricted_partner' | 'org_admin' | 'super_admin' | 'delivery_pmo_user' | 'delivery_pmo_system'
  org_id: string;
  region_id: string | null;
  is_restricted_partner: boolean;
  is_active: boolean;
  timezone?: string | null;   // IANA preference; null = auto-detect device zone
  // Whether this principal may reach the platform control plane. Computed
  // SERVER-side from role AND the org's is_platform flag — never derived here
  // from `role === 'super_admin'`, which would render a Platform section for a
  // customer's own super_admin whose every control then 403s.
  is_platform_admin?: boolean;
  // What this person ASKED to be, or undefined if they never did. Never an
  // authority — `role` is that. Shown back on the wall so somebody can see
  // and change what they already requested.
  requested_role?: string | null;
  // 'approved' | 'pending' | 'rejected'. Anything other than 'approved' means
  // no administrator has assigned this person a role yet, and every business
  // route refuses them (403 ACCOUNT_PENDING_APPROVAL). The app renders the
  // RolePendingWall instead of the normal shell.
  //
  // Optional + defaulted to 'approved' when reading, so an older backend that
  // does not send the field cannot lock a legitimate user out of the product.
  approval_status?: string;
  // Business division — 'services' (default) | 'staffing'. The app renders the
  // Staffing StaffMind for 'staffing'. See lib/division.ts.
  division?: string;
  // The divisions the person's ORGANISATION has: 'services', 'staffing', or both
  // (Platform Admin, migration 0112). Absent from an older backend = both.
  enabled_divisions?: string[];
};

// Convenience derived display fields — populated by AuthContext when storing the
// user object, so pages can read `user.name` / `user.roles` without each site
// having to recompute.
export type AppUser = UserMe & {
  name: string;            // `${first_name} ${last_name}`
  roles: string[];         // [role] — array form for legacy prototype reads
};

// Generic record shape — backend returns rich domain objects.
// We type as `Record<string, unknown>` because the prototype's existing UI
// reads loosely; pages cast to the demoData interfaces where needed.
export type RemoteRecord = Record<string, unknown>;

// ─── Auth ────────────────────────────────────────────────────────────────────

// Body shape for POST /auth/register. Mirrors src/schemas/users.py::UserRegister.
export type RegisterBody = {
  full_name: string;
  email: string;
  username: string;
  password: string;
  confirm_password: string;
  mobile_number?: string;
  department?: string;
  job_title?: string;
  requested_role?: string;
  work_location?: string;
};

export type RegisterResponse = {
  id: string;
  email: string;
  approval_status: string;
  message: string;
};

// Forgot-password response. In dev (SMTP_DEV_MOCK=true) the API includes
// dev_token so the flow is testable without an SMTP server.
export type ForgotPasswordResponse = {
  message: string;
  dev_token?: string;
};

export type SsoStartResponse = {
  authorize_url: string;
  state: string;
};

export const Auth = {
  localLogin: (body: { email: string; password: string }) =>
    unwrap(api.post<TokenResponse>('/auth/local-login', body)),
  // Organization SSO (Microsoft Entra ID). Returns the Microsoft authorize
  // URL to navigate the full page to; the callback lands on /sso/complete.
  //: The email's DOMAIN selects which organization — and therefore which
  //: Entra app registration — to redirect to. Required since per-org
  //: registrations (Phase 8): there is no single directory to send people to
  //: any more, so the authorize URL cannot be built without it.
  ssoStart: (email: string) =>
    unwrap(api.post<SsoStartResponse>('/auth/sso/start', { email })),
  me: () => unwrap(api.get<UserMe>('/auth/me')),
  // What role a person waiting for access says they need. Grants nothing —
  // the server records it for the administrator, who still decides. One of
  // only three routes an unapproved session may call.
  requestRole: (body: { requested_role: string | null; note: string | null }) =>
    unwrap(api.post<UserMe>('/auth/me/role-request', body)),
  // Self-service preference update (User Timezone Capability). timezone=null
  // clears the preference (revert to device auto-detect).
  updateMe: (body: { timezone: string | null }) =>
    unwrap(api.patch<UserMe>('/auth/me', body)),
  logout: () => api.post('/auth/logout'),
  refresh: () => unwrap(api.post<TokenResponse>('/auth/refresh')),
  // Self-serve auth. All three endpoints enforce the @pinacca.com email
  // domain server-side (see src/schemas/users.py).
  register: (body: RegisterBody) =>
    unwrap(api.post<RegisterResponse>('/auth/register', body)),
  forgotPassword: (email: string) =>
    unwrap(api.post<ForgotPasswordResponse>('/auth/forgot-password', { email })),
  resetPassword: (body: { token: string; new_password: string; confirm_password: string }) =>
    unwrap(api.post<{ message: string }>('/auth/reset-password', body)),
};

// ─── Accounts ────────────────────────────────────────────────────────────────

/** Persisted market intelligence for one account (account_intelligence). */
export type AccountIntelligenceRow = {
  account_id: string;
  /** null = nobody has run enrichment, or the run found nothing. */
  captured_at: string | null;
  decision_makers: Array<{ name?: string; title?: string; source_url?: string }>;
  recent_news: Array<{ headline?: string; title?: string; source?: string; date?: string; url?: string }>;
  sources: string[];
  /** false = the run fell back to training data. Shown, never hidden. */
  web_search_used: boolean;
  source_agent: string | null;
};

export const Accounts = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/accounts', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/accounts/${id}`)),
  /** Market intelligence a previous APPROVED enrichment run left behind.
   *  Distinct from POST /agents/enrich, which RUNS the agent and returns a
   *  transient result: this is what survived approval and is stored. Never
   *  404s for an un-researched account — it returns empty lists with
   *  `captured_at: null`, so the caller can say "not researched yet" rather
   *  than render an empty panel that looks like a failure. */
  intelligence: (id: string) =>
    unwrap(api.get<AccountIntelligenceRow>(`/accounts/${id}/intelligence`)),
  create: (body: RemoteRecord) => unwrap(api.post<RemoteRecord>('/accounts', body)),
  // Partial update — every field optional. Only sent keys are written
  // server-side. Renames trigger dedup; collisions return 409.
  update: (id: string, body: Record<string, unknown>) =>
    unwrap(api.patch<RemoteRecord>(`/accounts/${id}`, body)),
  // CRUD lifecycle (soft-delete-only, CLAUDE.md standard). Deactivate/reactivate
  // flip status (reversible); remove soft-deletes (recoverable). Governed server-side.
  deactivate: (id: string) => unwrap(api.post<RemoteRecord>(`/accounts/${id}/deactivate`, {})),
  reactivate: (id: string) => unwrap(api.post<RemoteRecord>(`/accounts/${id}/reactivate`, {})),
  remove: (id: string) => unwrap(api.delete(`/accounts/${id}`)),
  bulkDelete: (ids: string[]) => unwrap(api.post<{ affected: number }>('/accounts/bulk-delete', { ids })),
  bulkRestore: (ids: string[]) => unwrap(api.post<{ affected: number }>('/accounts/bulk-restore', { ids })),
  // `name` is a QUERY param on this POST (router: Query(min_length=1)) — the
  // old body-shaped call 422'd silently for as long as it existed.
  dedupCheck: (name: string) =>
    unwrap(api.post<RemoteRecord>('/accounts/dedup-check', null, { params: { name } })),
};

// ─── Scheduled Email Digests (FR-R-17) ───────────────────────────────────────

export type DigestSubscription = {
  id: string;
  user_id: string;
  digest_type: string;
  day_of_week: number | null;  // 0=Mon..6=Sun, null=daily
  local_hour: number;          // 0..23
  user_timezone: string;       // IANA
  is_active: boolean;
  last_sent_at: string | null;
};

export type BulkSubscribeRequest = {
  target_user_ids: string[];
  digest_type?: string;
  day_of_week: number | null;
  local_hour: number;
  user_timezone: string;
};

export const Digests = {
  listMine: () => unwrap(api.get<DigestSubscription[]>('/digests/subscriptions')),
  upsert: (body: {
    digest_type?: string;
    day_of_week: number | null;
    local_hour: number;
    user_timezone: string;
    is_active: boolean;
  }) => unwrap(api.post<DigestSubscription>('/digests/subscriptions', body)),
  unsubscribe: (id: string) =>
    unwrap(api.delete<void>(`/digests/subscriptions/${id}`)),
  // `to_email` overrides the recipient — admin-only verification path so
  // an org_admin can preview what a given user will receive without
  // needing that user's credentials.
  sendNow: (digest_type = 'sales_leader_weekly', to_email?: string) =>
    unwrap(api.post<{
      subject: string; html_preview: string; smtp_status: string; to: string;
    }>('/digests/send-now', { digest_type, to_email: to_email ?? null })),
  // Force-fire the beat dispatch immediately for this org — useful in dev
  // to verify the scheduler picks up subscriptions without waiting for :42.
  // Respects each subscription's day/hour window, so it only sends to subs
  // whose local-time slot matches "now". Returns the same counts dict.
  dispatchNow: () =>
    unwrap(api.post<{ considered: number; sent: number; skipped: number; errors: number }>(
      '/digests/dispatch-now',
    )),
  // Admin (sales_manager+) — subscribe many users in one shot.
  bulkSubscribe: (body: BulkSubscribeRequest) =>
    unwrap(api.post<{ created: number; updated: number; skipped: number }>('/digests/subscriptions/bulk', body)),
  // Admin (sales_manager+) — list every subscription in the org.
  listOrg: (digest_type?: string) =>
    unwrap(api.get<DigestSubscription[]>('/digests/subscriptions/org', {
      params: digest_type ? { digest_type } : undefined,
    })),
};

// ─── Notifications (MISSION-001 / F-04) ──────────────────────────────────────

// Mirrors src/routers/notifications.py::_serialize. `status` values come from
// NotificationStatus (pending/sent/failed/read); `channel` from
// NotificationChannel (teams/email/in_app).
export type NotificationRecord = {
  id: string;
  title: string;
  body: string;
  channel: string;
  status: string;
  linked_entity_type: string | null;
  linked_entity_id: string | null;
  created_at: string | null;
  read_at: string | null;
};

export type NotificationFeed = {
  items: NotificationRecord[];
  unread_count: number;
};

export const Notifications = {
  list: (params?: { limit?: number; unread_only?: boolean }) =>
    unwrap(api.get<NotificationFeed>('/notifications', { params })),
  markRead: (id: string) =>
    unwrap(api.post<NotificationRecord>(`/notifications/${id}/read`)),
  markAllRead: () =>
    unwrap(api.post<{ marked_read: number }>('/notifications/read-all')),
  // Clear one from your own feed. Self-scoped server-side by org AND
  // recipient — there is no id that reaches somebody else's bell.
  dismiss: (id: string) =>
    unwrap(api.delete<void>(`/notifications/${id}`)),
};

// ─── Bookmarks — personal top-nav pins (self-scoped) ─────────────────────────
export type BookmarkRecord = {
  id: string;
  entity_type: 'account' | 'contact' | 'lead' | 'opportunity';
  entity_id: string;
  label: string;
  created_at: string | null;
};
export const Bookmarks = {
  list: () => unwrap(api.get<{ items: BookmarkRecord[] }>('/bookmarks')),
  add: (body: { entity_type: string; entity_id: string; label: string }) =>
    unwrap(api.post<BookmarkRecord>('/bookmarks', body)),
  remove: (entity_type: string, entity_id: string) =>
    unwrap(api.delete<{ removed: number }>('/bookmarks', { params: { entity_type, entity_id } })),
};

// ─── Saved list views — personal, per-grid filters + column layout ───────────
// Self-scoped: the API only ever returns, changes or deletes the caller's own
// views, so there is no owner field to check here. Backed by `saved_views`
// (migration 0068); see src/models/saved_view.py for why it is a table rather
// than localStorage, where the grid's sticky column prefs live.

/** What a view restores. Mirrors the server's closed `SavedViewPayload` — an
 *  unknown key is a 422, so this type is the contract, not a suggestion. */
export type SavedViewPayload = {
  q: string;
  sort: string;
  order: 'asc' | 'desc';
  /** The date filter's PRESET, re-resolved on apply so a rolling window stays
   *  rolling. `date_from`/`date_to` only carry meaning when this is 'custom'. */
  date_preset: string;
  date_from: string | null;
  date_to: string | null;
  facets: Record<string, string>;
  attention_active: boolean;
  hidden_columns: string[];
  column_order: string[];
};

export type SavedViewRecord = {
  id: string;
  entity: string;
  name: string;
  payload: SavedViewPayload;
  /** MY effective default. For a view I own this is the row's own flag; for a
   *  shared one it comes from my recipient-preference row, because the owner's
   *  default is the owner's opinion. The server resolves which, so the picker
   *  never has to know there are two places. */
  is_default: boolean;
  /** Only meaningful on a view I own — `private` | `org` | `users`. */
  visibility?: 'private' | 'org' | 'users';
  is_mine?: boolean;
  /** Who shared it with me. Null on my own views. */
  owner_name?: string | null;
  created_at: string | null;
  updated_at: string | null;
};

export type ShareTarget = { id: string; name: string };

export const SavedViews = {
  list: (entity: string) =>
    unwrap(api.get<{ items: SavedViewRecord[] }>('/saved-views', { params: { entity } })),
  /** Create, or overwrite the view of the same name — one call for both, which
   *  is why "Save" and "Save as" hit the same endpoint. */
  save: (body: {
    entity: string; name: string; payload: SavedViewPayload; is_default?: boolean;
  }) => unwrap(api.post<SavedViewRecord>('/saved-views', body)),
  /** Partial: rename, re-save the payload, or set/clear default. */
  update: (
    id: string,
    body: { name?: string; payload?: SavedViewPayload; is_default?: boolean },
  ) => unwrap(api.patch<SavedViewRecord>(`/saved-views/${id}`, body)),
  remove: (id: string) =>
    unwrap(api.delete<{ removed: number }>(`/saved-views/${id}`)),

  // ── Sharing ───────────────────────────────────────────────────────────────
  /** Who this view is shared with. OWNER ONLY — a recipient gets a 404. */
  shares: (id: string) =>
    unwrap(api.get<{ items: Array<{ user_id: string; name: string }> }>(
      `/saved-views/${id}/shares`)),
  /** The WHOLE sharing state, not a diff — so pressing Share twice is a no-op
   *  rather than a second set of rows. */
  setShares: (id: string, visibility: 'private' | 'org' | 'users', userIds: string[]) =>
    unwrap(api.put<SavedViewRecord>(`/saved-views/${id}/shares`, {
      visibility, user_ids: userIds,
    })),
  /** How many hold it, so a delete confirmation can say so. -1 = the whole org. */
  shareCount: (id: string) =>
    unwrap(api.get<{ count: number }>(`/saved-views/${id}/share-count`)),
  /** Make it MY default, including one somebody else owns. */
  setMyDefault: (id: string, on: boolean) =>
    unwrap(api.post<{ ok: boolean }>(`/saved-views/${id}/my-default`, { on })),
  /** Drop a shared view from my list without asking the owner to revoke it. */
  hide: (id: string, on = true) =>
    unwrap(api.post<{ ok: boolean }>(`/saved-views/${id}/hide`, { on })),
  /** Copy a view I can see into one I own — what a recipient does instead of
   *  editing somebody else's filters. */
  duplicate: (id: string) =>
    unwrap(api.post<SavedViewRecord>(`/saved-views/${id}/duplicate`)),
};

/** People a saved view may be shared with. Deliberately NOT the user
 *  directory: that is manager-gated and carries email and role, where this is
 *  search-only and returns a name. */
export const ShareTargets = {
  search: (q: string) =>
    unwrap(api.get<ShareTarget[]>('/users/share-targets', { params: { q } })),
};

// ─── Onboarding — Day-0 setup checklist (org_admin only) ─────────────────────
export type OnboardingChecklistItem = {
  key: string;
  label: string;
  done: boolean;
  detail: string;
  href: string;
  action: string;
  auto: boolean; // true = auto-seeded (review); false = needs a human decision
};
export type OnboardingChecklist = {
  complete: boolean;
  done_count: number;
  total: number;
  items: OnboardingChecklistItem[];
};
export const Onboarding = {
  checklist: () => unwrap(api.get<OnboardingChecklist>('/onboarding/checklist')),
};

// ─── Today — the seller's front door (MISSION-005) ───────────────────────────
// Mirrors src/routers/today.py. The backend is a COMPOSER: every item is the
// real work product of another surface (engine approvals, Deal Coach worries,
// Scribe commitments, executed intents, the notification stream), ranked by
// the deterministic today_rules priority engine. No LLM work on this path —
// the normal client timeout applies.

export type TodayItemType =
  | 'approval' | 'coach_risk' | 'commitment' | 'ai_completed' | 'what_changed'
  | 'revenue_insight' | 'lead_conversion'
  // MVP-4 — self-scoped customer attention (CustomerWorkspace.owner_attention).
  | 'customer_renewal' | 'customer_health'
  // Leads awaiting an MQL decision (marketing_lead + managers+).
  | 'mql_review'
  // Leads awaiting an SQL decision (the lead's owner, or managers+).
  | 'sql_review'
  // Material news on the company of the viewer's own open lead or deal,
  // found by the Researcher and not yet seen (opens the brief).
  | 'research_news';

export type TodayActionKind =
  | 'open_approval' | 'open_deal' | 'open_task' | 'review_audit' | 'open_notifications'
  | 'open_revenue' | 'open_lead' | 'open_customer' | 'open_brief';

export type TodayItem = {
  fingerprint: string;
  type: TodayItemType;
  title: string;
  why_now: string;
  detail: string;
  evidence_refs: string[];
  // Which employee produced the item: 'action_engine' | 'deal_coach' |
  // 'scribe' | 'platform' | an agent id from the registry.
  source_employee: string;
  action: {
    kind: TodayActionKind;
    approval_id?: string;
    opportunity_id?: string;
    task_id?: string;
    intent_id?: string;
    lead_id?: string;
    account_id?: string;
    // open_brief: the brief to open, /brief/{brief_kind}/{record_id}.
    brief_kind?: BriefKind;
    record_id?: string;
  };
  subject: { type: string; id: string | null };
  revenue_impact: number;
  urgency: number;
  evidence_strength: number;
  pinned: boolean;
  // From today_rules.rank_today — every item ships its explanation.
  priority: {
    score: number;
    components: { urgency: number; revenue: number; evidence: number };
    why: string;
  };
};

export type TodayQueueResponse = {
  as_of: string;
  primary: TodayItem[];
  more: TodayItem[];
  dismissed_count: number;
};

export type TodayDismissReason = 'done_elsewhere' | 'not_relevant' | 'wrong' | 'snooze';

export type TodayKpiPeriod = 'week' | 'month' | 'quarter' | 'year';

/** A KPI timeline selection — a named period or a custom [start, end) date
 *  range (ISO dates). Custom shows booked FLOW, never a fabricated %. */
export type KpiRange =
  | { period: TodayKpiPeriod; start?: undefined; end?: undefined }
  | { period: 'custom'; start: string; end: string };

/** Stable react-query key fragment for a range (custom ranges refetch on
 *  date change). ONE definition, shared by every KPI strip (rule 12). */
export const kpiRangeKey = (r: KpiRange) => `${r.period}:${r.start ?? ''}:${r.end ?? ''}`;

export type TodayKpiTile = {
  key: string;
  label: string;
  unit: 'currency' | 'percent' | 'ratio' | 'count';
  value: number;
  currency: string | null;
  so_what: string;
  drill_to: string | null;
  delta?: { value: string; direction: 'up' | 'down' | 'flat'; positive?: boolean } | null;
};

export type TodayKpisResponse = {
  period: TodayKpiPeriod | 'custom';
  scope: 'org' | 'self' | 'marketing' | 'delivery' | 'none';
  tiles: TodayKpiTile[];
  /** Leadership only — drill-through to the deeper analysis (Mission Control). */
  drill_to?: string | null;
};

/** The canonical KPI tile shape — shared by Today's strip and KpiTileGrid. */
export type KpiTile = TodayKpiTile;

/** Full-population pipeline counts, keyed by funnel chip. Present on the leads
 *  payload; the chips used to count the fetched page, which is capped at 200. */
export type LeadPipelineCountsResponse = Record<string, number>;

/** Full-population deal counts for the Opportunities header + board columns.
 *  `total_tcv` is a SUM over the same population; `currencies` exposes the
 *  spread so a mixed-currency book is visible rather than silently added up. */
export type OppBoardCounts = {
  all: number;
  open: number;
  /** Every deal by stage column — what the BOARD splits. */
  stages: Record<string, number>;
  /** OPEN deals by stage — what the PIPELINE STRIP shows (Won/Lost are separate
   *  chips there, so this lens avoids double-counting closed deals). */
  open_stages: Record<string, number>;
  won: number;
  lost: number;
  hot: number;
  high_prob: number;
  total_tcv: number;
  currencies: Record<string, number>;
};

export type EntityKpisResponse = {
  entity: string;
  period: TodayKpiPeriod | 'custom';
  tiles: KpiTile[];
  pipeline?: LeadPipelineCountsResponse;
  board?: OppBoardCounts;
};

/** Slim funnel-complement insights (rates/flow) for Opportunities & Leads —
 *  shown on Today (full) and above each grid (rates variant). */
/** Account summary deck — stock counts over the whole book (no period: these
 *  are "how many are there", not "how many this quarter"). */
export type AccountKpisResponse = {
  entity: 'accounts';
  total: number;
  /** Raw revenue-band counts. The band -> tier label mapping stays in the UI
   *  (`tierLabel`) so it has exactly one home. */
  bands: Record<string, number>;
  contacts: number;
  open_opportunities: number;
  open_tcv: number;
  active_last_30d: number;
};

export const EntityKpis = {
  accounts: () => unwrap(api.get<AccountKpisResponse>('/kpis/accounts')),
  opportunities: (range: KpiRange = { period: 'quarter' }) =>
    unwrap(api.get<EntityKpisResponse>('/kpis/opportunities', {
      params: { period: range.period, start: range.start, end: range.end },
    })),
  leads: (range: KpiRange = { period: 'quarter' }) =>
    unwrap(api.get<EntityKpisResponse>('/kpis/leads', {
      params: { period: range.period, start: range.start, end: range.end },
    })),
};

/** The widths a board block may occupy, narrow to wide. Server vocabulary. */
export type TodaySpan = 'third' | 'two_thirds' | 'full';
export type TodayWidget = {
  key: string; title: string; description: string; visible: boolean;
  /** The width this block is currently at. */
  span: TodaySpan;
  /** The widths it READS well at — the only ones Customize may offer. A
   *  single entry means the block is not resizable. */
  spans: TodaySpan[];
};
export type TodayCatalogItem = { key: string; title: string; description: string; spans: TodaySpan[] };
export type TodayLayoutResponse = { widgets: TodayWidget[]; catalog: TodayCatalogItem[] };

export const Today = {
  queue: () => unwrap(api.get<TodayQueueResponse>('/today')),
  // The personalized Today board — widgets + order + visibility + width,
  // reconciled against the server-owned catalog on read. WHICH board depends
  // on the caller's division: the Services cockpit rail or the Talent
  // Solutions dashboard. One endpoint, two catalogs (0106).
  layout: () => unwrap(api.get<TodayLayoutResponse>('/today/layout')),
  saveLayout: (widgets: { key: string; visible: boolean; span?: TodaySpan }[]) =>
    unwrap(api.put<TodayLayoutResponse>('/today/layout', { widgets })),
  // Role-driven KPI strip. Leadership → org; rep → own; others → empty.
  kpis: (range: KpiRange) =>
    unwrap(api.get<TodayKpisResponse>('/today/kpis', {
      params: { period: range.period, start: range.start, end: range.end },
    })),
  // Dismissals carry reasons — they are learning signal, never silent.
  dismiss: (body: { fingerprint: string; reason: TodayDismissReason; snooze_hours?: number }) =>
    unwrap(api.post<{ fingerprint: string; reason: string; snoozed_until: string | null }>(
      '/today/dismiss', body,
    )),
};

// ─── Autonomous Operations (MVP-5) ───────────────────────────────────────────
// Read-only frontend wiring for the EXISTING /operations/* backend (no new API).
// The nightly cycle composes the specialists and records ONE operations_review
// per org; this surfaces the latest one in the AI Operations Center.
export type OperationsEscalation = {
  code?: string;
  severity?: string;
  why?: string;
  expected_outcome?: string;
  suggested_action?: string;
  /** Evidence references (the backend field is `evidence`). */
  evidence?: string[];
  audience?: string[];
  [k: string]: unknown;
};
export type OperationsReview = {
  id: string | null;
  available: boolean;
  as_of: string | null;
  fiscal_year: number | null;
  trigger: string | null;
  summary: Record<string, unknown> | null;
  escalations: OperationsEscalation[];
  diff: Record<string, unknown> | null;
  narrative: string | null;
  evidence_refs: string[];
};
export const Operations = {
  latest: () => unwrap(api.get<OperationsReview>('/operations/latest')),
};

// ─── Revenue Intelligence (MVP-3) ────────────────────────────────────────────
// Read-only wiring for the EXISTING /revenue-intelligence backend (CRO briefing
// — previously no UI). Composition only; no revenue computed client-side.
export type RevenueRecommendation = {
  code?: string;
  why?: string;
  action?: string;
  business_impact?: string;
  expected_outcome?: string;
  evidence?: string[];
  priority?: string | number;
  source?: string;
  [k: string]: unknown;
};
export type RevenueHealth = {
  target?: number;
  won_to_date?: number;
  won_provisional?: number;
  weighted_pipeline?: number;
  gap?: number;
  coverage?: number;
  attainment?: number;
  elapsed_fraction?: number;
  pace?: string;
  [k: string]: unknown;
};
export type RevenueBriefing = {
  fiscal_year?: number;
  // The fiscal window this briefing covers (server-derived, `period_end`
  // EXCLUSIVE) so its cards can drill to the same population.
  period_start?: string | null;
  period_end?: string | null;
  generated_at?: string;       // when this briefing was assembled (ISO)
  review_as_of?: string | null; // freshness of the underlying revenue review
  // Age of that review in seconds. The AGE (not just the timestamp) is what
  // lets the panel say "6 days old" instead of making the reader subtract.
  review_age_seconds?: number | null;
  refreshed?: boolean;         // true when this briefing forced a new review
  executive_summary?: string;
  revenue_health?: RevenueHealth;
  recommendations?: RevenueRecommendation[];
  reporting_currency?: string;
  fx_indicative?: boolean;
  evidence_refs?: string[];
  [k: string]: unknown;
};
export const RevenueIntelligence = {
  briefing: () => unwrap(api.get<RevenueBriefing>('/revenue-intelligence/briefing')),
  /** Recompute the underlying revenue review, then return the fresh briefing.
   *  POST because it persists a new review (real LLM narration) — the GET
   *  deliberately reuses the last one. */
  refreshBriefing: () =>
    unwrap(api.post<RevenueBriefing>('/revenue-intelligence/briefing/refresh')),
};

// ─── Business Approval Requests (FR-AP-*) ────────────────────────────────────

export type ApprovalRequestRecord = {
  id: string;
  request_type: string;
  entity_type: string;
  entity_id: string | null;
  payload: Record<string, unknown>;
  rationale: string;
  status: 'pending' | 'approved' | 'rejected' | 'cancelled' | 'executed' | 'expired';
  approver_role_required: string;
  requested_by_user_id: string;
  requested_at: string;
  sla_due_at: string;
  decided_by_user_id: string | null;
  decided_at: string | null;
  decision_note: string | null;
  executed_at: string | null;
};

export const ApprovalRequests = {
  submit: (body: {
    request_type: string;
    entity_type: string;
    entity_id?: string | null;
    payload?: Record<string, unknown>;
    rationale: string;
    approver_role_required?: string;
  }) => unwrap(api.post<ApprovalRequestRecord>('/approval-requests', body)),
  list: (params?: { status?: string; request_type?: string; limit?: number }) =>
    unwrap(api.get<ApprovalRequestRecord[]>('/approval-requests', { params })),
  pendingForMe: () =>
    unwrap(api.get<{ pending_for_me: number }>('/approval-requests/pending-for-me')),
  get: (id: string) =>
    unwrap(api.get<ApprovalRequestRecord>(`/approval-requests/${id}`)),
  /** `editedPayload` carries reviewer edits to the draft's human-text fields
   *  (subject / body_markdown). The engine whitelists what may change, audits
   *  the diff, and executes the EDITED text — 005 §6 approve-with-edit. */
  approve: (id: string, note?: string, editedPayload?: Record<string, unknown>) =>
    unwrap(api.post<ApprovalRequestRecord>(`/approval-requests/${id}/approve`, {
      note: note ?? null,
      ...(editedPayload ? { edited_payload: editedPayload } : {}),
    })),
  reject: (id: string, note: string) =>
    unwrap(api.post<ApprovalRequestRecord>(`/approval-requests/${id}/reject`, { note })),
  cancel: (id: string) =>
    unwrap(api.post<ApprovalRequestRecord>(`/approval-requests/${id}/cancel`)),
};

// ─── Bulk Import (FR-B-05) ───────────────────────────────────────────────────

export type BulkImportJob = {
  id: string;
  entity_type: 'account' | 'contact' | 'lead';
  file_name: string;
  status: string;
  uploaded_by_user_id: string;
  uploaded_at: string;
  total_rows: number;
  rows_pending_review: number;
  rows_accepted: number;
  rows_rejected: number;
  rows_committed: number;
  rows_failed: number;
  committed_at: string | null;
};

export type BulkImportRow = {
  id: string;
  row_number: number;
  raw_data: Record<string, string>;
  status: string;
  matched_entity_id: string | null;
  dedup_similarity: number | null;
  validation_error: string | null;
  committed_entity_id: string | null;
};

/** Entities the importer supports. `opportunity` was missing here while the
 *  server already accepted it, which is why BulkImport.tsx had a type error. */
export type ImportEntityType = 'account' | 'contact' | 'lead' | 'opportunity';

/** One proposed column -> field mapping. `basis`/`score` travel from the server
 *  so the UI can show a fuzzy guess as unconfirmed instead of pre-selecting it
 *  like a certainty; `confident` is the SERVER's threshold call, so both
 *  surfaces agree on what confident means. */
export type MappingSuggestion = {
  header: string;
  field: string | null;
  score: number;
  basis: 'exact' | 'alias' | 'fuzzy' | 'none' | string;
  confident: boolean;
  /** Set when the column is RECOGNISED but deliberately not importable (app-owned
   *  state such as MQL Status). Null means simply unrecognised - the UI must not
   *  present "we will not import this, because..." as "we could not place this". */
  not_importable?: string | null;
};

export type ImportFieldOption = {
  field: string;
  label: string;
  kind: string;
  required: boolean;
  hint: string;
};

export type ImportRowIssue = { code: string; label: string; count: number };

/** One row the import would refuse, with the same sentence the import itself
 *  would have given. Row numbers match the Bulk Import review page. */
export type ImportRowError = { row: number; field: string; message: string };

/** A row that will import cleanly but is already on file — skipped, not
 *  refused. Nothing is wrong with it; we simply already hold that record, and
 *  the fix is a different value in the sheet. Predicted only where the match is
 *  exact (leads), so the preview cannot promise what the import contradicts. */
export type ImportDuplicateRow = { row: number; value: string; reason: string };

/** Which named accounts a file lands on, and which it will create. Resolved
 *  against live data (account matching is exact, so this is a promise the
 *  import keeps) — unlike dedup, which is deliberately not predicted. */
export type ImportAccountPlan = {
  matched: string[];
  will_create: string[];
  /** What happens to a row naming a company we do NOT hold. Three entities,
   *  three genuinely different answers — which is why this replaced a boolean
   *  `creates_supported`: two states could not tell "refused" apart from
   *  "imported without one", so the modal promised the wrong thing.
   *
   *   'created'            — leads. A lead may introduce a company.
   *   'imported_unlinked'  — contacts. The person imports with no company;
   *                          the dropped name goes to the audit trail.
   *   'refused'            — opportunities, and not by choice:
   *                          `opportunities.account_id` is NOT NULL. */
  unmatched_effect: 'created' | 'imported_unlinked' | 'refused';
};

/** The company an IMPORT named for a deal whose account is not in the StaffMind yet
 *  (0076). `account_name` is null for those, so the grid falls back to this —
 *  otherwise the row reads "—" and nobody can tell who the deal is with, which
 *  is the one thing needed in order to link it. */
export type UnlinkedDealAccount = string | null;

export type ImportRegionPlan = {
  /** The header mapped to `region`, or null when the file has none. */
  column: string | null;
  from_file: number;
  /** Values the file states that this org does not hold — refused at commit,
   *  surfaced here so they are seen before the import rather than after. */
  unresolved_values: string[];
  /** Rows that state no region AND whose country names none — those records
   *  carry NO territory (0076/0077). Was `from_actor`, when they inherited the
   *  importing user's region; renamed with the behaviour so a stale client
   *  cannot print a sentence that is no longer true. */
  left_blank: number;
  actor_region: string | null;
};

export type ImportAnalysis = {
  entity_type: string;
  file_name: string;
  total_rows: number;
  /** Rows that would import cleanly under the mapping analysed. */
  importable_rows: number;
  /** Why the rest would not. Dedup is absent on purpose: it is decided per row
   *  against live data at upload, so predicting it here would show a number the
   *  import then contradicts. */
  row_issues: ImportRowIssue[];
  /** Which rows would be refused, and why — so the sheet can be fixed
   *  before anything is created. */
  row_errors: ImportRowError[];
  row_errors_truncated: boolean;
  /** Rows already on file. Excluded from `importable_rows`, so the count and
   *  the Import button describe what will really arrive. Predicted from each
   *  entity's EXACT dedup test, so the preview cannot claim a duplicate the
   *  import then accepts. */
  duplicate_rows: ImportDuplicateRow[];
  /** Set when the entity's real dedup test is WIDER than the exact one above
   *  (accounts also match on SIMILAR names, decided at upload). Rendered as-is
   *  so the residual uncertainty is stated, not discovered. */
  duplicate_note?: string | null;
  account_plan: ImportAccountPlan;
  /** WHERE EACH ROW'S REGION COMES FROM. Rendered on the mapping step because
   *  it was silent, and silence put 1,001 imported accounts in one region: the
   *  file had no Region column, every row inherited the importing admin's
   *  region, and the result looked deliberate. Region governs who can ever SEE
   *  a record, so the fallback has to be a choice made with the count visible.
   *  Null for contacts, which have no region of their own. */
  region_plan?: ImportRegionPlan | null;
  headers: string[];
  suggestions: MappingSuggestion[];
  missing_required: string[];
  unmapped_headers: string[];
  sample: Record<string, string>[];
  /** The catalogue comes from the server so the client never hardcodes a field
   *  list that could drift from it. */
  fields: ImportFieldOption[];
};

/** One commit request. A module-level function, NOT a method reached through
 *  the exported object: `commitAll` used to call `BulkImportApi.commit(...)`,
 *  and this object is exported as `BulkImport` — callers alias it. That threw
 *  `BulkImportApi is not defined` at the moment the user pressed Commit on
 *  3,042 contacts, which is the worst possible time to find a typo'd
 *  reference. Nothing here depends on what the object is called any more. */
const commitChunk = (jobId: string, limit?: number) =>
  unwrap(api.post<{ committed: number; failed: number; remaining: number }>(
    `/bulk-import/jobs/${jobId}/commit`,
    undefined,
    { params: limit ? { limit } : undefined, timeout: IMPORT_TIMEOUT_MS },
  ));

export const BulkImport = {
  /** Inspect a spreadsheet and propose a mapping. Writes NOTHING, so an
   *  abandoned analysis leaves no job or rows behind. */
  analyze: (
    entity_type: ImportEntityType,
    file: File,
    /** Send the CONFIRMED mapping to get counts for the import about to run;
     *  omit it on the first call to get the proposal. */
    columnMapping?: Record<string, string>,
    /** Where this file came from, e.g. 'dynamics'. Sent to ANALYZE as well as
     *  upload because whether a row is already-imported depends entirely on
     *  it — without it the preview would promise "1,019 ready" for a file the
     *  import then skips wholesale. */
    sourceSystem?: string,
    /** The fallback Source for leads. Sent to ANALYZE because whether a lead
     *  row can import depends on it — the row's own Source wins, this fills
     *  the blanks — and a preview that cannot see it promises rows the import
     *  then refuses. */
    sourceChannel?: string,
  ) => {
    const fd = new FormData();
    fd.append('entity_type', entity_type);
    fd.append('file', file);
    if (columnMapping && Object.keys(columnMapping).length > 0) {
      fd.append('column_mapping', JSON.stringify(columnMapping));
    }
    if (sourceSystem) fd.append('source_system', sourceSystem);
    if (sourceChannel) fd.append('source_channel', sourceChannel);
    return unwrap(api.post<ImportAnalysis>('/bulk-import/analyze', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      // Reads and validates every row (and predicts duplicates with one query
      // per entity) — seconds on a real file, not milliseconds.
      timeout: IMPORT_TIMEOUT_MS,
    }));
  },
  upload: (
    entity_type: ImportEntityType,
    file: File,
    opts?: {
      /** header -> canonical field. Omit for a file already using canonical
       *  headers (the pre-mapping callers still work). */
      columnMapping?: Record<string, string>;
      /** Applied to EVERY row. An unknown value is registered as a lead source
       *  on first use, so a typed source is still filterable and reportable. */
      sourceChannel?: string;
      /** Where this file came from, e.g. 'dynamics'. Declared ONCE for the
       *  whole file rather than as a column — every row in a D365 export came
       *  from D365 — and combined with each row's source id it makes the
       *  import RE-RUNNABLE: a second upload reports every row as already
       *  imported instead of creating a second copy. */
      sourceSystem?: string;
      /** OPPORTUNITIES ONLY. Count this file's OPEN deals in the forecast.
       *  Off unless a person ticks it: `has_promise` is a rep's own
       *  commitment, so the importer never assumes it — but a migrated book
       *  otherwise shows every deal in the pipeline and nothing in the
       *  forecast, which is what the org hit on 486 imported deals. */
      promiseOpenDeals?: boolean;
    },
  ) => {
    const fd = new FormData();
    fd.append('entity_type', entity_type);
    fd.append('file', file);
    if (opts?.columnMapping && Object.keys(opts.columnMapping).length > 0) {
      fd.append('column_mapping', JSON.stringify(opts.columnMapping));
    }
    if (opts?.sourceChannel) fd.append('source_channel', opts.sourceChannel);
    if (opts?.sourceSystem) fd.append('source_system', opts.sourceSystem);
    // Sent only when TRUE: the server defaults it to false, and a "false"
    // string in a multipart field is a classic way to send the opposite of
    // what you meant.
    if (opts?.promiseOpenDeals) fd.append('promise_open_deals', 'true');
    return unwrap(api.post<BulkImportJob>('/bulk-import/upload', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      // Stores every row AND runs dedup per row — ~6 ms each, so ~19 s for a
      // 3,000-row contacts file. Cannot be chunked: the whole file has to be
      // staged before anything can be reviewed.
      timeout: IMPORT_TIMEOUT_MS,
    }));
  },
  listJobs: (limit = 50) =>
    unwrap(api.get<BulkImportJob[]>('/bulk-import/jobs', { params: { limit } })),
  getJob: (id: string) =>
    unwrap(api.get<BulkImportJob>(`/bulk-import/jobs/${id}`)),
  // Clears the job from the history. Does NOT remove the records it
  // created — deleting the receipt is not undoing the purchase.
  deleteJob: (id: string) =>
    unwrap(api.delete<void>(`/bulk-import/jobs/${id}`)),
  listRows: (jobId: string, status?: string) =>
    unwrap(api.get<BulkImportRow[]>(`/bulk-import/jobs/${jobId}/rows`, {
      params: status ? { status } : undefined,
    })),
  reviewRow: (rowId: string, accept: boolean) =>
    unwrap(api.post<BulkImportRow>(`/bulk-import/rows/${rowId}/review`, { accept })),
  bulkReview: (jobId: string, opts: { accept_all_pending?: boolean; accept_duplicates?: boolean }) =>
    unwrap(api.post<{ accepted: number }>(`/bulk-import/jobs/${jobId}/bulk-review`, opts)),
  /** Commit at most `limit` accepted rows; `remaining` says how many are
   *  left. See `commitAll` below — callers should use that. */
  commit: (jobId: string, limit?: number) => commitChunk(jobId, limit),
  /** Commit an entire job, in chunks, reporting progress.
   *
   *  A commit costs ~12-18 ms per row server-side, so the org's 3,042-contact
   *  file needs ~50 seconds — well past the 15-second client timeout. What
   *  that looked like was the worst possible outcome: the browser reported a
   *  failure while every row had actually landed, so the natural next move was
   *  to import the file again.
   *
   *  Chunking fixes the cause rather than the symptom. Each request stays
   *  short (so no proxy or ingress idle timeout can bite), the user sees rows
   *  arriving instead of a spinner, and an interruption leaves a job that is
   *  visibly half-done with the remaining rows still queued — re-running the
   *  commit picks up exactly where it stopped, because only `accepted` rows
   *  are eligible and a committed row is no longer one.
   */
  commitAll: async (
    jobId: string,
    onProgress?: (done: number, failed: number) => void,
    chunk = 250,
  ) => {
    let committed = 0;
    let failed = 0;
    // Bounded rather than `while (true)`: at 250 rows a chunk this covers
    // 250,000 rows, far past the 10,000-row file cap, and a server that
    // stopped reporting progress ends the loop instead of hanging the tab.
    for (let pass = 0; pass < 1000; pass += 1) {
      const r = await commitChunk(jobId, chunk);
      committed += r.committed;
      failed += r.failed;
      onProgress?.(committed + failed, failed);
      if (!r.remaining) break;
      // A pass that committed nothing but still reports rows waiting would
      // loop forever — stop and let the caller show what happened.
      if (r.committed === 0 && r.failed === 0) break;
    }
    return { committed, failed };
  },
  /**
   * The rows this import could not take, as a CSV to fix and re-upload.
   *
   * Returns the raw Axios response so `saveBlobResponse` can use the server's
   * own filename (it carries the UTC generation timestamp). The FILE is built
   * server-side by `ExportService.render` — never assembled here, because a
   * browser-made file cannot be audited (the deleted `exportAllPages` is the
   * cautionary tale).
   *
   * Omit `status` for everything outstanding: refused at upload, refused at
   * commit, and held as a possible duplicate.
   */
  failedRowsCsv: (jobId: string, status?: string) =>
    api.get<Blob>(`/bulk-import/jobs/${jobId}/failed-rows.csv`, {
      params: status ? { status } : undefined,
      responseType: 'blob',
    }),

  /** A blank spreadsheet with this entity's columns, ready to fill in.
   *
   *  Headers only, deliberately: an example row left in place and uploaded
   *  imports as a real record. The column names are the importer's own
   *  canonical ones, so a filled-in template maps 1:1 with nothing to confirm.
   */
  templateXlsx: (entity_type: ImportEntityType) =>
    api.get<Blob>(`/bulk-import/template/${entity_type}.xlsx`, {
      responseType: 'blob',
    }),
};

// ─── Global Search (FR-S-01) ─────────────────────────────────────────────────

export type SearchHit = {
  type: 'account' | 'contact' | 'lead' | 'opportunity' | 'activity';
  id: string;
  title: string;
  subtitle?: string | null;
  snippet?: string | null;
  region?: string | null;
};

export type SearchResponse = {
  query: string;
  hits: SearchHit[];
  counts_by_type: Record<string, number>;
  truncated: boolean;
};

export const Search = {
  /** Cross-entity global search. `q` minimum 2 chars. */
  global: (q: string, opts?: { limit_per_type?: number; types?: string }) => {
    const params: Record<string, unknown> = { q };
    if (opts?.limit_per_type) params.limit_per_type = opts.limit_per_type;
    if (opts?.types)          params.types          = opts.types;
    return unwrap(api.get<SearchResponse>('/search', { params }));
  },
};

// ─── Contacts ────────────────────────────────────────────────────────────────

// PATCH body for /contacts/{id}. Every field optional — only present keys
// are written. `owner_user_id: null` unassigns; omitting the key leaves
// ownership unchanged. Mirrors src/schemas/contact.py::ContactUpdate.
export type ContactUpdateBody = {
  first_name?: string;
  last_name?: string;
  email?: string;
  phone?: string | null;
  title?: string | null;
  linkedin_url?: string | null;
  is_primary?: boolean;
  is_decision_maker?: boolean;
  is_influencer?: boolean;
  owner_user_id?: string | null;
  // Migration 0026 — direct contact properties.
  lifecycle_stage?: string | null;
  lead_status?: string | null;
  preferred_channel?: string | null;
  last_interaction_at?: string | null;
  // Staffing (0098).
  is_hiring_manager?: boolean;
  contact_department?: string | null;
  account_id?: string;
};

export type BulkOwnerAssignment = {
  contact_id: string;
  owner_user_id: string | null;
};

/** Shared wire shapes for every EXPLAINED health score (customer health,
 *  contact relationship health). The card that renders them —
 *  `components/shared/ExplainedHealthCard` — consumes these; the types live
 *  here because they are the API contract, not a UI concern. */
export type HealthBand = 'healthy' | 'watch' | 'at_risk' | 'unestablished';
export type HealthFactor = { label: string; points: number; evidence: string };
export type HealthRubricRow = { label: string; max_points: number; description: string };

/** Explained contact relationship health (deterministic arithmetic over the
 *  contact's logged activity rows — `score` is the exact sum of `factors`).
 *  `score: null` + `band: 'unestablished'` is the honest no-evidence answer. */
export type ContactRelationshipHealth = {
  contact_id: string;
  as_of: string;
  last_interaction_at: string | null;
  score: number | null;
  band: HealthBand;
  factors: HealthFactor[];
  why?: string;
  /** One-sentence headline, restating the biggest gap in `factors`. */
  verdict: string;
  /** The imperative next step that gap implies. */
  next_action: string;
  rubric: HealthRubricRow[];
  max_score: number;
  honest_gaps: string[];
  basis: string;
  signals: Record<string, number | null>;
};

export const Contacts = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/contacts', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/contacts/${id}`)),
  relationshipHealth: (id: string) =>
    unwrap(api.get<ContactRelationshipHealth>(`/contacts/${id}/relationship-health`)),
  create: (body: RemoteRecord) => unwrap(api.post<RemoteRecord>('/contacts', body)),
  update: (id: string, body: ContactUpdateBody) =>
    unwrap(api.patch<RemoteRecord>(`/contacts/${id}`, body)),
  bulkAssignOwner: (assignments: BulkOwnerAssignment[]) =>
    unwrap(api.post<{
      previous_assignments: BulkOwnerAssignment[];
      updated: number;
    }>('/contacts/bulk-assign-owner', { assignments })),
  bulkDelete: (contact_ids: string[]) =>
    unwrap(api.post<{ affected: number }>('/contacts/bulk-delete', { contact_ids })),
  bulkRestore: (contact_ids: string[]) =>
    unwrap(api.post<{ affected: number }>('/contacts/bulk-restore', { contact_ids })),
};

// ─── Org email integration ───────────────────────────────────────────────────

export type EmailIntegrationState = {
  is_connected: boolean;
  provider?: string | null;
  from_address?: string | null;
  smtp_host?: string | null;
  smtp_port?: number | null;
  smtp_username?: string | null;
  /** True iff the org has stored an (encrypted) SMTP password. The
   *  ciphertext itself is never returned to the client. */
  smtp_auth_configured?: boolean;
  smtp_use_starttls?: boolean;
  notes?: string | null;
  connected_at?: string | null;
  connected_by_user_id?: string | null;
};

export type EmailIntegrationConfig = {
  provider: string;
  from_address: string;
  smtp_host?: string | null;
  smtp_port?: number | null;
  smtp_username?: string | null;
  /** Omit (undefined) to leave the existing password unchanged.
   *  Empty string to clear it. Any other value sets a new password. */
  smtp_password?: string | null;
  smtp_use_starttls?: boolean;
  notes?: string | null;
};

export type EmailTestResult = {
  delivered: boolean;
  to_address: string;
  channel: string;
  message_id: string;
  note: string;
};

export const OrgEmailIntegration = {
  get: () => unwrap(api.get<EmailIntegrationState>('/org/email-integration')),
  /** Send a test email to the acting admin through the REAL send path — same
   *  channel resolution, audit row and live-data redirect as a proposal. */
  test: () => unwrap(api.post<EmailTestResult>('/org/email-integration/test', {})),
  save: (body: EmailIntegrationConfig) =>
    unwrap(api.post<EmailIntegrationState>('/org/email-integration', body)),
  clear: () => unwrap(api.delete<void>('/org/email-integration')),
};

// ─── Leads ───────────────────────────────────────────────────────────────────

// Body for PATCH /leads/{id} (LeadUpdate). Every field optional —
// only present fields are changed. Mirrors src/schemas/lead.py::LeadUpdate.
export type LeadUpdateBody = {
  subject?: string;
  source_channel?: string;
  source_sub_channel?: string | null;
  account_id?: string | null;
  primary_contact_id?: string | null;
  estimated_value?: number;
  currency?: string;
};

export const Leads = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/leads', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/leads/${id}`)),
  create: (body: RemoteRecord) => unwrap(api.post<RemoteRecord>('/leads', body)),
  update: (id: string, body: LeadUpdateBody) =>
    unwrap(api.patch<RemoteRecord>(`/leads/${id}`, body)),
  // Advisory BANT checklist — merge-style PATCH. Only present keys change.
  setBant: (id: string, body: Partial<Record<'budget' | 'authority' | 'need' | 'timeline' | 'competitive', boolean>>) =>
    unwrap(api.patch<RemoteRecord>(`/leads/${id}/bant`, body)),
  // Admin delete (soft) — backend gates to org_admin / super_admin (403 otherwise).
  delete: (id: string) => api.delete<void>(`/leads/${id}`),
  /** What removing an already-converted lead would take with it (read-only). */
  removalPreview: (id: string) =>
    unwrap(api.get<{
      lead_id: string; lead_subject: string;
      opportunity: { id: string; name: string; stage: string; close_outcome: string | null } | null;
      blocked_reason: string | null;
      lead_only_available: boolean;
      cascade_effects: string[];
      not_removed: string[];
    }>(`/leads/${id}/removal-preview`)),
  /** Remove a converted lead AND the opportunity it became. Manager+; soft and
   *  audited on both, so the recycle bin can restore them. */
  removeConverted: (id: string, scope: 'lead_only' | 'lead_and_opportunity' = 'lead_and_opportunity') =>
    unwrap(api.post<{
      lead_id: string; opportunity_id: string | null;
      opportunity_name: string | null; scope: string;
    }>(`/leads/${id}/remove-converted`, { scope })),
  bulkDelete: (ids: string[]) => unwrap(api.post<{ affected: number }>('/leads/bulk-delete', { ids })),
  bulkRestore: (ids: string[]) => unwrap(api.post<{ affected: number }>('/leads/bulk-restore', { ids })),
  convert: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/convert`, body)),
  mqlApprove: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/mql/approve`, body)),
  mqlReject: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/mql/reject`, body)),
  // Set/update the MQL score outside the approve moment (advisory). Pass
  // agent_recommended:true to record the AGT-03 suggestion (→ agent_recommended).
  setScore: (id: string, body: { mql_score: number; agent_recommended?: boolean }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/score`, body)),
  // Body's `reason` field is captured as the SQL rationale in the audit
  // log (V&R FR-Q-03). Pass {} for legacy callers that don't collect one.
  sqlApprove: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/sql/approve`, body)),
  sqlReject: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/sql/reject`, body)),
  // (removed dead `promise` client method — a lead "promise" has no UI surface;
  // has_promise is an Opportunity concept, wired there via OpportunitiesApi.)
  // Materialize the lead's captured (typed) person as a real Contact on the
  // lead's account + link it. Only valid once the lead has an account.
  saveContact: (id: string) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/save-contact`, {})),
  // Re-open a disqualified lead (RD `disqualified -> re-opened`) — the
  // correction for a mistaken gate rejection. Manager+, and `reason` is
  // REQUIRED (the server refuses a blank one): re-opening overturns somebody
  // else's recorded decision. Resets the rejected gate to pending and returns
  // the lead to the stage it held before the closure.
  reopen: (id: string, body: { reason: string }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/reopen`, body)),
  closeWithoutConversion: (id: string, body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/close-without-conversion`, body)),
  reassign: (id: string, body: { new_owner_user_id: string }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/reassign`, body)),
  // V&R Option C — manual status flip within the in-flight pipeline
  // (new / attempting_contact / engaged). Terminal states still flow
  // through their dedicated endpoints (sql/approve, convert, sql/reject).
  changeStatus: (id: string, body: { new_status: string; reason?: string }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/status`, body)),
};

// ─── Opportunities ───────────────────────────────────────────────────────────

export const Opportunities = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/opportunities', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/opportunities/${id}`)),
  // Admin delete (soft) — backend gates to org_admin / super_admin (403 otherwise).
  delete: (id: string) => api.delete<void>(`/opportunities/${id}`),
  bulkDelete: (ids: string[]) => unwrap(api.post<{ affected: number }>('/opportunities/bulk-delete', { ids })),
  bulkRestore: (ids: string[]) => unwrap(api.post<{ affected: number }>('/opportunities/bulk-restore', { ids })),
  // Pass-2 FIX A3 (FM-028): contacts on the deal's account.
  contacts: (id: string) =>
    unwrap(api.get<RemoteRecord[]>(`/opportunities/${id}/contacts`)),
  create: (body: RemoteRecord) => unwrap(api.post<RemoteRecord>('/opportunities', body)),
  // NOTE: backend uses POST /stage (not PATCH) — verified in src/routers/opportunities.py.
  // Body shape MUST match StageChangeRequest in src/schemas/opportunity.py — { new_stage, reason? }.
  // FR-OC-09 — re-open a closed-lost opportunity. Role-gated server-side.
  reopen: (id: string, reason: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/reopen`, { reason })),
  // Governed Won-correction — unwind a mis-booked win with a mandatory
  // reason. Hard revert is manager+; a rep may revert their own provisional
  // mark. Contract-backed / actuals-recorded wins are refused server-side.
  revertWon: (id: string, reason: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/revert-won`, { reason })),
  changeStage: (id: string, stage: string, reason?: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/stage`, { new_stage: stage, reason })),
  // SubStatusRequest is { sub_status }.
  changeSubStatus: (id: string, sub_status: string | null) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/sub-status`, { sub_status })),
  // HeatRequest is { heat }.
  changeHeat: (id: string, heat: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/heat`, { heat })),
  // ProbabilityRequest is { probability_pct }.
  changeProbability: (id: string, probability_pct: number) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/probability`, { probability_pct })),
  promise: (id: string, body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/promise`, body)),
  // Slice E — partial update of inline-editable fields. Body keys that
  // are omitted from the object are left untouched on the backend;
  // sending `null` clears a nullable field.
  updateDetails: (id: string, body: {
    // Renaming a deal (2026-10-28). The server gates it exactly as every
    // other field here — owner-or-manager+, and refused outright once the
    // deal is closed — so there is no separate rename endpoint.
    name?: string;
    tcv_amount?: number | null;
    tcv_currency?: string;
    expected_close_date?: string | null;
    notes?: string | null;
    competitor_intel?: string | null;
    region_id?: string;
    primary_contact_id?: string | null;
    service_offering_id?: string;
    // Server has accepted this since the 2026-07-10 capture audit
    // (OpportunityDetailsUpdate.engagement_type); the client never offered it.
    engagement_type?: string | null;
    // Moving a deal to the right customer. The server clears a now-stale
    // primary contact as part of the same call.
    account_id?: string;
  }) =>
    unwrap(api.patch<RemoteRecord>(`/opportunities/${id}/details`, body)),
  // Change the deal's owner. Manager+/admin server-side, audited — mirrors
  // POST /leads/{id}/reassign. Deliberately NOT part of the details PATCH:
  // ownership carries its own role gate.
  reassign: (id: string, body: { new_owner_user_id: string }) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/reassign`, body)),
  // NOTE: there is deliberately no CLM-status write here — contract/legal
  // artefact status is CLM-owned truth; the StaffMind only renders the synced
  // read mirror (clm_status on the opportunity payload).
  // Slice F — Goals + Partners on the DealDetail surface.
  tagGoal: (oppId: string, goalId: string) =>
    api.post<void>(`/opportunities/${oppId}/goals/${goalId}`),
  untagGoal: (oppId: string, goalId: string) =>
    api.delete<void>(`/opportunities/${oppId}/goals/${goalId}`),
  listOppGoals: (oppId: string) =>
    unwrap(api.get<string[]>(`/opportunities/${oppId}/goals`)),
  addPartner: (oppId: string, body: { partner_name: string; partner_type: 'solution' | 'technology' }) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${oppId}/partners`, body)),
  listPartners: (oppId: string) =>
    unwrap(api.get<RemoteRecord[]>(`/opportunities/${oppId}/partners`)),
  removePartner: (oppId: string, partnerId: string) =>
    api.delete<void>(`/opportunities/${oppId}/partners/${partnerId}`),
  // ProposalUrlBody uses { url } (HttpUrl | None).
  patchProposalUrl: (id: string, url: string | null) =>
    unwrap(api.patch<RemoteRecord>(`/opportunities/${id}/proposal-url`, { url })),
  // CloseWonRequest is { provisional, reasons?, reason?, notes? }. Defaults to
  // provisional=true on backend.
  //
  // `reasons` (plural) is the current field — a deal is won for several reasons
  // at once, so the Win Reason control is multi-select (migration 0058 stores
  // `closed_won_reasons text[]`). `reason` is the DEPRECATED scalar, kept only so
  // an older caller still parses; the backend's `resolved_reasons` folds it into
  // the list. Send one or the other, not both.
  //
  // `notes` carries the typed text when the user picks "Other".
  closeWon: (
    id: string,
    // RD §C.2 evidence gate — a HARD win (provisional:false) with no
    // executed/linked contract must carry won_exception_reason + evidence_ref.
    // The provisional UI path needs neither.
    body: {
      provisional?: boolean;
      reasons?: string[];
      /** @deprecated send `reasons` — folded server-side by resolved_reasons. */
      reason?: string;
      notes?: string;
      won_exception_reason?: string;
      evidence_ref?: string;
      /** RD §H — the FINAL amount, as stated by the human closing the deal.
       *  OMIT it and the deal books its pursuit estimate (and says so): the
       *  server treats absence as "not stated", never as a request to clear a
       *  captured figure. Sent as a STRING so a NUMERIC(14,2) figure cannot be
       *  mangled by JS float rounding on the way out. */
      won_amount?: string;
      /** Only when the deal contracted in a currency it was not pursued in;
       *  omit to inherit the deal's own. */
      won_currency?: string;
    } = {},
  ) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/close-won`, body)),
  // CloseLostRequest is { reason, competitor?, notes? }. `reason` MUST be a ClosedLostReason enum value.
  closeLost: (id: string, reason: string, competitor?: string, notes?: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/close-lost`, { reason, competitor, notes })),
  // DownSizeRequest is { new_tcv, currency, new_end_date?, reason?, supporting_email_ref? }.
  downSize: (id: string, body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/down-size`, body)),
};

// ─── Audit history ───────────────────────────────────────────────────────────
// Rows arrive ALREADY humanized and id-resolved (src/services/audit_rules.py +
// audit_read_service.py). The client must not humanize an action code or try to
// resolve a UUID — `context` has five shapes and owner changes store bare ids,
// and both of those are the server's problem, decided in one place.

/** One before/after pair. `previousMissing` is NOT `previous === null`:
 *  null means the field was recorded as empty, missing means nobody recorded a
 *  before-value at all. Only ~14 of ~215 audit write sites capture one, so the
 *  UI must say "not recorded" rather than imply the field used to be blank. */
export type AuditChange = {
  field: string;
  field_label: string;
  previous: string | null;
  current: string | null;
  previous_missing: boolean;
};

export type AuditEntry = {
  id: string;
  ts: string | null;
  actor_name: string | null;
  actor_user_id: string | null;
  action: string;
  action_label: string;
  /** 'field_change' | 'lifecycle' | 'system' */
  category: string;
  entity_type: string;
  entity_id: string | null;
  /** The record this row is about — resolved server-side. */
  entity_label: string | null;
  changes: AuditChange[];
  detail: Record<string, unknown> | null;
};

export type AuditPage = { items: AuditEntry[]; total: number; page: number; page_size: number };

export type AuditActionFacet = {
  action: string; label: string; category: string; count: number;
};

export const Audit = {
  /** One record's history, newest first, with direct-child events rolled up
   *  (proposals + approvals on a deal, contacts on an account). Visibility is
   *  inherited from the record itself, so no extra role check is needed here. */
  record: (params: {
    entity_type: 'accounts' | 'leads' | 'opportunities' | 'contacts';
    entity_id: string;
    include_system?: boolean;
    limit?: number;
    offset?: number;
  }) => unwrap(api.get<AuditPage>('/audit/record', { params })),
  /** The org-wide log. org_admin / super_admin only — a rep gets 403, which
   *  `useRemoteData` classifies as `forbidden` rather than a retryable error. */
  global: (params?: Record<string, unknown>) =>
    unwrap(api.get<AuditPage>('/audit', { params })),
  actions: () => unwrap(api.get<AuditActionFacet[]>('/audit/actions')),
  entityTypes: () =>
    unwrap(api.get<{ value: string; label: string }[]>('/audit/entity-types')),
};

// ─── Activities ──────────────────────────────────────────────────────────────

export const Activities = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<RemoteRecord>('/activities', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/activities/${id}`)),
  // Backend: POST /api/v1/activities — ActivityCreate body in src/schemas/activity.py.
  create: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/activities', body)),
  actionItems: (params?: Record<string, unknown>) =>
    unwrap(api.get<RemoteRecord>('/action-items', { params })),
  createActionItem: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/action-items', body)),
  completeActionItem: (id: string) =>
    unwrap(api.post<RemoteRecord>(`/action-items/${id}/complete`, {})),
  rescheduleActionItem: (id: string, dueDate: string | null) =>
    unwrap(api.patch<RemoteRecord>(`/action-items/${id}`, { due_date: dueDate })),
  reopenActionItem: (id: string) =>
    unwrap(api.post<RemoteRecord>(`/action-items/${id}/reopen`, {})),
};

// ─── Telemetry ───────────────────────────────────────────────────────────────
// V&R §3.2 SC #10 — adoption events ingest + admin DAU/WAU/MAU summary.

export type AdoptionSummary = {
  as_of: string;
  dau: number;
  wau: number;
  mau: number;
  total_active_users: number;
  dau_ratio: number;
  wau_ratio: number;
  mau_ratio: number;
};

export const Telemetry = {
  ingest: (events: Array<{ event_type: string; occurred_at?: string;
                           metadata?: Record<string, unknown> | null }>) =>
    unwrap(api.post<RemoteRecord>('/telemetry/event', { events })),
  adoptionSummary: () =>
    unwrap(api.get<AdoptionSummary>('/telemetry/adoption-summary')),
};

// ─── Reports ─────────────────────────────────────────────────────────────────

// MVP-1 quotes — the light proposal lifecycle (RD §D). The SEND routes
// through the Action Execution Engine (customer-visible ⇒ L1 approval).
export const Quotes = {
  listForOpportunity: (opportunity_id: string) =>
    unwrap(api.get<{ items: RemoteRecord[] }>('/quotes', { params: { opportunity_id } })),
  draft: (body: {
    opportunity_id: string; amount: string; currency: string;
    validity_until?: string | null; narrative?: string | null;
    document_sections?: Record<string, string> | null;
  }) => unwrap(api.post<RemoteRecord>('/quotes', body)),
  // On-demand AI narrative (the quote-narrative Skill) — generates without
  // persisting, for the editor's "Draft with AI" button.
  // Returns BOTH artefacts. `narrative` is unchanged for older callers; the
  // email keys are additive (2026-08-30).
  draftNarrative: (body: {
    opportunity_id: string; amount?: string; currency?: string;
    // Either artefact can be drafted on its own — a rep may write the covering
    // email themselves and have the document drafted, or the reverse.
    want_document?: boolean; want_email?: boolean;
  }) =>
    unwrap(api.post<{
      narrative: string; document_sections?: Record<string, string>;
      email_subject?: string; email_body?: string;
    }>(
      '/quotes/draft-narrative', body,
    )),
  // Edit a DRAFT proposal in place (before send). Blank narrative regenerates
  // the AI draft. Only fields present are changed.
  update: (quote_id: string, body: {
    amount?: string; currency?: string;
    validity_until?: string | null; narrative?: string | null;
    // The two artefacts, edited independently: correcting the covering email
    // must never rewrite the document (2026-08-30).
    document_sections?: Record<string, string> | null;
    email_subject?: string | null; email_body?: string | null;
  }) => unwrap(api.patch<RemoteRecord>(`/quotes/${quote_id}`, body)),
  // The rendered proposal PDF, exactly as the customer receives it. Fetched
  // through the app's client because the API takes a Bearer token, not a
  // cookie — a bare link would be unauthenticated. Before this existed the
  // customer was the first person ever to see the rendered document.
  document: (quote_id: string) =>
    api.get<Blob>(`/quotes/${quote_id}/document.pdf`, { responseType: 'blob' }),
  // Discard a DRAFT proposal created by mistake — soft-delete, recoverable, no
  // approval step. Draft-only server-side: a sent proposal is negotiation
  // history (RD §D), and a draft with a pending send approval is refused.
  remove: (quote_id: string) => unwrap(api.delete<void>(`/quotes/${quote_id}`)),
  send: (quote_id: string, body: {
    to_contact_id: string; subject?: string | null;
    // Omitted means attach — the server defaults it to true, which is the
    // behaviour every existing caller already relies on.
    attach_document?: boolean;
  }) =>
    unwrap(api.post<RemoteRecord>(`/quotes/${quote_id}/send`, body)),
  reply: (quote_id: string, body: { note: string; disposition?: string }) =>
    unwrap(api.post<RemoteRecord>(`/quotes/${quote_id}/reply`, body)),
  accept: (quote_id: string) =>
    unwrap(api.post<RemoteRecord>(`/quotes/${quote_id}/accept`, {})),
  decline: (quote_id: string, note?: string) =>
    unwrap(api.post<RemoteRecord>(`/quotes/${quote_id}/decline`, { note: note ?? null })),
};

export type FiscalYearRange = {
  earliest_fiscal_year: number;
  latest_fiscal_year: number;
  current_fiscal_year: number;
  fiscal_year_start_month: number;
  /** False when the org has no targets, actuals or deals at all. */
  has_data: boolean;
  /** Why the floor is where it is: 'revenue_data' | 'no_revenue_data' |
   *  'clamped_to_api_minimum' (data predates the oldest year the API
   *  accepts, so those years are withheld rather than 422-ing). */
  basis: string;
};

export const Reports = {
  /** Which fiscal years this org actually has revenue data for — the years
   *  the ONE FiscalPeriodPicker offers. Replaces a hardcoded 2019 anchor
   *  that offered empty years, and offered one (2019) the API rejects. */
  fiscalYearRange: () =>
    unwrap(api.get<FiscalYearRange>('/reports/fiscal-year-range')),
  salesLeaderDashboard: (params?: { fiscal_year?: number; quarter?: number }) =>
    unwrap(api.get<RemoteRecord>('/reports/sales-leader-dashboard', { params })),
  winLoss: () => unwrap(api.get<RemoteRecord>('/reports/win-loss')),
  aging: () => unwrap(api.get<RemoteRecord>('/reports/aging')),
  // Pass-3 #4: optional `dimension` flips the response from per-goal rows to
  // an aggregated view keyed by region / service_offering / account. Default
  // (undefined) keeps the legacy per-goal payload for existing callers.
  goalRollup: (dimension?: 'region' | 'service_offering' | 'account') =>
    unwrap(
      api.get<RemoteRecord>('/reports/goal-rollup', {
        params: dimension ? { dimension } : undefined,
      }),
    ),
  // Pass-2 FIX B1 (FM-034): per-rep leaderboard for the Reports page.
  // §E: accepts fiscal_year so Regional Performance can join it against the
  // BoB cockpit for the same fiscal year (both fed by one FiscalPeriodPicker).
  leaderboard: (fiscal_year?: number) =>
    unwrap(
      api.get<RemoteRecord>('/reports/leaderboard', {
        params: fiscal_year ? { fiscal_year } : undefined,
      }),
    ),
  multiCurrencyRollup: (base = 'USD') =>
    unwrap(api.get<RemoteRecord>('/reports/multi-currency-rollup', { params: { base_currency: base } })),
  sisterCompanies: () => unwrap(api.get<RemoteRecord>('/reports/sister-companies')),
  // FR-T-01..11 — Book-of-Business cockpit (Target / BoB / Forecast / Gap
  // triad). Powers the rewritten /book-of-business page.
  // `region_id` narrows the WHOLE payload -- headline and every axis -- and
  // takes the literal "unassigned" for deals that carry no region.
  bobCockpit: (
    fiscal_year?: number, region_id?: string, service_offering_id?: string,
  ) =>
    unwrap(
      api.get<RemoteRecord>('/reports/bob-cockpit', {
        params: {
          ...(fiscal_year ? { fiscal_year } : {}),
          ...(region_id ? { region_id } : {}),
          ...(service_offering_id ? { service_offering_id } : {}),
        },
      }),
    ),
};

// ─── Knowledge Base ──────────────────────────────────────────────────────────
// Reading is open to any org member; create/update/delete are gated to
// leadership/ops/admin in the backend service (403 otherwise).

export const Knowledge = {
  list: (params?: { category?: string; search?: string }) =>
    unwrap(api.get<RemoteRecord[]>('/knowledge', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/knowledge/${id}`)),
  create: (body: { title: string; category: string; body: string; tags?: string | null; is_published?: boolean }) =>
    unwrap(api.post<RemoteRecord>('/knowledge', body)),
  update: (id: string, body: Partial<{ title: string; category: string; body: string; tags: string | null; is_published: boolean }>) =>
    unwrap(api.patch<RemoteRecord>(`/knowledge/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/knowledge/${id}`),
};

// ─── Email Hub (templates) ───────────────────────────────────────────────────
// Read open to any org member; write gated to leadership/ops/marketing/admin.

export const EmailTemplates = {
  list: (params?: { category?: string; search?: string }) =>
    unwrap(api.get<RemoteRecord[]>('/email-templates', { params })),
  create: (body: { name: string; category: string; subject: string; body: string; is_shared?: boolean }) =>
    unwrap(api.post<RemoteRecord>('/email-templates', body)),
  update: (id: string, body: Partial<{ name: string; category: string; subject: string; body: string; is_shared: boolean }>) =>
    unwrap(api.patch<RemoteRecord>(`/email-templates/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/email-templates/${id}`),
};

// ─── Service offerings (catalog + admin CRUD) ───────────────────────────────
// Backed by GET / POST / PATCH / DELETE /api/v1/service-offerings. Reads open
// to any authenticated actor (every "pick an offering" picker needs it);
// writes gated to org_admin / super_admin on the backend.

export type ServiceOfferingRow = {
  id: string;
  code: string;
  name: string;
  parent_id: string | null;
  is_active: boolean;
};

export const ServiceOfferings = {
  list: (params?: { include_inactive?: boolean }) =>
    unwrap(api.get<ServiceOfferingRow[]>('/service-offerings', { params })),
  create: (body: { code: string; name: string; parent_id?: string | null; is_active?: boolean }) =>
    unwrap(api.post<ServiceOfferingRow>('/service-offerings', body)),
  update: (id: string, body: { name?: string; parent_id?: string | null; is_active?: boolean }) =>
    unwrap(api.patch<ServiceOfferingRow>(`/service-offerings/${id}`, body)),
  remove: (id: string) =>
    unwrap(api.delete<void>(`/service-offerings/${id}`)),
};

// ─── Regions (read-only reference) ───────────────────────────────────────────
// Phase 0 — backed by GET /api/v1/regions. The Lead/Opp create forms use this
// to render a real <Select> instead of asking the user to paste a UUID
// (root cause of the lead-create 422s reported in the redesign review).

export type RegionRow = {
  id: string;
  code: string;
  name: string;
  default_currency: string;
  is_active: boolean;
};

export type RegionCreateBody = {
  code: string;
  name: string;
  default_currency: string;
  is_active?: boolean;
};

export type RegionPatch = {
  name?: string;
  default_currency?: string;
  is_active?: boolean;
};

export const Regions = {
  list: () => unwrap(api.get<RegionRow[]>('/regions')),
  create: (body: RegionCreateBody) => unwrap(api.post<RegionRow>('/regions', body)),
  update: (id: string, body: RegionPatch) => unwrap(api.patch<RegionRow>(`/regions/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/regions/${id}`),
};

// ─── Industry Types (Account create/edit picker) ─────────────────────────────
// UAT fix 2026-08-25: Industry was a free-text box; it is now a searchable
// catalog with self-serve "add new". A GLOBAL catalog (not org-scoped) —
// reads open to any authenticated actor, adding open to CATALOG_CREATE_ROLES,
// edit/delete admin-only (see src/routers/industry_types.py).

export type IndustryTypeRow = {
  id: string;
  name: string;
  is_active: boolean;
};

export const IndustryTypes = {
  list: () => unwrap(api.get<IndustryTypeRow[]>('/industry-types')),
  create: (body: { name: string; is_active?: boolean }) =>
    unwrap(api.post<IndustryTypeRow>('/industry-types', body)),
  update: (id: string, body: { name?: string; is_active?: boolean }) =>
    unwrap(api.patch<IndustryTypeRow>(`/industry-types/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/industry-types/${id}`),
};

// ─── D365 Migration (Settings → D365 Migration) ─────────────────────────────
// One-time OData first sync + CSV corrections path. The server enforces the
// one-time-per-org×entity guardrail (migration_runs, 409 on a re-pull);
// CSV imports are re-runnable (source-key idempotency). Sales-ops/admin only.

/** The LATEST pull for one entity. Pulls are repeatable, so the server returns
 *  the most recent run per entity plus how many times it has run — "last pulled
 *  on <date>" replaced the old "slot consumed". */
export type MigrationRunRow = {
  entity: string;
  completed_at: string | null;
  rows_total: number;
  rows_created: number;
  rows_skipped: number;
  error_count: number;
  /** A pull in flight right now. The one state that hides Run pull, because the
   *  server refuses a concurrent run at the database. */
  running?: boolean;
  run_count?: number;
};

export type MigrationStatus = {
  configured: boolean;
  /** True since 0064: a completed pull no longer consumes a one-time slot. */
  repeatable?: boolean;
  mock: boolean;
  base_url: string | null;
  runs: MigrationRunRow[];
};

export type MigrationReport = {
  total_rows: number;
  accounts_created: number;
  accounts_dedup_skipped: number;
  contacts_created: number;
  contacts_dedup_skipped: number;
  leads_created: number;
  leads_dedup_skipped: number;
  opportunities_created: number;
  opportunities_dedup_skipped: number;
  errors: string[];
  dedup_queue_size: number;
};

/** One row that did not become a record, and why. */
export type MigrationRefusal = {
  file_name: string;
  row: number;
  status: string;
  reason: string;
  /** Enough of the row for a human to find it in their own spreadsheet. */
  identity: string;
};

/** One entity, reconciled from BOTH sources — the import ledger and the live
 *  records. Either alone can lie; the difference is what the report is for. */
export type MigrationReconciliationLine = {
  entity: string;
  source_rows: number;
  imported: number;
  /** Deliberately not created because we already hold that record. The
   *  desired outcome of a re-run, not a failure. */
  already_held: number;
  refused: number;
  /** Awaiting review, or accepted but not committed. Not imported. */
  in_flight: number;
  unknown: number;
  live_records: number;
  /** Rows the ledger cannot place — a defect in the importer, not the data. */
  unaccounted: number;
  /** imported minus records that actually exist. Positive = created and since
   *  deleted. Negative = more live records than these jobs created. */
  live_gap: number;
  verdict: string;
  refusals: MigrationRefusal[];
};

export type MigrationReconciliation = {
  source_system: string;
  entities: MigrationReconciliationLine[];
  /** The WORST entity verdict present — three clean entities do not outvote
   *  one discrepancy, and a partly-run migration is never clean. */
  verdict: string;
  may_sign: boolean;
  blocked_because: string | null;
  signed: {
    signed_at: string;
    signed_by_user_id: string | null;
    verdict_at_signing: string | null;
    counts_at_signing: Record<string, Record<string, number>> | null;
    note: string | null;
  } | null;
  scope: string[];
  /** Entities this report does NOT cover, so a clean verdict is never
   *  mistaken for "the whole migration is done". */
  not_covered: string[];
};

export const MigrationApi = {
  status: () => unwrap(api.get<MigrationStatus>('/migration/status')),
  /** How many records the ORG holds, per entity. Org-wide and NOT scoped to
   *  any migration — was called `/reconciliation` until 2026-09-08, and
   *  renamed because it never was one: it counts records that existed before
   *  any import and returns the same figure whether 1,019 rows landed or
   *  twelve did. Use `reconciliation` below for the real thing. */
  recordCounts: () =>
    unwrap(api.get<{ counts: Record<string, number> }>('/migration/record-counts')),
  /** The migration's deliverable (006 §6) — did everything arrive?
   *
   *  Compares the import LEDGER against the LIVE records for one source
   *  system and shows where they disagree. Admin only. */
  reconciliation: (sourceSystem: string) =>
    unwrap(api.get<MigrationReconciliation>('/migration/reconciliation', {
      params: { source_system: sourceSystem },
    })),
  signReconciliation: (sourceSystem: string, note: string) =>
    unwrap(api.post<MigrationReconciliation>('/migration/reconciliation/sign', {
      source_system: sourceSystem, note,
    })),
  // One-time OData pulls (order matters: accounts → contacts → leads → opps).
  pullAccounts: (region_id: string) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/accounts-odata', { region_id })),
  pullContacts: (default_account_id?: string | null) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/contacts-odata', {
      default_account_id: default_account_id || null,
    })),
  pullLeads: (region_id: string) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/leads-odata', { region_id })),
  pullOpportunities: (region_id: string) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/opportunities-odata', { region_id })),
  // CSV corrections path (re-runnable; source keys make re-import idempotent).
  csvAccounts: (csv_text: string, region_id: string) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/accounts', { csv_text, region_id })),
  csvContacts: (csv_text: string, default_account_id?: string | null) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/contacts', {
      csv_text, default_account_id: default_account_id || null,
    })),
  csvLeads: (csv_text: string, region_id: string) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/leads', { csv_text, region_id })),
  csvOpportunities: (csv_text: string, region_id: string) =>
    unwrap(api.post<MigrationReport>('/migration/dynamics/opportunities', { csv_text, region_id })),
};

// ─── Lead Statuses display config (admin-editable) ──────────────────────────
// Phase 1 thin-slice — backed by GET/PATCH /api/v1/lead-statuses. Drives the
// Leads page stat cards, status pills, and any future status dropdowns.
// `code` is read-only (locked to the backend LeadStatus enum).

export type LeadStatusDisplayRow = {
  id: string;
  code: string;
  label: string;
  color: string;
  icon: string | null;
  sort_order: number;
  show_as_kpi_card: boolean;
  is_active: boolean;
};

export type LeadStatusDisplayPatch = {
  label?: string;
  color?: string;
  icon?: string | null;
  sort_order?: number;
  show_as_kpi_card?: boolean;
  is_active?: boolean;
};

export const LeadStatuses = {
  list: () => unwrap(api.get<LeadStatusDisplayRow[]>('/lead-statuses')),
  update: (id: string, body: LeadStatusDisplayPatch) =>
    unwrap(api.patch<LeadStatusDisplayRow>(`/lead-statuses/${id}`, body)),
};

// ─── Lead Sources config (admin-editable) ────────────────────────────────────
// Phase 1 slice 2 — backed by GET/PATCH /api/v1/lead-sources. Drives the
// Source Channel dropdown on Create Lead and the source label/icon on every
// lead card. Since migration 0020 the source taxonomy is no longer locked
// to a Postgres enum — admins can POST new codes and DELETE non-system
// ones (system rows can only be disabled via is_active=false).

export type LeadSourceRow = {
  id: string;
  code: string;
  label: string;
  icon: string | null;
  sort_order: number;
  is_active: boolean;
  is_system: boolean;
};

export type LeadSourcePatch = {
  label?: string;
  icon?: string | null;
  sort_order?: number;
  is_active?: boolean;
};

export type LeadSourceCreateBody = {
  code: string;
  label: string;
  icon?: string | null;
  sort_order?: number;
  is_active?: boolean;
};

export const LeadSources = {
  list: () => unwrap(api.get<LeadSourceRow[]>('/lead-sources')),
  create: (body: LeadSourceCreateBody) =>
    unwrap(api.post<LeadSourceRow>('/lead-sources', body)),
  update: (id: string, body: LeadSourcePatch) =>
    unwrap(api.patch<LeadSourceRow>(`/lead-sources/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/lead-sources/${id}`),
};

// ─── Lead Sub-Channels — FR-L-06 second-level taxonomy ──────────────────────
// Companion to LeadSources: per-channel catalog of campaign-specific tags
// (LinkedIn / Google Ads / Webinar / Cold Email / …). Feeds the Create-Lead
// combobox suggestions. Backend route: src/routers/lead_sub_channels.py.

export type LeadSubChannelRow = {
  id: string;
  source_channel: string;
  label: string;
  icon: string | null;
  sort_order: number;
  is_active: boolean;
};

export type LeadSubChannelCreateBody = {
  source_channel: string;
  label: string;
  icon?: string | null;
  sort_order?: number;
  is_active?: boolean;
};

export type LeadSubChannelPatch = {
  label?: string;
  icon?: string | null;
  sort_order?: number;
  is_active?: boolean;
};

export const LeadSubChannels = {
  /** Pass `source_channel` to narrow to a single parent channel. */
  list: (params?: { source_channel?: string }) =>
    unwrap(api.get<LeadSubChannelRow[]>('/lead-sub-channels', { params })),
  create: (body: LeadSubChannelCreateBody) =>
    unwrap(api.post<LeadSubChannelRow>('/lead-sub-channels', body)),
  update: (id: string, body: LeadSubChannelPatch) =>
    unwrap(api.patch<LeadSubChannelRow>(`/lead-sub-channels/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/lead-sub-channels/${id}`),
};

// ─── Exports ─────────────────────────────────────────────────────────────────
// Backend: src/routers/exports.py.
//   GET /api/v1/exports/{dataset}.{fmt}
// Two dataset families:
//   * entity lists + revenue-attainment — take the SAME filter params as the
//     list route they mirror, so the file matches the filtered grid exactly;
//   * the canonical reports (pipeline / win_loss / aging / goal_rollup /
//     multi_currency_rollup) — take only base_currency.
// Every response is a blob; save it with `saveBlobResponse` (lib/api/download).

export type ExportFormat = 'csv' | 'xlsx' | 'pdf';

/** Datasets that mirror a filtered list surface. */
export type ExportDataset =
  | 'accounts' | 'contacts' | 'leads' | 'opportunities' | 'revenue-attainment'
  // Talent Solutions requirements (src/routers/exports.py /requirements.{fmt});
  // the route existed and the page used it, only this type had not been told.
  | 'requirements'
  | 'agent-activity'
  // Admin-only, and offered ONLY on the global Audit Log page — never on a
  // record's own history card, where the panel is visible to anyone who can see
  // the record (org-wide for reps) and a download would be a bulk
  // who-did-what extraction surface. Narrow with `entity_id` instead.
  | 'audit'
  // Leadership only (403 with a reason for anyone else): one cut of the
  // company-research ledger, offered on the Following page's Spend tab.
  | 'research-spend';

const blobGet = (path: string, params?: Record<string, unknown>) =>
  api.get<Blob>(path, { params, responseType: 'blob' });

/**
 * Recycle bin — the admin read of soft-deleted business records, plus restore.
 * Backs the promise every delete dialog makes ("recoverable by an admin"),
 * which until now had no surface behind it. Role-gated server-side (manager+)
 * and Iron-Rule-4 scoped by each entity's own read.
 */
// Mirrors RecycleBinService.ENTITIES. `requirements` is Staffing's and is
// empty for a Services actor (and vice versa) — the division filter does
// that server-side, so the panel needs no division branch. `documents` is
// admin-only (below).
export type DeletedEntity =
  'accounts' | 'contacts' | 'leads' | 'opportunities' | 'requirements' | 'documents';

/** Bin tabs that are ADMIN-ONLY, not manager+ like the rest. Mirrors
 *  `ADMIN_ONLY_ENTITIES` in src/services/recycle_bin_service.py: a document
 *  has no region or allow-list of its own to inherit Iron Rule 4 from, so the
 *  tab is restricted to the actor for whom org_id provably IS the whole scope.
 *  The server returns no count for these to anyone else, so the UI follows the
 *  counts rather than re-deciding. */
export const ADMIN_ONLY_DELETED_ENTITIES: readonly DeletedEntity[] = ['documents'];

export type DeletedRecord = {
  id: string;
  entity: DeletedEntity;
  label: string;
  deleted_at: string | null;
  deleted_by: string | null;
  /** Resolved server-side in one query — an admin's first question about a
   *  deleted record is who deleted it, and a raw uuid does not answer it. */
  deleted_by_name: string | null;
  /** Documents only: the record the file hangs off. A filename is not an
   *  identifier — two deals can each have a "SOW.pdf". */
  parent_entity_type?: string;
  parent_label?: string | null;
};

export const RecycleBin = {
  counts: () =>
    unwrap(api.get<{ counts: Record<DeletedEntity, number> }>('/recycle-bin/counts')),
  list: (entity: DeletedEntity, params?: { limit?: number; offset?: number }) =>
    unwrap(api.get<{ entity: DeletedEntity; total: number; items: DeletedRecord[] }>(
      '/recycle-bin', { params: { entity, ...(params ?? {}) } })),
  restore: (entity: DeletedEntity, id: string) =>
    unwrap(api.post<{ status: string }>(`/recycle-bin/${entity}/${id}/restore`, {})),
  /** PERMANENT deletion. Irreversible, admin-only, and refused server-side where
   *  the row still anchors realized revenue or holds child records. */
  purge: (entity: DeletedEntity, id: string) =>
    unwrap(api.delete<{ entity: string; id: string; label: string; permanent: boolean }>(
      `/recycle-bin/${entity}/${id}`)),
};

export const Exports = {
  /** A filtered list / attainment export. `params` are the list route's own
   *  filter params plus an optional `columns` comma-list (FR-B-04). */
  dataset: (dataset: ExportDataset, fmt: ExportFormat, params?: Record<string, unknown>) =>
    blobGet(`/exports/${dataset}.${fmt}`, params),
  /** One of the canonical aggregate reports. */
  report: (reportName: string, fmt: ExportFormat, params?: Record<string, unknown>) =>
    blobGet(`/exports/${reportName}.${fmt}`, params),
};

// ─── Agents ──────────────────────────────────────────────────────────────────
// Backend: agents are individually POSTable (not a registry GET) per src/routers/agents.py.
// /agents/cockpit/* gives settings + telemetry, /agents/decisions/* gives pending decisions.

// Agent calls hit Claude via the backend — each round-trip routinely runs
// 10-60s; web-search-enabled agents (AGT-01) can take up to 90s as Claude
// makes multiple search round-trips. The default 15s API timeout fires
// before the LLM responds, so every agent run gets this longer per-request
// timeout override (axios honors `timeout` in the per-call config).
// Frontend (240s) > backend httpx timeout (180s with tools) so the user
// never sees a frontend abort before the backend has surfaced its own
// error or completed the call.
// Non-LLM endpoints (registry, budget, telemetry, settings toggles) keep
// the default 15s.
const AGENT_LLM_TIMEOUT_MS = 240_000;
const _llmCfg = { timeout: AGENT_LLM_TIMEOUT_MS };

// Agent LLM cost ceiling (GET /agents/budget) — values are decimal strings.
export type AgentBudget = {
  budget_usd?: string;
  remaining_usd?: string;
  spent_usd?: string;
  [k: string]: unknown;
};

// ─── Agent Ops typed shapes (real data only — NO confidence, ever) ───────────
// One agent's effective settings (registry + per-org override), from
// /agents/cockpit/settings.
export type AgentRegistryRow = {
  agent_id: string;
  name: string;
  phase: string;
  description: string;
  enabled: boolean;
  gate_state: 'beta' | 'ga';
  confidence_threshold: number;
  acceptance_rate_threshold: number;
  override_rate_ceiling: number;
  cost_ceiling_per_call_usd: string;
  requires_hitl_by_default: boolean;
  spec_doc: string;
  /** ADR-009: 'operator'/'researcher' = one of the 2 runtime agents (Ask
   *  StaffMind / Analyst); 'capability' = a specialized skill or legacy agent. */
  kind?: 'operator' | 'researcher' | 'capability';
};

// One agent's aggregate telemetry over a window, from /agents/cockpit/telemetry.
// `avg_confidence` exists in the payload but is NEVER rendered (H-3 / F-15).
export type AgentTelemetryRow = {
  agent_id: string;
  window_days: number;
  invocations: number | null;
  acceptance_rate: number | null;
  override_rate: number | null;
  reject_rate: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  total_cost_usd: string;
  by_provider: Record<string, number>;
  error?: string;
};

// One agent run from the Activity feed (/agents/activity). No confidence.
export type AgentActivityItem = {
  id: string;
  agent_id: string;
  agent_name: string;
  triggered_by: string;
  input_summary: string | null;
  hitl_status: 'not_required' | 'pending' | 'approved' | 'rejected' | 'overridden';
  latency_ms: number;
  llm_provider: string;
  llm_cost_usd: string | null;
  model_name: string | null;
  linked_entity_type: string | null;
  linked_entity_id: string | null;
  created_at: string;
};
export type AgentActivityPage = {
  items: AgentActivityItem[];
  total: number;
  window_days: number;
  limit: number;
  offset: number;
};

/** Runs + model cost bucketed over the window (/agents/cockpit/usage-series).
 *  `bucket` is chosen by the SERVER from the window — hourly for a day or two,
 *  daily beyond — and returned so the chart labels its axis from the response
 *  instead of re-deriving the rule. Empty buckets are present as zeros, so the
 *  series is gap-free and a quiet fortnight looks quiet. */
export type AgentUsagePoint = {
  ts: string;
  runs: number;
  cost_usd: string;
};

export type AgentUsageSeries = {
  window_days: number;
  bucket: 'hour' | 'day';
  points: AgentUsagePoint[];
  total_runs: number;
  total_cost_usd: string;
};

export const Agents = {
  // Synthetic registry from the agent endpoints we know exist.
  registry: () => unwrap(api.get<AgentRegistryRow[]>('/agents/cockpit/settings')),
  budget: () => unwrap(api.get<AgentBudget>('/agents/budget')),
  // window_days drives the rolling TimeRangePicker on every Agent Ops page.
  telemetry: (windowDays = 30) =>
    unwrap(api.get<AgentTelemetryRow[]>('/agents/cockpit/telemetry', { params: { window_days: windowDays } })),
  agentTelemetry: (agentId: string, windowDays = 30) =>
    unwrap(api.get<AgentTelemetryRow>(`/agents/cockpit/telemetry/${agentId}`, { params: { window_days: windowDays } })),
  usageSeries: (windowDays = 30) =>
    unwrap(api.get<AgentUsageSeries>('/agents/cockpit/usage-series', { params: { window_days: windowDays } })),
  // Real per-run activity feed (paginated AgentDecision rows).
  activity: (params: { window_days?: number; agent_id?: string; status?: string; limit?: number; offset?: number } = {}) =>
    unwrap(api.get<AgentActivityPage>('/agents/activity', { params })),
  enableAgent: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/cockpit/enable', body)),
  setThresholds: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/cockpit/thresholds', body)),
  gate: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/cockpit/gate', body)),
  enrich: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/enrich', body, _llmCfg)),
  callPrep: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/call-prep', body, _llmCfg)),
  scoreMql: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/score-mql', body, _llmCfg)),
  winlossMining: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/winloss-mining', body, _llmCfg)),
  sentiment: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/sentiment', body, _llmCfg)),
  shortfallBrief: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/shortfall-brief', body, _llmCfg)),
  // Direct-download PDF of the org's latest AGT-14 decision (real file into
  // Downloads — not the browser's print dialog). Save the response with
  // `saveBlobResponse` (lib/api/download — the ONE way this app saves a
  // server-generated file, rule 12).
  shortfallBriefPdf: (fiscalYear: number, quarter: number) =>
    api.get<Blob>('/agents/shortfall-brief/pdf', {
      params: { fiscal_year: fiscalYear, quarter },
      responseType: 'blob',
    }),
  closedLostBrief: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/closed-lost-brief', body, _llmCfg)),
  contractStatus: (body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>('/agents/contract-status', body, _llmCfg)),
};

// ─── Decisions (agent decisions awaiting human approval) ─────────────────────

export const Decisions = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<RemoteRecord>('/agents/decisions/pending', { params })),
  // Most recent decision for an (agent, entity) pair — used by side-panel
  // UIs to auto-load the previous agent run instead of forcing a re-run
  // every time the panel opens. Returns null when no decision exists.
  latest: (agent_id: string, entity_type: string, entity_id: string) =>
    unwrap(api.get<RemoteRecord | null>('/agents/decisions/latest', {
      params: { agent_id, entity_type, entity_id },
    })),
  // Every past run of one agent against one entity, newest first. `latest`
  // answers "what does the agent say now"; this answers "how often did we ask,
  // and what came of it" — a re-enrich replaced the visible result with no
  // record that an earlier run had been declined.
  history: (agent_id: string, entity_type: string, entity_id: string, limit = 10) =>
    unwrap(api.get<RemoteRecord[]>('/agents/decisions/history', {
      params: { agent_id, entity_type, entity_id, limit },
    })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/agents/decisions/${id}`)),
  accept: (id: string) =>
    unwrap(api.post<RemoteRecord>(`/agents/decisions/${id}/approve`, {})),
  override: (id: string, note: string) =>
    unwrap(api.post<RemoteRecord>(`/agents/decisions/${id}/override`, { note })),
  dismiss: (id: string) =>
    unwrap(api.post<RemoteRecord>(`/agents/decisions/${id}/reject`, {})),
};

// ─── Ask StaffMind (MISSION-003) ────────────────────────────────────────────────
// Backend: src/routers/staffmind.py — sessions are strictly personal (self-scoped,
// available to every authenticated user); every factual answer is
// citation-validated server-side; proposed actions execute only through the
// Action Execution Engine on explicit user confirmation (confirm-action).

export type StaffMindSessionRecord = {
  id: string;
  title: string;
  anchors: Record<string, unknown>;
  updated_at: string | null;
};

export type StaffMindProposedAction = {
  action: string;
  args: Record<string, unknown>;
  preview: string;
  agent_decision_id?: string | null;
};

// Honesty trace persisted with each assistant turn. Shape (see
// AskStaffMindService._retrieve): { mode, tools: {tool_name: row_count},
// stripped_citations?: string[], action_note?: string }.
export type StaffMindToolTrace = Record<string, unknown>;

export type StaffMindMessageRecord = {
  id: string;
  session_id: string;
  role: 'user' | 'assistant';
  content: string;
  citations: string[];
  tool_trace: StaffMindToolTrace | null;
  proposed_action: StaffMindProposedAction | null;
  action_intent_id: string | null;
  created_at: string | null;
};

export type StaffMindConfirmResult = {
  intent_id: string;
  // ActionIntent status value, e.g. 'executed' | 'pending_approval' | 'failed'.
  status: string;
  // 'executed', or 'queued_for_approval: <reason>' when the confirming user
  // lacks the authority and the intent honestly went to the approval queue.
  outcome: string;
  result: unknown;
  error: string | null;
};

export const StaffMind = {
  createSession: () =>
    unwrap(api.post<StaffMindSessionRecord>('/ask-staffmind/sessions')),
  listSessions: () =>
    unwrap(api.get<StaffMindSessionRecord[]>('/ask-staffmind/sessions')),
  deleteSession: (sessionId: string) =>
    api.delete(`/ask-staffmind/sessions/${sessionId}`),
  messages: (sessionId: string) =>
    unwrap(api.get<StaffMindMessageRecord[]>(`/ask-staffmind/sessions/${sessionId}/messages`)),
  // A turn runs the full understand → retrieve → compose loop against the
  // LLM, so it inherits the agent long-timeout override (see _llmCfg above).
  send: (sessionId: string, text: string) =>
    unwrap(api.post<StaffMindMessageRecord>(`/ask-staffmind/sessions/${sessionId}/messages`, { text }, _llmCfg)),
  // Confirm executes through the Action Execution Engine; execution itself
  // can take a while, so keep the long timeout here too.
  confirmAction: (messageId: string) =>
    unwrap(api.post<StaffMindConfirmResult>(`/ask-staffmind/messages/${messageId}/confirm-action`, {}, _llmCfg)),
};

// ─── Deal Coach (MISSION-004) ────────────────────────────────────────────────
// Backend: src/routers/deal_coach.py. Reasoning only — an assessment is an L0
// insight (never a mutation). Signals + risks are DETERMINISTIC functions over
// evidence rows (src/services/coach_rules.py); the LLM only narrates them.
// Every risk carries the evidence strings (with the actual numbers) plus a
// complete coaching payload.

export type CoachRiskCoaching = {
  impact: string;
  action: string;
  expected_outcome: string;
  priority: 1 | 2 | 3;
};

export type CoachRisk = {
  code: string;                    // e.g. 'gone_quiet' — machine code; the STABLE contract
  // Human words for `code`, built by `coach_rules.risk_label` — the ONE place
  // a risk code becomes words. Render this; never humanize `code` in the UI.
  label: string;
  severity: 'high' | 'medium';
  evidence: string[];              // human-readable lines carrying the real numbers
  coaching: CoachRiskCoaching;
};

export type CoachAssessment = {
  id: string;
  opportunity_id: string;
  trigger: string;                 // 'on_demand' | event-driven triggers
  signals: Record<string, unknown>;
  risks: CoachRisk[];
  risk_score: number;              // sum of severity weights (high=3, medium=1)
  narrative: string;               // the "director's read" — render as plain text
  evidence_refs: string[];
  assessed_at: string | null;
};

export type CoachWorry = {
  opportunity_id: string;
  opportunity_name: string;
  assessment_id: string;
  risk_score: number;
  tcv_amount: number;
  top_risks: string[];             // risk codes — the machine-readable contract
  top_risk_labels: string[];       // same slice, same order, already in words
  assessed_at: string | null;
};

export const Coach = {
  // Latest assessment for a deal. When none exists yet the backend computes
  // one fresh — that path calls the LLM to narrate, so the GET inherits the
  // agent long-timeout override (same convention as StaffMind.send above).
  assessment: (opportunityId: string) =>
    unwrap(api.get<CoachAssessment>(`/coach/opportunities/${opportunityId}`, _llmCfg)),
  // Fresh reassessment on demand — always recomputes, always LLM-narrated.
  reassess: (opportunityId: string) =>
    unwrap(api.post<CoachAssessment>(`/coach/opportunities/${opportunityId}/assess`, {}, _llmCfg)),
  // Leadership "what should I worry about" ranking (top 5). No LLM call.
  worries: () => unwrap(api.get<CoachWorry[]>('/coach/worries')),
};

// ─── Mission Control (MISSION-007) ───────────────────────────────────────────
// Backend: src/routers/mission_control.py + mission_control_service.py.
// A COMPOSITION layer by law: every block is a specialist's verbatim output
// (Revenue Controller movement/read, Deal Coach worry ranking, the approval
// store, snapshot/integration health). The frontend renders — it NEVER
// computes revenue, risk, or ranking. Leadership-gated: reps get 403 with a
// message pointing them to Today.

export type MissionMode = 'executive' | 'manager' | 'revops';

// Deals that entered/left the open book between snapshots (weighted figures
// are the Revenue Controller's own numbers, verbatim).
export type MissionMovementDeal = {
  id: string;
  name: string;
  weighted: number;
};

export type MissionMovementResized = {
  id: string;
  name: string;
  delta: number;
};

// baseline=false means fewer than two snapshots exist — the block renders
// the honest note instead of an empty chart (movement needs two photos).
export type MissionMovement = {
  baseline: boolean;
  note?: string;
  won_delta?: number;
  pipeline_delta?: number;
  entered_pipeline?: MissionMovementDeal[];
  left_pipeline?: MissionMovementDeal[];
  resized?: MissionMovementResized[];
  from?: string;
  to?: string;
  evidence_refs?: string[];
};

// Portfolio insight — same coaching payload shape as CoachRisk (the two
// employees share the insight anatomy: code + severity + evidence + coaching).
export type ControllerInsight = {
  code: string;                    // e.g. 'coverage_below_floor' — humanize in UI
  severity: 'high' | 'medium';
  evidence: string[];              // human-readable lines carrying the real figures
  coaching: CoachRiskCoaching;
};

export type ControllerRead = {
  id: string;
  narrative: string;               // render as plain text (whitespace-pre-wrap)
  insights: ControllerInsight[];
  evidence_refs: string[];
  reviewed_at: string | null;
  fiscal_year: number;
};

export type MissionCoachWorry = {
  opportunity_id: string;
  opportunity_name: string;
  assessment_id: string;
  risk_score: number;
  tcv_amount?: number | null;
  top_risks: string[];             // risk codes — the machine-readable contract
  top_risk_labels: string[];       // same slice, same order, already in words
  assessed_at?: string | null;
};

export type MissionApprovalBottleneck = {
  id: string;
  request_type: string;
  past_sla: boolean;
  sla_due_at: string | null;
  why_it_matters: string;
  subject: { type: string | null; id: string | null };
  evidence_refs: string[];
};

export type MissionDiscussItem = {
  label: string;
  detail: string;
  evidence_refs: string[];
};

export type MissionWeakAssumption = {
  code: string;
  evidence: string[];
  action: string | null;
};

export type ForecastCallBrief = {
  available: boolean;
  movement_note?: string | null;
  discuss: MissionDiscussItem[];
  weak_assumptions: MissionWeakAssumption[];
  agenda: string[];
  evidence_refs: string[];
};

export type MissionMachineHealth = {
  latest_snapshot_at: string | null;
  integrations: {
    name: string;
    circuit_state: string;         // 'closed' | 'open' | 'half_open'
    last_failure_at: string | null;
  }[];
  absent_honestly: string[];       // feeds that don't exist yet — rendered as-is
};

export type MissionControlResponse = {
  mode: MissionMode;
  as_of: string;
  blocks: {
    movement: MissionMovement;
    controller_read: ControllerRead | null;
    top_risks: {
      coach_worries: MissionCoachWorry[];        // the Coach's own ranking, verbatim
      controller_insights: ControllerInsight[];  // the Controller's own order, verbatim
    };
    approval_bottlenecks: MissionApprovalBottleneck[];
    forecast_call_brief: ForecastCallBrief;
    staffmind_prompts: string[];
    scenario_bands?: { available: false; note: string };  // executive mode only
    machine_health?: MissionMachineHealth;                // revops mode only
  };
};

export const MissionControl = {
  // When no revenue review exists yet, the GET computes one lazily — that
  // path calls the LLM to narrate, so it inherits the agent long-timeout
  // override (same convention as Coach.assessment above).
  briefing: () =>
    unwrap(api.get<MissionControlResponse>('/mission-control', _llmCfg)),
};

// ─── Goals / Targets / Forecast ─────────────────────────────────────────────

export const Goals = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/goals', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/goals/${id}`)),
  rollup: (id: string) => unwrap(api.get<RemoteRecord>(`/goals/${id}/rollup`)),
  // GoalCreate is { account_id, name, target_currency, fiscal_year, target_tcv? }.
  create: (body: {
    account_id: string;
    name: string;
    target_currency: string;
    fiscal_year: number;
    target_tcv?: number | null;
  }) => unwrap(api.post<RemoteRecord>('/goals', body)),
  // GoalUpdate — all fields optional (PATCH leaves omitted fields
  // untouched); clear_target_tcv explicitly clears the target (omitting
  // target_tcv means "leave it alone", not "clear it").
  update: (id: string, body: {
    name?: string;
    target_currency?: string;
    fiscal_year?: number;
    target_tcv?: number | null;
    clear_target_tcv?: boolean;
  }) => unwrap(api.patch<RemoteRecord>(`/goals/${id}`, body)),
};

export const Forecast = {
  targets: () => unwrap(api.get<RemoteRecord[]>('/targets')),
  // Backend requires fiscal_year + quarter as query params (src/routers/forecast.py).
  // `region_id` takes a uuid or the literal "unassigned" (deals with no
  // region), the same vocabulary the cockpit and /opportunities speak.
  quarterly: (fiscal_year: number, quarter: number, region_id?: string) =>
    unwrap(api.get<RemoteRecord>('/forecast/quarterly-report', {
      params: { fiscal_year, quarter, ...(region_id ? { region_id } : {}) },
    })),
  recompute: () => unwrap(api.post<RemoteRecord>('/forecast/recompute', {})),
};

// FR-T-01 + FR-T-02 — GtmTarget CRUD. Powers the "Set Targets" dialog and
// the Targets management grid on /book-of-business. Backend route:
// src/routers/forecast.py — GET/POST/PATCH/DELETE /targets.
//
// Phase 2 dimensions: `quarter` (1..4, or null/omitted = annual) and
// `region_id` (target a whole region directly, not inherited from the
// salesperson's region).
export type TargetUpsertBody = {
  fiscal_year: number;
  quarter?: number | null;
  service_offering_id: string;
  salesperson_user_id?: string | null;
  region_id?: string | null;
  target_amount: number;
  currency: string;
  version?: number;
  version_label?: string | null;
};

// Optional dimension filters for the management grid.
export type TargetListParams = {
  fiscal_year?: number;
  quarter?: number;
  salesperson_user_id?: string;
  service_offering_id?: string;
  region_id?: string;
};

export const Targets = {
  list: (params?: number | TargetListParams) => {
    // Back-compat: existing callers pass a bare fiscal_year number.
    const query: TargetListParams | undefined =
      typeof params === 'number' ? { fiscal_year: params } : params;
    return unwrap(
      api.get<RemoteRecord[]>('/targets', {
        params: query && Object.keys(query).length ? query : undefined,
      }),
    );
  },
  upsert: (body: TargetUpsertBody) =>
    unwrap(api.post<RemoteRecord>('/targets', body)),
  // Plan Grid — set many reps'/regions' targets in one transactional save.
  bulkUpsert: (targets: TargetUpsertBody[]) =>
    unwrap(api.post<{ upserted: number }>('/targets/bulk', { targets })),
  // Phase 1 management grid — in-place edit of a single target's amount +
  // label. Same down-size approval gate as re-plan (server-enforced).
  update: (target_id: string, target_amount: number, version_label?: string) =>
    unwrap(
      api.patch<RemoteRecord>(`/targets/${target_id}`, {
        target_amount,
        version_label: version_label || null,
      }),
    ),
  // Phase 1 management grid — hard-delete a single target row. Role-gated.
  remove: (target_id: string) => unwrap(api.delete<void>(`/targets/${target_id}`)),
  // FR-T-11 — clone every prior-FY GTM target into the new FY as the
  // starting point for the next year's plan. Idempotent; returns the
  // number of rows cloned. Role-gated server-side.
  cloneFromPriorFiscal: (
    prior_fiscal_year: number,
    new_fiscal_year: number,
    version_label?: string,
  ) =>
    unwrap(
      api.post<{ cloned_count: number }>('/targets/clone-from-prior-fiscal', {
        prior_fiscal_year,
        new_fiscal_year,
        version_label: version_label || null,
      }),
    ),
  // FR-T-10 — re-plan an existing target as a new version row. Prior
  // versions are preserved; the cockpit's latest-version dedup surfaces
  // the new one going forward. Role-gated server-side.
  createNewVersion: (
    target_id: string,
    new_amount: number,
    version_label?: string,
  ) =>
    unwrap(
      api.post<RemoteRecord>(`/targets/${target_id}/new-version`, {
        new_amount,
        version_label: version_label || null,
      }),
    ),
};

// ─── Users (read-only directory) ─────────────────────────────────────────────
// The auth router exposes GET /api/v1/auth/me; there isn't a dedicated user
// directory endpoint yet. For now the Users wrapper re-uses the leaderboard
// payload as a name source (see /reports/leaderboard). The wrapper is left
// here for forward-compat — once a real GET /api/v1/users lands, swap the
// fetch URL and consumers don't change.

// User directory item — matches src/schemas/users.py::UserDirectoryItem.
export type UserDirectoryItem = {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  full_name: string;
  role: string;            // backend enum value, e.g. 'sales_rep' | 'pre_sales'
  region_id: string;
  is_active: boolean;
  // 'approved' | 'pending' | 'rejected'. Separate from is_active on purpose:
  // a directory-provisioned user is ACTIVE (they hold a session, so they can
  // be told they have no role) and NOT approved. Reading is_active as
  // "approved" is what put a pending person in the System Users list looking
  // like a working account.
  approval_status?: string;
  /** PER-USER DATA ACCESS. `'organization' | 'own'`. */
  data_scope?: string;
  /** How many regions this user is limited to. 0 means EVERY region, not
   *  none — render it in words, never as the number 0. */
  access_region_count?: number;
  /** 'services' | 'staffing' — lib/division.ts. */
  division?: string;
  /** AE ramp (0113): tenure and cohort are derived from the hire date;
   *  reports-to is the scorecard's "My team". */
  hire_date?: string | null;
  reports_to_user_id?: string | null;
};

// Fuller user shape returned by GET /users/{id} and POST/PATCH /users.
// Matches src/schemas/users.py::UserDetail.
export type UserDetail = UserDirectoryItem & {
  is_locked: boolean;
  is_restricted_partner: boolean;
  // What the person ASKED to be, and why. Null = never asked, which the
  // approval queue renders as "Not specified" rather than falling back to
  // `role` — for a directory sign-in that is a placeholder the app chose.
  requested_role?: string | null;
  requested_role_note?: string | null;
  /** PER-USER DATA ACCESS. `'organization' | 'own'`. */
  data_scope?: string;
  /** Regions this user may access. EMPTY means every region. */
  access_region_ids?: string[];
};

// POST /users body — matches src/schemas/users.py::UserCreate.
export type UserCreateBody = {
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  region_id: string;
  is_restricted_partner?: boolean;
  /** PER-USER DATA ACCESS. Always send both when the form offers them: an
   *  EMPTY `access_region_ids` is how a restriction is removed, so omitting
   *  it means "leave alone" and makes the restriction unclearable. */
  data_scope?: string;
  access_region_ids?: string[];
  division?: string;
  /** AE ramp (0113) — Talent Solutions only. */
  hire_date?: string | null;
  reports_to_user_id?: string | null;
  // Profile fields — mirror the public Register form so the admin
  // "Add User" dialog can capture the same shape.
  username?: string;
  mobile_number?: string;
  department?: string;
  job_title?: string;
  work_location?: string;
  // Optional initial password. If both fields are empty, the server creates
  // the user without a password_hash; user must then use Forgot-Password
  // (or SSO) to set one before signing in.
  password?: string;
  confirm_password?: string;
};

// PATCH /users/{id} body — matches src/schemas/users.py::UserUpdate.
// All fields optional; only present fields are changed.
export type UserUpdateBody = {
  first_name?: string;
  last_name?: string;
  // The SIGN-IN address. Editable by admins since 2026-08-17 (it was previously
  // immutable server-side). Omit to leave alone; an empty string is rejected by
  // EmailStr rather than clearing the column.
  email?: string;
  role?: string;
  region_id?: string;
  is_active?: boolean;
  is_locked?: boolean;
  is_restricted_partner?: boolean;
  /** PER-USER DATA ACCESS. Always send both when the form offers them: an
   *  EMPTY `access_region_ids` is how a restriction is removed, so omitting
   *  it means "leave alone" and makes the restriction unclearable. */
  data_scope?: string;
  access_region_ids?: string[];
  division?: string;
  /** AE ramp (0113). Unlike the fields above, an explicit null CLEARS these;
   *  leave the key out to leave them alone. */
  hire_date?: string | null;
  reports_to_user_id?: string | null;
  mobile_number?: string;
  department?: string;
  job_title?: string;
  work_location?: string;
  // Admin-initiated password reset. Both empty → password unchanged.
  password?: string;
  confirm_password?: string;
};

// V&R § 3.2 SC #9 — salesperson hand-off. Body for POST /users/{id}/handoff.
export type HandoffBody = {
  to_user_id: string;
  include_open_leads: boolean;
  include_open_opps: boolean;
  include_accounts: boolean;
};

export type HandoffResponse = {
  accounts_transferred: number;
  opportunities_transferred: number;
  leads_transferred: number;
};

export const Users = {
  // Sources names from the leaderboard endpoint. Pass-2 FIX B5 — used by
  // Forecasting to resolve `owner_user_id → "First Last"`. Kept on the
  // legacy /reports/leaderboard route to avoid disturbing existing callers.
  list: async () => {
    const r = (await unwrap(api.get<RemoteRecord>('/reports/leaderboard'))) as {
      leaderboard?: Array<{ id: string; name: string; region: string | null }>;
    };
    return r.leaderboard ?? [];
  },
  // V&R Closure #2 — directory list (sales_manager+ gated). Accepts either a
  // role string (legacy: `directory('sales_rep')`) or an options object
  // (`directory({ role, include_inactive, include_restricted })`). Admins
  // managing users via Settings → Users can pass include_inactive /
  // include_restricted to see the full roster.
  // `suppressErrorToast` — for a best-effort caller (e.g. an Owner-filter
  // facet) that already treats a 403 as an anticipated, gracefully-degraded
  // outcome (lower-privileged roles are correctly denied the full
  // directory) and doesn't want the global "Permission denied" toast on
  // top of its own silent fallback. Leave unset for anywhere a 403 here
  // really is worth surfacing (e.g. Settings → Users, Sales Pairings).
  directory: (
    arg?: string | { role?: string; include_inactive?: boolean; include_restricted?: boolean },
    opts?: { suppressErrorToast?: boolean },
  ) => {
    const params = typeof arg === 'string' ? { role: arg } : arg;
    const config: RequestOptions = { params, suppressErrorToast: opts?.suppressErrorToast };
    return unwrap(
      api.get<UserDirectoryItem[]>('/users', config),
    );
  },
  // Settings → Users admin tab. Role-gated server-side to org_admin / super_admin.
  get: (id: string) => unwrap(api.get<UserDetail>(`/users/${id}`)),
  create: (body: UserCreateBody) => unwrap(api.post<UserDetail>('/users', body)),
  update: (id: string, body: UserUpdateBody) =>
    unwrap(api.patch<UserDetail>(`/users/${id}`, body)),
  deactivate: (id: string) => unwrap(api.delete<UserDetail>(`/users/${id}`)),
  // Pending-approval queue (self-serve registrations). Role-gated to
  // org_admin / super_admin server-side; the Settings → Users tab uses
  // this to render the Pending Approvals sub-tab.
  pending: () => unwrap(api.get<UserDetail[]>('/users/pending')),
  approve: (id: string, body: { notes?: string; role?: string; region_id?: string }) =>
    unwrap(api.post<UserDetail>(`/users/${id}/approve`, body)),
  reject: (id: string, body: { notes?: string }) =>
    unwrap(api.post<UserDetail>(`/users/${id}/reject`, body)),
  // V&R § 3.2 SC #9 — bulk-reassign every owned account, open opp,
  // and open lead from `fromId` to `body.to_user_id`. Audit-logged
  // per entity. Role-gated server-side.
  handoff: (fromId: string, body: HandoffBody) =>
    unwrap(api.post<HandoffResponse>(`/users/${fromId}/handoff`, body)),
};

// ─── Sales+Pre-Sales pairings (V&R Closure #2 — FR-T-03) ────────────────────
// Backend: src/routers/sales_pairings.py.

export type SalesPairingResponse = {
  id: string;
  sales_user_id: string;
  pre_sales_user_id: string;
  service_offering_id: string;
  is_active: boolean;
  sales_user_name: string | null;
  pre_sales_user_name: string | null;
  service_offering_name: string | null;
};

export type SalesPairingCreateBody = {
  sales_user_id: string;
  pre_sales_user_id: string;
  service_offering_id: string;
};

export const SalesPairings = {
  list: () => unwrap(api.get<SalesPairingResponse[]>('/sales-pairings')),
  create: (body: SalesPairingCreateBody) =>
    unwrap(api.post<SalesPairingResponse>('/sales-pairings', body)),
  deactivate: (id: string) =>
    unwrap(api.patch<SalesPairingResponse>(`/sales-pairings/${id}/deactivate`, {})),
};

// ─── Admin BoB CSV upload (V&R FR-T-04 operational) ─────────────────────────
// Manual fallback for the Delivery PMO BoB snapshot feed. Multipart upload.

export type BobCsvUploadError = {
  row: number;
  message: string;
};

export type BobCsvUploadResponse = {
  rows_processed: number;
  rows_inserted: number;
  rows_updated: number;
  errors: BobCsvUploadError[];
};

export const AdminBob = {
  // Multipart form: file + source_reference. Browser sets the right
  // Content-Type with boundary; we override the default 'application/json'.
  uploadCsv: (file: File, sourceReference: string) => {
    const form = new FormData();
    form.append('file', file);
    form.append('source_reference', sourceReference);
    return unwrap(
      api.post<BobCsvUploadResponse>('/admin/bob/upload-csv', form, {
        headers: { 'Content-Type': 'multipart/form-data' },
      }),
    );
  },
};

// ─── Opportunity Workspace (MVP-2 — AI Opportunity Intelligence) ─────────────
// Backend: src/routers/opportunity_workspace.py + opportunity_workspace_service.py.
// ONE read returns the living, AI-managed view of a deal. COMPOSITION only —
// nothing here is a client-side heuristic. The explained Health score, the
// Readiness rungs, the buying-committee analysis, the relationship signals, and
// the Next Best Action are all computed by the pure backend rules
// (src/services/opportunity_intelligence_rules.py) over the Deal Coach's
// signals (one reasoning brain — risk is never re-derived on the client).
//
// Every AI-labeled element on the Deal Workspace draws from THIS payload; the
// old client-side deal-health heuristics (DealDetail / Pipeline) are deleted —
// the backend is the single source of the health number now.

// A single explained health factor — the score is the exact SUM of these, so
// there is never a bare number without evidence (005 §: explained score).
export type WorkspaceHealthFactor = {
  label: string;
  points: number;
  evidence: string;
};

// The scoring model behind the score — the same constants the backend sums,
// surfaced so the "How is this scored?" explainer can never drift from the maths.
export type WorkspaceHealthRubric = {
  baseline: number;
  risk_point_cost: number;
  credits: { label: string; points: string; when: string }[];
  bands: { band: 'healthy' | 'watch' | 'at_risk'; min: number; label: string }[];
};

export type WorkspaceHealth = {
  score: number;                         // 0-100
  band: 'healthy' | 'watch' | 'at_risk';
  factors: WorkspaceHealthFactor[];
  rubric?: WorkspaceHealthRubric;        // optional — older payloads omit it
};

// One readiness rung (proposal / negotiation / contract_request / closed_won).
export type WorkspaceReadinessRung = {
  ready: boolean;
  reasons: string[];
  blockers: string[];
};

export type WorkspaceReadiness = {
  proposal: WorkspaceReadinessRung;
  negotiation: WorkspaceReadinessRung;
  contract_request: WorkspaceReadinessRung;
  closed_won: WorkspaceReadinessRung;
};

export type WorkspaceCommitteeMember = {
  contact_id: string;
  name: string;
  title: string | null;
  is_primary: boolean;
  is_decision_maker: boolean;
  is_influencer: boolean;
  last_touch_days: number | null;
  engagement: 'engaged' | 'cold';
};

// A relationship / committee risk — code + human evidence + a concrete action.
export type WorkspaceRelationshipSignal = {
  code: string;
  evidence: string;
  action: string;
};

export type WorkspaceBuyingCommittee = {
  members: WorkspaceCommitteeMember[];
  engaged_count: number;
  single_threaded: boolean;
  personas_present: {
    primary: boolean;
    decision_maker: boolean;
    influencer: boolean;
  };
  personas_missing: string[];
  silent_stakeholders: WorkspaceCommitteeMember[];
  // Personas the schema cannot persist yet (RD §C.4 unbuilt) — surfaced as an
  // honest absence, never faked (e.g. ['champion','blocker','economic_buyer']).
  not_tracked: string[];
  risks: WorkspaceRelationshipSignal[];
  note: string;
};

export type WorkspaceNextBestAction = {
  action: string;
  why: string;
  evidence: string[];
  // Which brain produced it: the Deal Coach's top risk, the readiness ladder,
  // or a plain cadence nudge. Renders as the source pill.
  source: 'deal_coach' | 'readiness' | 'cadence';
};

export type WorkspaceRecommendations = {
  next_best_action: WorkspaceNextBestAction;
  // The Deal Coach's risks, relayed verbatim (same shape as CoachRisk).
  risks: CoachRisk[];
  coach_narrative: string | null;
};

export type WorkspaceMeetingMemory = {
  cite: string;
  date: string;
  summary: string;
  key_decisions: unknown;
  risks: unknown;
};

export type WorkspaceKnowledgeTag = {
  cite: string;
  type: string;
  content: string;
};

export type WorkspaceMemory = {
  meetings: WorkspaceMeetingMemory[];
  knowledge_tags: WorkspaceKnowledgeTag[];
  notes: string | null;
  competitor_intel: string | null;
  closed_won_reasons: string[];
  closed_lost_reason: string | null;
  coach_read: string | null;
};

// One event on the ONE living timeline. Merged from activities, proposal
// versions, AI decisions/approvals/contract events, and risk assessments.
export type WorkspaceTimelineEvent = {
  ts: string;
  kind: string;   // meeting | email | proposal | ai_action | risk_assessment | milestone | <activity_type>
  title: string;
  ref: { type: string; id: string };
  source: string; // seller | scribe | platform | deal_coach | action_engine | <agent id>
};

export type OpportunityWorkspaceRecord = {
  opportunity: {
    id: string;
    short_id: string | null;
    name: string;
    stage: string;
    close_outcome: string | null;
    tcv_amount: string | null;
    tcv_currency: string | null;
    contract_status: string | null;
  };
  health: WorkspaceHealth;
  readiness: WorkspaceReadiness;
  buying_committee: WorkspaceBuyingCommittee;
  relationship_intelligence: WorkspaceRelationshipSignal[];
  recommendations: WorkspaceRecommendations;
  memory: WorkspaceMemory;
  timeline: WorkspaceTimelineEvent[];
};

export const OpportunityWorkspace = {
  // The composed workspace read. When the deal has never been coached the
  // backend seeds one assessment inline (an LLM narration), so this GET can be
  // slow — it inherits the agent long-timeout override (same convention as
  // Coach.assessment / MissionControl.briefing above).
  get: (opportunityId: string) =>
    unwrap(api.get<OpportunityWorkspaceRecord>(
      `/opportunities/${opportunityId}/workspace`, _llmCfg,
    )),
};

// ─── Customer Workspace (MVP-4 — the living customer operating system) ────────
// Backend: src/routers/customer_workspace.py + customer_workspace_service.py.
// ONE read returns the account-level, AI-composed view of an ACTIVE customer:
// contract status, onboarding, open commitments, explained health, renewal
// readiness, expansion signals, deal-coach risks, next best action, memory,
// and the one living timeline. COMPOSITION only (mirrors Opportunity Workspace
// / Mission Control): nothing here is a client-side heuristic. Health is the
// backend-computed EXPLAINED score (the exact sum of its factors); renewal is
// NEVER a probability — status 'unknown' means no executed-contract dates have
// synced from CLM yet, rendered as an honest absence. Read-only; Iron-Rule-4
// scoped by account visibility (the GET 404s for out-of-region accounts).

// One explained customer-health factor — the score is the exact SUM of these,
// so the number is never bare (same rule as the MVP-2 Opportunity health).
export type CustomerHealthFactor = {
  label: string;
  points: number;
  evidence: string;
};

export type CustomerHealth = {
  score: number;                         // 0-100
  band: 'healthy' | 'watch' | 'at_risk';
  factors: CustomerHealthFactor[];
  rubric?: HealthRubricRow[];
  max_score?: number;
};

export type CustomerContractStatus = {
  status: string | null;                 // null ⇒ no won contract yet (honest absence)
  contract_id?: string | null;
  contract_number?: string | null;
  value?: string | null;
  currency?: string | null;
  effective_date?: string | null;
  expiration_date?: string | null;
  renewal_date?: string | null;
  days_to_renewal?: number | null;
  days_to_expiration?: number | null;
  opportunity_id?: string | null;
  note?: string;
};

// Renewal readiness — never a probability. status 'unknown' ⇒ no executed
// contract dates synced from CLM yet (render the honest empty state).
export type CustomerRenewal = {
  status: 'unknown' | 'in_window' | 'not_due';
  in_window: boolean;
  ready: boolean;
  days_to_renewal?: number | null;
  reasons: string[];
  blockers: string[];
  risks: string[];
};

export type CustomerExpansionSignal = {
  code: string;                          // active_expansion_pipeline | whitespace | new_stakeholders
  evidence: string;
  action: string;
};

// A customer risk, relayed verbatim from the Deal Coach (never re-derived).
export type CustomerRisk = {
  opportunity: string;
  code: string | null;
  severity: string | null;
  evidence: string | null;
  action: string | null;
  evidence_refs: string[];
};

export type CustomerCommitment = {
  id: string;
  description: string;
  due_date: string | null;
  overdue: boolean;
  evidence_refs: string[];
};

export type CustomerOnboarding = {
  handoff_created: boolean;
  handoff_status: string | null;
  handoff_summary: string | null;
  open_commitments: number;
  overdue_commitments: number;
  evidence_refs: string[];
};

export type CustomerNextBestAction = {
  action: string;
  why: string;
  evidence: string;
  source: string;                        // renders as the source pill
};

export type CustomerMeetingMemory = {
  cite: string;
  date: string;
  summary: string;
  key_decisions: unknown;
};

export type CustomerKnowledgeTag = {
  cite: string;
  type: string;
  content: string;
};

export type CustomerMemory = {
  meetings: CustomerMeetingMemory[];
  knowledge_tags: CustomerKnowledgeTag[];
  industry: string | null;
  note: string;
};

// One event on the ONE living customer timeline (activities + milestones),
// newest-first; every event carries a clickable ref.
export type CustomerTimelineEvent = {
  ts: string;
  kind: string;   // meeting | email | call | note | milestone | <activity_type>
  title: string;
  ref: { type: string; id: string };
  source: string; // seller | scribe | platform | <agent id>
};

export type CustomerRelationship = {
  contact_id: string;
  name: string;
  is_decision_maker: boolean;
  last_touch_days: number | null;
  engagement: 'engaged' | 'cold';
};

export type CustomerWorkspaceRecord = {
  customer: {
    id: string;
    name: string;
    account_status: string;
    industry: string | null;
  };
  contract_status: CustomerContractStatus;
  onboarding: CustomerOnboarding;
  open_commitments: CustomerCommitment[];
  health: CustomerHealth;
  renewal: CustomerRenewal;
  expansion: CustomerExpansionSignal[];
  risks: CustomerRisk[];
  recommendations: { next_best_action: CustomerNextBestAction; risks: CustomerRisk[] };
  memory: CustomerMemory;
  timeline: CustomerTimelineEvent[];
  relationships: CustomerRelationship[];
};

export const CustomerWorkspace = {
  // The composed customer workspace read. Reuses the Deal Coach's latest
  // assessments per open opp (no LLM call inline), so this is a plain read —
  // no long-timeout override needed (unlike OpportunityWorkspace.get).
  get: (accountId: string) =>
    unwrap(api.get<CustomerWorkspaceRecord>(`/customer-workspace/${accountId}`)),
  memory: (accountId: string) =>
    unwrap(api.get<CustomerMemory>(`/customer-workspace/${accountId}/memory`)),
};

// ─── Meetings — manual capture (the human door into the Scribe) ──────────────

export const Meetings = {
  /** Paste real meeting notes → the Scribe runs the same pipeline as an
   *  autonomous Teams meeting (summary, commitments, follow-up draft, Coach
   *  reassessment). 202 Accepted; results land shortly and notify the owner. */
  capture: (body: {
    transcript_text: string;
    title?: string;
    participants?: { name?: string; email?: string }[];
    occurred_at?: string;
    opportunity_id?: string;
    consent_attested: boolean;
  }) =>
    unwrap(
      api.post<{
        transcript_id: string;
        status: string;
        anchored_opportunity_id?: string | null;
      }>('/meetings/capture', body),
    ),
};

// ─── Org settings ────────────────────────────────────────────────────────────

// Mirrors src/schemas/org_settings.py::OrgSettingsRead exactly.
export type OrgSettingsRow = {
  dedup_auto_merge_threshold: number;
  dedup_suggest_threshold: number;
  down_size_approval_threshold: number;
  fiscal_year_start_month: number;
  /** Company research for the whole org; every research surface is hidden while off. */
  research_enabled: boolean;
  /** Research about people (read only while `research_enabled`). */
  person_research_enabled: boolean;
  research_budget_usd_month: number;
  research_subject_cap_usd_month: number;
  /** The switch as it applies to the CALLER: on, and their division is one
   *  research is open to (Talent Solutions first). Every research SURFACE reads
   *  this; only Settings reads and edits `research_enabled`. */
  research_available: boolean;
};

// Mirrors src/schemas/org_settings.py::OrgSettingsSchemaResponse.
export type OrgSettingsSchema = {
  items: {
    key: string;
    default: unknown;
    min: unknown;
    max: unknown;
    type: string;
    description: string;
  }[];
};

export const OrgSettings = {
  get: () => unwrap(api.get<OrgSettingsRow>('/org/settings')),
  patch: (body: Partial<OrgSettingsRow>) =>
    unwrap(api.patch<OrgSettingsRow>('/org/settings', body)),
  schema: () => unwrap(api.get<OrgSettingsSchema>('/org/settings/schema')),
};

// ─── Company research: the brief ─────────────────────────────────────────────
// Mirrors src/services/research_brief_service.py::brief() one to one. Every
// route 404s while the org's `research_enabled` switch is off, and the record's
// own service gates the brief (cross-org / cross-region is a 404).

export type BriefKind = 'accounts' | 'leads' | 'contacts';

/** A source: where a fact or item came from, and the sentence it came from. */
export type ResearchSource = {
  title: string;
  url: string;
  quote: string;
  published_at: string | null;
  service?: string;
  /** What `published_at` means: the page's publication date, or (`read`) the
   *  day the page was read because it states no date of its own — shown "as of".
   *  A news item is always `published`. */
  date_basis?: ResearchDateBasis;
};

export type ResearchDateBasis = 'published' | 'read';

/** One At-a-glance slot (four on an account's brief, five on others). */
export type BriefSlot = {
  key: string;
  label: string;
  value: string | null;
  source: ResearchSource | null;
  likely: boolean;
  new: boolean;
  /** "Looked for, not found: …" — null when nothing has been looked for yet. */
  looked_for: string | null;
};

/** A figure under the company's name on an account's brief (industry, staff,
 *  revenue), each with its own source. Empty on other briefs. */
export type BriefKeyFigure = {
  field: string;
  label: string;
  /** As the page words it ("ARR surpassed $500 million as of May 2026"). */
  value: string;
  /** The number behind it (decimals may arrive as strings), for a short display. */
  value_number: number | string | null;
  currency: string | null;
  source: ResearchSource;
};

/** What the account page shows of its brief (`GET …/brief/accounts/{id}/glance`). */
/** Whether an account is followed by hand, or watched by the 6-hourly news watch
 *  (open requirement / lead / opportunity). An account that is neither is ABSENT
 *  from `AccountResearchStatusMap`, not present as "none". */
export type AccountResearchStatus = {
  state: 'followed' | 'watched';
  reason: 'followed' | 'open_requirement' | 'open_lead' | 'open_opportunity';
  followed_by: string | null;
  followed_at: string | null;
};
export type AccountResearchStatusMap = Record<string, AccountResearchStatus>;

export type AccountGlance = {
  researched: boolean;
  what_they_do: { value: string; source: ResearchSource } | null;
  key_figures: BriefKeyFigure[];
};

/** A researched value. Decimals arrive as JSON numbers (or strings). */
export type BriefFact = {
  /** The stored fact's id — what Use this sends back. */
  id: string | null;
  field: string;
  value: string;
  value_number: number | string | null;
  source: ResearchSource;
  run_id: string | null;
};

/** One About-the-company row: the record's value above the research. */
export type BriefRow = {
  field: string;
  label: string;
  record_value: string | null;
  record_by: string | null;
  research: BriefFact | null;
  same: boolean;
  use_this: boolean;
};

export type BriefItem = {
  id: string;
  headline: string;
  summary: string;
  kind: string;
  tone: 'good' | 'watch' | 'mixed' | string;
  material: boolean;
  source: ResearchSource;
  source_count: number;
  company_confirmed: boolean;
  found_at: string;
  /** The company the item is about when it is not the brief's own (competitors). */
  subject_name: string | null;
  /** "one source, unconfirmed" for a rumour on one source; null otherwise. */
  confirmation_label: string | null;
};

/** "found by Researcher · via … · when · n sources · spend". `spend` is null
 *  for anyone outside leadership — the server decides, the page renders it. */
export type ResearchedLine = {
  /** The done run whose results the line describes (not a newer queued one). */
  run_id: string;
  found_by: string;
  via: string[];
  when: { trigger: string; at: string | null };
  sources: number;
  spend: {
    total: number | string;
    by_service: Record<string, number | string>;
    counts_toward: string;
  } | null;
};

export type BriefCompetitor = {
  subject_id: string;
  name: string;
  snapshot: string | null;
  source: ResearchSource | null;
  latest: BriefItem[];
};

export type BriefPerson = {
  contact_id: string;
  name: string;
  title: string | null;
  relationship: HealthBand | string;
  last_contact: string | null;
};

/** A leader research names who is not among the account's contacts (Add as a contact). */
export type BriefPersonFound = {
  name: string;
  title: string | null;
  source: ResearchSource;
  run_id: string | null;
};

/** A researched value on the prospect card: the value, its source, its run. */
export type ProspectPart = { value: string; source: ResearchSource; run_id: string | null };

/** One Before-this entry: a past role or an education, with its fact's source. */
export type ProspectTimelineEntry = {
  kind: 'career' | 'education' | string;
  title: string | null;
  org: string | null;
  from: string | number | null;
  to: string | number | null;
  source: ResearchSource;
  run_id: string | null;
};

/** About the prospect (research_rules.prospect_card). A row with nothing in it
 *  is an ABSENT key — never a placeholder, never a row for an unwired source. */
export type AboutProspect = {
  role?: ProspectPart & { role_since?: ProspectPart; reports_to?: ProspectPart };
  before_this?: ProspectTimelineEntry[];
  talks_about?: { chips?: string[]; source?: ResearchSource; latest?: BriefItem };
  posts?: BriefItem[];
  /** Always Likely; `rests_on` are item fingerprints, named by `rests_on_headlines`. */
  reason?: { text: string; likely: true; rests_on: string[]; rests_on_headlines: string[] };
  in_common?: { customers: { account_id: string; name: string }[] };
  contact_so_far?: {
    count: number;
    last: { id: string; type: string; subject: string | null; occurred_at: string | null }[];
  };
};

export type BriefRunStatus = 'queued' | 'running' | 'done' | 'failed' | 'capped' | 'ambiguous' | 'skipped';

type BriefRun = {
  id: string;
  status: BriefRunStatus | string;
  trigger: string;
  finished_at: string | null;
  note: string | null;
};

export type BriefOut = {
  kind: BriefKind;
  record: {
    id: string;
    name: string;
    status: string | null;
    owner: string | null;
    company?: string | null;
    /** The account whose record the About-the-company rows show (the record
     *  itself for an account; a contact's or an account-lead's account; null
     *  for a lead that names a new company). */
    account_id?: string | null;
  };
  run: BriefRun;
  researched: ResearchedLine | null;
  key_figures: BriefKeyFigure[];
  at_a_glance: BriefSlot[];
  about_company: {
    rows: BriefRow[];
    not_found: string[];
    /** Several companies share the name and the record gives no website (run.note names them). */
    ask_for_website?: boolean;
  };
  /** Accounts only. */
  people?: { known: BriefPerson[]; found: BriefPersonFound[] };
  /** Leads and contacts only: the person's own latest run (null before one exists). */
  person_run?: BriefRun | null;
  /** Leads and contacts only. */
  about_prospect?: AboutProspect;
  competitors: { items: BriefCompetitor[]; editable: boolean };
  news: { items: BriefItem[]; total: number; new_ids: string[]; not_found: string | null };
  capped: { scope: string; message: string } | null;
  services_missing: string[];
};

export type ResearchItemsPage = {
  items: BriefItem[];
  total: number;
  page: number;
  page_size: number;
};

// ─── Company research: Following ─────────────────────────────────────────────
// Mirrors src/services/research_watch_service.py (feed / companies / people),
// research_service.subject_dict (follow) and research_ledger_service.spend.

/** A followed subject as `POST /research/follow` returns it. */
export type FollowedSubject = {
  id: string;
  kind: 'company' | 'person';
  display_name: string;
  website_domain: string | null;
  company_number: string | null;
  linkedin_url: string | null;
  origin: 'record' | 'followed' | 'competitor' | string;
  /** The record it joined, or null while it is followed on its own. */
  record: { kind: BriefKind; id: string } | null;
  watch: boolean;
  follow_competitors: boolean;
  followed_at: string | null;
};

/** Where a followed subject sits: on a record, or on its own. */
export type FollowingWhere = BriefKind | 'competitor' | 'followed_only';

/** `mine` is the Talent Solutions Today block (material news on the accounts
 *  the caller works); it is not one of the Following page's chips. */
export type FollowingFilter = 'all' | 'companies' | 'people' | 'competitors' | 'watch' | 'mine';

export type FollowingItem = BriefItem & {
  service: string;
  subject: {
    id: string;
    name: string;
    kind: 'company' | 'person';
    in_staffmind: FollowingWhere;
    /** For a competitor: the company it is a competitor of. */
    competitor_of: string | null;
    record_id: string | null;
  };
};

export type FollowingItemsPage = {
  items: FollowingItem[];
  total: number;
  page: number;
  page_size: number;
};

/** One row of the Companies or People table. */
export type FollowedRow = {
  subject_id: string;
  name: string;
  in_staffmind: FollowingWhere;
  record_id: string | null;
  /** Service labels that brought news in the last 30 days. */
  followed_through: string[];
  last_item_at: string | null;
  new_30d: number;
  added_by: string | null;
  followed_at: string | null;
  /** Companies only. */
  follow_competitors?: boolean;
  /** Present ONLY for leadership — the server decides. */
  spent_30d?: number | string;
};

export type FollowedPage = { rows: FollowedRow[]; total: number; page: number; page_size: number };

export type SpendCut = 'company' | 'agent' | 'service';

export type SpendRow = {
  total: number | string;
  /** cut=company */
  subject_id?: string | null;
  name?: string;
  in_staffmind?: boolean;
  by_service?: Record<string, number | string>;
  /** cut=agent */
  agent?: string;
  /** cut=service */
  service?: string;
};

export type SpendPage = { rows: SpendRow[]; total: number; page: number; page_size: number };

export type BriefSummary = { text: string; decision_id: string | null; prompt_version: string };

const _brief = (kind: BriefKind, id: string) => `/research/brief/${kind}/${id}`;

export const Research = {
  brief: (kind: BriefKind, id: string) => unwrap(api.get<BriefOut>(_brief(kind, id))),
  /** Followed / watched per account, for the pill after its name. */
  accountStatus: (ids: string[]) =>
    unwrap(api.get<{ items: AccountResearchStatusMap }>('/research/accounts/status', { params: { ids: ids.join(',') } }))
      .then((r) => r.items),
  /** The account page's read-only slice of its brief; never starts research. */
  glance: (accountId: string) =>
    unwrap(api.get<AccountGlance>(`${_brief('accounts', accountId)}/glance`)),
  /** "Check again now". 409 RESEARCH_CAPPED (details.scope) when the cap is reached. */
  check: (kind: BriefKind, id: string) =>
    unwrap(api.post<{ run_id: string; status: string }>(`${_brief(kind, id)}/check`)),
  viewed: (kind: BriefKind, id: string) =>
    api.post(`${_brief(kind, id)}/viewed`).then(() => undefined),
  /** Copy one researched value onto the record (a person's action, audited). */
  useThis: (kind: BriefKind, id: string, body: { fact_id: string; replace?: boolean }) =>
    unwrap(api.post<{ field: string; value: string; record: RemoteRecord }>(
      `${_brief(kind, id)}/use`, body,
    )),
  setCompetitors: (kind: BriefKind, id: string, body: { names: string[] }) =>
    unwrap(api.put<{ subject_id: string; name: string; added_by: string }[]>(
      `${_brief(kind, id)}/competitors`, body,
    )),
  /** The written summary, produced only when asked (LLM — long timeout). */
  summary: (kind: BriefKind, id: string) =>
    unwrap(api.get<BriefSummary>(`${_brief(kind, id)}/summary`, _llmCfg)),
  items: (params: {
    account_id?: string; lead_id?: string; contact_id?: string; subject_id?: string;
    page?: number; page_size?: number;
  }) => unwrap(api.get<ResearchItemsPage>('/research/items', { params })),
  /** Follow a company (name or website) or a person (their LinkedIn page; a
   *  plain name is always read as a company). */
  follow: (query: string) =>
    unwrap(api.post<FollowedSubject>('/research/follow', { query })),
  unfollow: (subjectId: string) =>
    api.delete(`/research/follow/${subjectId}`).then(() => undefined),
  /** Join a followed-only subject to the account or contact just made from it
   *  (Add as an account / Add as a contact). `joined: false` comes with a plain
   *  reason, never an error. */
  join: (subjectId: string, body: { kind: 'accounts' | 'contacts'; record_id: string }) =>
    unwrap(api.post<{ joined: boolean; reason: string | null; subject: FollowedSubject }>(
      `/research/subjects/${subjectId}/join`, body,
    )),
  /** "Also competitors": follow the competitors research names for this company. */
  setFollowCompetitors: (subjectId: string, on: boolean) =>
    unwrap(api.patch<FollowedSubject>(`/research/subjects/${subjectId}`, { follow_competitors: on })),
  /** The Following feed, newest first, one server page at a time. */
  feed: (params: { filter: FollowingFilter; page: number; page_size: number }) =>
    unwrap(api.get<FollowingItemsPage>('/research/following/items', { params })),
  companies: (params: { page: number; page_size: number }) =>
    unwrap(api.get<FollowedPage>('/research/following/companies', { params })),
  people: (params: { page: number; page_size: number }) =>
    unwrap(api.get<FollowedPage>('/research/following/people', { params })),
  /** What research cost, one cut of the ledger — leadership only (403 otherwise). */
  spend: (params: { cut: SpendCut; days?: number; page: number; page_size: number }) =>
    unwrap(api.get<SpendPage>('/research/spend', { params })),
};

// ─── Documents (Azure Blob) ──────────────────────────────────────────────────
// First-class StaffMind documents attached to one record (account/contact/lead/
// opportunity). Direct-to-blob upload: initiate → PUT bytes to the short-lived
// grant URL (NOT via this api client — no bearer token to storage) → complete.

export type DocumentEntityType = 'account' | 'contact' | 'lead' | 'opportunity';

export type DocumentRecord = {
  id: string;
  entity_type: DocumentEntityType;
  entity_id: string;
  /** Provenance, not permission: this row is the same document listed from a
   *  related record — a converted lead showing the files its conversion moved
   *  to the deal. Labelled in the UI, still fully actionable. */
  mirrored?: boolean;
  display_name: string;
  original_filename: string;
  content_type: string;
  size_bytes: number | null;
  status:
    | 'pending_upload' | 'uploaded' | 'scanning'
    | 'ready' | 'quarantined' | 'failed' | 'archived';
  category: string | null;
  tags: string[];
  owner_user_id: string;
  uploaded_by_user_id: string;
  failure_reason: string | null;
  created_at: string | null;
  updated_at: string | null;
  archived_at: string | null;
};

export type UploadGrant = {
  url: string;
  method: string;
  headers: Record<string, string>;
  expires_in_seconds: number;
};

export const Documents = {
  list: (entity_type: DocumentEntityType, entity_id: string) =>
    unwrap(
      api.get<{ items: DocumentRecord[] }>('/documents', {
        params: { entity_type, entity_id },
      }),
    ).then((r) => r.items),
  initiate: (body: {
    entity_type: DocumentEntityType;
    entity_id: string;
    filename: string;
    content_type: string;
    size_bytes: number;
    checksum_sha256?: string | null;
    category?: string | null;
    tags?: string[];
  }) =>
    unwrap(
      api.post<{ document: DocumentRecord; upload: UploadGrant }>(
        '/documents/initiate',
        body,
      ),
    ),
  complete: (id: string) =>
    unwrap(api.post<{ document: DocumentRecord }>(`/documents/${id}/complete`, {})).then(
      (r) => r.document,
    ),
  retry: (id: string) =>
    unwrap(api.post<{ document: DocumentRecord; upload: UploadGrant }>(
      `/documents/${id}/retry`, {},
    )),
  download: (id: string) =>
    unwrap(api.get<{ url: string; expires_in_seconds: number }>(
      `/documents/${id}/download`,
    )),
  rename: (id: string, display_name: string) =>
    unwrap(api.patch<{ document: DocumentRecord }>(`/documents/${id}`, { display_name })).then(
      (r) => r.document,
    ),
  // Partial update — only keys present are changed (category:null clears it).
  update: (
    id: string,
    body: { display_name?: string; category?: string | null; tags?: string[] },
  ) =>
    unwrap(api.patch<{ document: DocumentRecord }>(`/documents/${id}`, body)).then(
      (r) => r.document,
    ),
  archive: (id: string) =>
    unwrap(api.post<{ document: DocumentRecord }>(`/documents/${id}/archive`, {})).then(
      (r) => r.document,
    ),
  restore: (id: string) =>
    unwrap(api.post<{ document: DocumentRecord }>(`/documents/${id}/restore`, {})).then(
      (r) => r.document,
    ),
  remove: (id: string) => unwrap(api.delete<void>(`/documents/${id}`)),
};

// ─── AI model configuration (ADR-010 Phase 2) ───────────────────────────────
// Admin-only. The API key is WRITE-ONLY by construction: reads return
// `api_key_masked`, and no endpoint can return the plaintext.

export interface LlmConfigView {
  provider_kind: 'default' | 'claude' | 'openai_compat';
  base_url: string;
  api_key_masked: string;
  default_model: string;
  embedding_model: string;
  routes: Record<string, string>;
  enabled: boolean;
  last_test_at: string | null;
  last_test_ok: boolean | null;
  last_test_message: string;
}

export interface LlmCatalogModel {
  id: string;
  label: string;
  tier: 'fast' | 'balanced' | 'strong';
  provider_kind: string;
  note: string;
}

export interface LlmRouteClass {
  key: string;
  label: string;
  help: string;
}

export const LlmConfig = {
  get: () => unwrap(api.get<LlmConfigView>('/llm-config')),
  catalog: () =>
    unwrap(api.get<{ models: LlmCatalogModel[]; classes: LlmRouteClass[] }>(
      '/llm-config/catalog',
    )),
  save: (body: {
    provider_kind: string;
    base_url?: string;
    /** Omit to keep the stored key; '' clears it. */
    api_key?: string | null;
    default_model?: string;
    embedding_model?: string;
    routes?: Record<string, string>;
    enabled?: boolean;
  }) => unwrap(api.put<LlmConfigView>('/llm-config', body)),
  test: () => unwrap(api.post<{ ok: boolean; message: string }>('/llm-config/test')),
};


// ---------------------------------------------------------------------------
// Platform control plane — the VENDOR administering tenants.
//
// Deliberately a separate namespace from every other API in this file. Those
// act on the caller's own organization; these act on a DIFFERENT one, which is
// a different kind of operation with a different authorization rule (API-07).
// Keeping them apart means "which calls cross the tenant boundary" is a
// question you can answer by reading the imports.
//
// What these return is aggregates and membership metadata only (ADM-02) — how
// many accounts a tenant has, never what they are called.
// ---------------------------------------------------------------------------

export type OrgCounts = {
  users: number;
  accounts: number;
  contacts: number;
  leads: number;
  opportunities: number;
};

/** One email domain an org owns. `is_verified` is reserved for the federation
 *  work and nothing reads it yet — it is surfaced rather than hidden so an
 *  operator can see that a claim is a routing hint, not a proven claim. */
export type PlatformOrgDomain = {
  id: string;
  domain: string;
  is_primary: boolean;
  is_verified: boolean;
  created_at: string;
};

export type PlatformOrgSummary = {
  id: string;
  name: string;
  slug: string;
  /** Typed at creation, DISPLAY ONLY. Sign-in resolves from the `domains`
   *  list, never from this — which is why a second domain added later will not
   *  appear here, and why this must never be presented as "the" domain. */
  domain: string | null;
  status: 'provisioning' | 'active' | 'suspended' | 'archived';
  status_reason: string | null;
  status_changed_at: string | null;
  is_platform: boolean;
  sso_enforced: boolean;
  subscription_plan: string;
  ai_budget_usd: number;
  ai_spent_usd: number;
  created_at: string;
  counts: OrgCounts;
  /** Which divisions this org has: 'services', 'staffing', or both (0112). */
  enabled_divisions?: string[];
};

export type PlatformOrgMember = {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  is_active: boolean;
  is_locked: boolean;
  approval_status: string;
  last_login_at: string | null;
  created_at: string;
};

export const PlatformOrgs = {
  list: (params: { limit?: number; offset?: number; include_archived?: boolean } = {}) =>
    unwrap(
      api.get<{ items: PlatformOrgSummary[]; total: number; limit: number; offset: number }>(
        '/platform/orgs',
        { params },
      ),
    ),
  get: (orgId: string) => unwrap(api.get<PlatformOrgSummary>(`/platform/orgs/${orgId}`)),
  members: (orgId: string, params: { limit?: number; offset?: number } = {}) =>
    unwrap(
      api.get<{ items: PlatformOrgMember[]; total: number; limit: number; offset: number }>(
        `/platform/orgs/${orgId}/members`,
        { params },
      ),
    ),
  create: (body: {
    slug: string;
    name: string;
    domain?: string;
    admin_email: string;
    admin_first_name?: string;
    admin_last_name?: string;
    admin_region_code?: string;
  }) => unwrap(api.post<PlatformOrgSummary>('/platform/orgs', body)),
  update: (orgId: string, body: Record<string, unknown>) =>
    unwrap(api.patch<PlatformOrgSummary>(`/platform/orgs/${orgId}`, body)),
  /** The domains that REACH this org's sign-in.
   *
   *  Not the same thing as `PlatformOrgSummary.domain`, which is the string
   *  typed at creation and is display only. A local login resolves its tenant
   *  from THIS list and nothing else, so this is the set to show an operator
   *  diagnosing "invalid email or password" on an address that looks right. */
  domains: (orgId: string) =>
    unwrap(api.get<{ items: PlatformOrgDomain[] }>(`/platform/orgs/${orgId}/domains`)),
  claimDomain: (orgId: string, domain: string, isPrimary = false) =>
    unwrap(api.post<PlatformOrgDomain>(`/platform/orgs/${orgId}/domains`, {
      domain, is_primary: isPrimary,
    })),
  releaseDomain: (orgId: string, domainId: string) =>
    unwrap(api.delete<void>(`/platform/orgs/${orgId}/domains/${domainId}`)),
  suspend: (orgId: string, reason: string) =>
    unwrap(api.post<PlatformOrgSummary>(`/platform/orgs/${orgId}/suspend`, { reason })),
  reinstate: (orgId: string, reason: string) =>
    unwrap(api.post<PlatformOrgSummary>(`/platform/orgs/${orgId}/reinstate`, { reason })),
  archive: (orgId: string, reason: string) =>
    unwrap(api.post<PlatformOrgSummary>(`/platform/orgs/${orgId}/archive`, { reason })),
};

// ─── Staffing division (2026-11-25) — src/routers/staffing.py ────────────────
// Accounts and contacts use the shared /accounts + /contacts wrappers above;
// the server's division partition already confines them. These are the
// Staffing-only surfaces: leads (Staffing lifecycle), requirements + positions,
// the account snapshot and the Today leaderboard.

export type StaffingLeadStart = 'account' | 'contact' | 'account_hm' | 'new_company';
/** One discovery meeting on a lead: who held it and what was learned. */
export type StaffingDiscoveryMeeting = {
  id: string; occurred_at: string; is_future: boolean; subject: string | null;
  contact_id: string | null; contact_name: string | null; held_by: string | null;
  meeting_source: string | null; meeting_source_label: string | null;
  pain_points: string | null; upcoming_projects: string | null; notes: string | null;
};
export type StaffingLead = {
  id: string;
  subject: string;
  // The server EMITS these four (staffing_rules.LEAD_STATUS_LABELS). It still
  // ACCEPTS `converted`/`disqualified` on input as aliases so a bookmarked
  // filter URL keeps working, but nothing hands those words back, so they are
  // not part of the read type.
  status: 'new' | 'working' | 'closed_won' | 'closed_lost';
  status_label: string;
  staffing_type: string | null;
  staffing_type_label: string | null;
  staffing_type_short?: string | null;
  lead_origin: string | null;
  lead_origin_label: string | null;
  /** Where the lead STARTED (0115); null on older leads. */
  lead_start?: StaffingLeadStart | null;
  lead_start_label?: string | null;
  /** The contact a "contact" lead started from. */
  start_contact_id?: string | null;
  start_contact_name?: string | null;
  estimated_positions: number | null;
  account_id: string | null;
  account_name: string | null;
  hiring_manager_contact_id: string | null;
  hiring_manager_name: string | null;
  owner_user_id: string | null;
  owner_name: string | null;
  description: string | null;
  close_reason: string | null;
  converted_at?: string | null;
  requirements_count: number;
  positions_total: number;
  positions_won: number;
  positions_lost: number;
  created_at: string;
  updated_at: string;
  requirements?: StaffingRequirement[];
  // Money estimates (0101) — per type; figures computed by the server.
  est_bill_rate: number | null; est_pay_rate: number | null; est_salary: number | null;
  est_fee_pct: number | null; est_project_value: number | null; est_project_cost: number | null;
  est_profit_per_hour: number | null; est_margin: number | null; est_monthly_profit: number | null;
  est_hiring_fee: number | null; est_hiring_fees: number | null; est_project_profit: number | null;
  /** Net-new / Existing MSA / Existing, no MSA (0113) — read from the
   *  account each time, never stored on the lead. */
  market?: StaffingLeadMarket | null;
  market_label?: string | null;
};

export type StaffingLeadMarket = 'net_new' | 'existing_msa' | 'existing_no_msa';

export type StaffingPosition = {
  /** The role this seat fills (0104). */
  role_id?: string;
  id: string;
  /** Unique across the whole opportunity (storage). Screens show `number`. */
  seq: number;
  /** The position's number WITHIN ITS ROLE (1, 2, 3...) - what every screen
   *  and message shows (2026-12-09). */
  number?: number | null;
  outcome: 'open' | 'won' | 'lost';
  outcome_reason: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  /** 0113 — a won seat's dates (Full-Time: start only) and a lost seat's
   *  countable reason. */
  start_date?: string | null;
  end_date?: string | null;
  loss_reason?: StaffingLossReason | null;
  loss_reason_label?: string | null;
  /** 0114 — the position's latest submittal/interview step, or null. */
  progress?: { kind: StaffingEventKind; interview_round: string | null; label: string; occurred_on: string } | null;
};

export type StaffingLossReason = 'rate' | 'competitor' | 'client_hold' | 'other';
export type StaffingMeetingSource = 'net_new_lead_list' | 'msa_new_manager' | 'msa_check_in';
export type StaffingEventKind = 'sourcing' | 'submittal' | 'interview_scheduled' | 'interview_completed' | 'offer';

/** A submittal or a client interview on a role (0113): counts and dates only. */
export type StaffingRoleEvent = {
  id: string;
  role_id: string;
  kind: StaffingEventKind;
  kind_label: string;
  occurred_on: string;
  candidates: number;
  interview_round: string | null;
  interview_round_label: string | null;
  note: string | null;
  /** 0114 — the position this is about; null = the whole role. */
  position_id?: string | null;
  /** 0114 — the step in words ("First round interview completed"). */
  progress_label?: string;
  logged_by_user_id: string | null;
  logged_by_name: string | null;
  created_at: string;
};

export type StaffingRoleEventSummary = {
  submittals: number;
  interviews: number;
  interviews_scheduled: number;
  last_submittal_on: string | null;
  last_interview_on: string | null;
};

export type StaffingHistoryRow = {
  action: string;
  context: Record<string, unknown>;
  actor_name: string | null;
  at: string;
};

export type StaffingRequirement = {
  id: string;
  short_id: string;
  title: string;
  staffing_type: string;
  staffing_type_label: string | null;
  staffing_type_short?: string | null;
  /** How many ROLES this requirement holds (0104). Present on LIST rows
   *  too, so a grid can say "3 roles" without fetching each detail. */
  roles_total?: number;
  start_date?: string | null;
  duration_months?: number | null;
  status: 'open' | 'closed';
  account_id: string;
  account_name: string | null;
  lead_id: string | null;
  lead_subject: string | null;
  hiring_manager_contact_id: string | null;
  hiring_manager_name: string | null;
  owner_user_id: string;
  owner_name: string | null;
  location: string | null;
  work_mode: string | null;
  skills: string | null;
  description: string | null;
  positions_total: number;
  positions_open: number;
  positions_won: number;
  positions_lost: number;
  fill_rate: number | null;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
  positions?: StaffingPosition[];
  history?: StaffingHistoryRow[];
  // Stage (0101): set by the owner; 'closed' follows the positions.
  stage: StaffingStage; stage_label: string; next_stage: StaffingStage | null;
  // Money (0101) — the rates the type uses, and what they earn (server-computed).
  bill_rate: number | null; pay_rate: number | null; vms_fee_pct: number | null;
  salary: number | null; fee_pct: number | null; project_value: number | null; project_cost: number | null;
  has_rates: boolean; profit_per_hour: number | null; margin: number | null;
  monthly_billing_won: number | null; monthly_profit_won: number | null; monthly_profit_open: number | null;
  hiring_fee: number | null; hiring_fees_won: number | null; hiring_fees_open: number | null;
  project_profit: number | null;
  /** Detail read only: the working behind the profit / hiring-fee card (the
   *  (i) popup). Every result is the card's own server figure; null without rates. */
  money_working?: StaffingMoneyWorking | null;
  /** The ROLES this requirement is made of (0104). Present on the detail read.
   *
   *  A requirement is the engagement ("Mainframe modernization"); a role is
   *  the thing being filled ("QA Engineer"), and carries its OWN stage, type
   *  and rates — a program manager does not cost what a QA costs.
   *
   *  The requirement-level `stage` above is a SUMMARY of these: the least
   *  advanced role still being worked. Do not set it directly — with more
   *  than one role the server refuses an ambiguous change and names the roles
   *  instead. Move a role via `Staffing.setRoleStage`. */
  roles?: StaffingRole[];
  /** 0113 — every submittal and interview on this requirement, newest first. */
  role_events?: StaffingRoleEvent[];
};

/** One role of a requirement, with its own stage, rates and seats. */
export type StaffingRole = {
  id: string;
  seq: number;
  title: string;
  staffing_type: string;
  /** Already resolved through `effective_stage` — reads 'closed' once every
   *  seat of THIS role is decided, so it never needs combining with status. */
  stage: StaffingStage;
  status: 'open' | 'closed';
  closed_at: string | null;
  start_date: string | null;
  duration_months: number | null;
  skills: string | null;
  work_mode: string | null;
  location: string | null;
  description: string | null;
  positions: { total: number; open: number; won: number; lost: number };
  /** Ids of this role's seats, in the requirement-wide `positions` array. */
  position_ids: string[];
  // The rates this role's type uses, and what they earn (server-computed —
  // the browser never does money arithmetic).
  bill_rate: number | null; pay_rate: number | null; vms_fee_pct: number | null;
  salary: number | null; fee_pct: number | null;
  project_value: number | null; project_cost: number | null;
  has_rates: boolean; profit_per_hour: number | null; margin: number | null;
  monthly_billing_won: number | null; monthly_profit_won: number | null;
  monthly_profit_open: number | null;
  hiring_fee: number | null; hiring_fees_won: number | null; hiring_fees_open: number | null;
  project_profit: number | null;
  /** Who is working this role (0105). Several recruiters on one role is the
   *  normal case, not an error — Srikanth: "one position gets assigned to
   *  multiple recruiters". Empty = nobody yet, which is a real answer and is
   *  rendered as one. */
  assignees: StaffingAssignee[];
  /** 0113 — the day the first recruiter was put on this role. */
  handoff_on?: string | null;
  /** 0113 — submittals and interviews, counted from their log. */
  events?: StaffingRoleEventSummary;
  /** 0113 — GP per week for one seat (T&M and Enterprise only). */
  profit_per_week?: number | null;
};

/** A person on a role. NOT who closed a seat — that is the position's own
 *  `decided_by`, and keeping the two apart is what makes "on three roles,
 *  closed nothing" a question anybody can answer. */
export type StaffingAssignee = { user_id: string; name: string | null };

/** Step-by-step working for a requirement's money card — server text, shown as is. */
export type StaffingMoneyWorking = {
  title: string;
  steps: { label: string; how: string; result: string }[];
  note: string | null;
};

export type StaffingStage = 'open' | 'sourcing' | 'submitted' | 'interviewing' | 'offer' | 'closed';

/** A money roll-up (0101): what the won positions earn, what open ones could. */
export type StaffingMoney = {
  monthly_billing: number | null; monthly_profit: number | null; margin: number | null;
  hiring_fees: number | null; possible_monthly_profit: number | null; possible_hiring_fees: number | null;
  // ROLES, not requirements (0104): a role carries the rates, so a
  // requirement with four roles of which two are priced is "2 roles without
  // rates", never "1 requirement".
  roles_without_rates: number;
  requirements?: number;
  roles?: number;
  /** Per-figure count of rows that COULD have contributed and had no rates.
   *  A figure is `null` when NOTHING in scope could be priced (render a dash,
   *  never $0); it is a real number with an entry here when the total is only
   *  partial, so the card can say what is missing instead of reading complete. */
  unpriced?: Partial<Record<
    'monthly_billing_won' | 'monthly_profit_won' | 'monthly_profit_open'
    | 'hiring_fees_won' | 'hiring_fees_open', number>>;
};
export type StaffingLeadEstimate = {
  est_monthly_profit: number | null; est_hiring_fees: number | null; est_project_profit: number | null;
  open_leads: number; leads_without_estimate: number;
  unpriced?: Partial<Record<'est_monthly_profit' | 'est_hiring_fees' | 'est_project_profit', number>>;
};
export type StaffingMoneyWithLeads = StaffingMoney & { leads: StaffingLeadEstimate; possible_total: number | null };
export type StaffingMoneyPreviewRow = {
  has_rates: boolean; profit_per_hour: number | null; margin: number | null; hiring_fee: number | null;
  project_profit: number | null; monthly_profit: number | null; hiring_fees: number | null;
};
export type StaffingMoneyPreview = {
  rows: StaffingMoneyPreviewRow[];
  total: { monthly_profit: number; hiring_fees: number; project_profit: number };
};

export type StaffingPage<T> = { items: T[]; total: number; page: number; page_size: number };

export type StaffingLeaderboard = {
  period: string;
  since: string | null;
  team: {
    positions_won: number;
    positions_lost: number;
    fill_rate: number | null;
    open_requirements: number;
    open_positions: number;
    active_leads: number;
    leads_created: number;
    leads_converted: number;
  };
  won_by_type: { staffing_type: string; label: string; won: number }[];
  leaders: {
    rank: number;
    user_id: string;
    name: string;
    role: string;
    positions_won: number;
    positions_lost: number;
    fill_rate: number | null;
    open_requirements: number;
    open_positions: number;
    leads_created: number;
    leads_converted: number;
    is_me: boolean;
  }[];
};

export type StaffingAccountSnapshot = {
  total: number;
  with_agreement: number;
  dormant: number;
  dormant_after_days: number;
  open_requirements: number;
};

export type StaffingTeamMember = { id: string; name: string; role: string };

export const Staffing = {
  accountSnapshot: () => unwrap(api.get<StaffingAccountSnapshot>('/staffing/accounts/snapshot')),
  leaderboard: (period: string) =>
    unwrap(api.get<StaffingLeaderboard>('/staffing/leaderboard', { params: { period } })),
  team: () => unwrap(api.get<StaffingTeamMember[]>('/users/staffing-team')),

  leads: (params?: Record<string, unknown>) =>
    unwrap(api.get<StaffingPage<StaffingLead>>('/staffing/leads', { params })),
  leadCounts: () => unwrap(api.get<Record<string, number>>('/staffing/leads/counts')),
  getLead: (id: string) => unwrap(api.get<StaffingLead>(`/staffing/leads/${id}`)),
  createLead: (body: Record<string, unknown>) => unwrap(api.post<StaffingLead>('/staffing/leads', body)),
  /** The lead's discovery meetings - who held them and what was learned. */
  leadDiscovery: (id: string) =>
    unwrap(api.get<{ lead_id: string; items: StaffingDiscoveryMeeting[] }>(`/staffing/leads/${id}/discovery`)),
  updateLead: (id: string, body: Record<string, unknown>) =>
    unwrap(api.patch<StaffingLead>(`/staffing/leads/${id}`, body)),
  setLeadStatus: (id: string, status: string, reason?: string) =>
    unwrap(api.post<StaffingLead>(`/staffing/leads/${id}/status`, { status, reason })),
  reassignLead: (id: string, owner_user_id: string) =>
    unwrap(api.post<StaffingLead>(`/staffing/leads/${id}/reassign`, { owner_user_id })),
  /**
   * A lead becomes ONE requirement holding the roles that were agreed.
   *
   * It used to become one requirement PER ROW, which is why the dialog's own
   * "+ Add role" button created a second engagement. `title` names the
   * engagement; omit it and the server falls back to the first role's name.
   */
  convertLead: (
    id: string,
    roles: Record<string, unknown>[],
    hiringManagerContactId?: string | null,
    title?: string | null,
  ) =>
    unwrap(api.post<StaffingLead>(`/staffing/leads/${id}/convert`, {
      roles, title: title ?? null, hiring_manager_contact_id: hiringManagerContactId ?? null,
    })),
  deleteLead: (id: string) => unwrap(api.delete(`/staffing/leads/${id}`)),

  requirements: (params?: Record<string, unknown>) =>
    unwrap(api.get<StaffingPage<StaffingRequirement>>('/staffing/requirements', { params })),
  getRequirement: (id: string) => unwrap(api.get<StaffingRequirement>(`/staffing/requirements/${id}`)),
  createRequirement: (body: Record<string, unknown>) =>
    unwrap(api.post<StaffingRequirement>('/staffing/requirements', body)),
  updateRequirement: (id: string, body: Record<string, unknown>) =>
    unwrap(api.patch<StaffingRequirement>(`/staffing/requirements/${id}`, body)),
  reassignRequirement: (id: string, owner_user_id: string) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/reassign`, { owner_user_id })),
  /** Won carries the placement's dates (Full-Time: start only); lost carries
   *  a reason from the fixed list (0113). Omitted fields fall back on the
   *  server (role start date / role duration / "other"). */
  decidePosition: (
    id: string,
    positionId: string,
    outcome: 'won' | 'lost',
    reason?: string,
    extra?: { start_date?: string | null; end_date?: string | null; loss_reason?: StaffingLossReason | null },
  ) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/positions/${positionId}/decide`, { outcome, reason, ...(extra ?? {}) })),
  // ── Submittals & interviews (0113) ─────────────────────────────────────────
  logRoleEvent: (id: string, roleId: string, body: {
    kind: StaffingEventKind; occurred_on: string; candidates: number;
    interview_round?: string | null; note?: string | null; position_id?: string | null;
  }) => unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/roles/${roleId}/events`, body)),
  deleteRoleEvent: (id: string, eventId: string) =>
    unwrap(api.delete<StaffingRequirement>(`/staffing/requirements/${id}/events/${eventId}`)),
  suggestMeetingSource: (params: { account_id?: string; contact_id?: string; lead_id?: string; requirement_id?: string }) =>
    unwrap(api.get<{ source: StaffingMeetingSource; label: string; why: string }>('/staffing/meeting-source/suggest', { params })),
  accountPlacements: (accountId: string) =>
    unwrap(api.get<StaffingAccountPlacements>(`/staffing/accounts/${accountId}/placements`)),
  benchmarks: () => unwrap(api.get<StaffingBenchmarksResponse>('/staffing/benchmarks')),
  saveBenchmarks: (config: StaffingBenchmarkConfig) =>
    unwrap(api.put<StaffingBenchmarksResponse>('/staffing/benchmarks', { config })),
  rampScorecard: (params: { period: StaffingRampPeriod; team?: 'all' | 'mine'; staffing_type?: string | null }) =>
    unwrap(api.get<StaffingScorecard>('/staffing/ramp/scorecard', { params })),
  rampPipeline: (staffing_type?: string | null, period: StaffingPipelinePeriod = 'week') =>
    unwrap(api.get<StaffingRampPipeline>('/staffing/ramp/pipeline', {
      params: staffing_type ? { staffing_type, period } : { period },
    })),
  /** The roles behind one OPPORTUNITY bar of the funnel - rows that add up to it. */
  rampPipelineRoles: (params: { stage: StaffingPipelineRoleStage; staffing_type?: string | null; page?: number; page_size?: number }) =>
    unwrap(api.get<StaffingPipelineRoles>('/staffing/ramp/pipeline/roles', {
      params: { ...params, staffing_type: params.staffing_type || undefined },
    })),
  rampAttention: (team: 'all' | 'mine' = 'all') =>
    unwrap(api.get<StaffingAttention>('/staffing/ramp/attention', { params: { team } })),
  reopenPosition: (id: string, positionId: string, reason: string) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/positions/${positionId}/reopen`, { reason })),
  addPositions: (id: string, count: number, reason: string) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/positions`, { count, reason })),
  deleteRequirement: (id: string) => unwrap(api.delete(`/staffing/requirements/${id}`)),
  /** Requirement-level stage. Works only while a requirement has ONE role —
   *  with more the server refuses and names them, because there is no such
   *  thing as "the" stage of four roles. Use `setRoleStage` instead. */
  setStage: (id: string, stage: StaffingStage) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/stage`, { stage })),
  // ── Roles (0104) ──────────────────────────────────────────────────────────
  addRole: (id: string, body: Record<string, unknown>) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/roles`, body)),
  updateRole: (id: string, roleId: string, body: Record<string, unknown>) =>
    unwrap(api.patch<StaffingRequirement>(`/staffing/requirements/${id}/roles/${roleId}`, body)),
  removeRole: (id: string, roleId: string) =>
    unwrap(api.delete<StaffingRequirement>(`/staffing/requirements/${id}/roles/${roleId}`)),
  setRoleStage: (id: string, roleId: string, stage: StaffingStage) =>
    unwrap(api.post<StaffingRequirement>(
      `/staffing/requirements/${id}/roles/${roleId}/stage`, { stage })),
  /** Set who is working a role — the COMPLETE set, not a delta, which is why
   *  it is a PUT. Sending `[]` takes everybody off. The server adds and
   *  removes to match, and audits both lists by name. */
  assignRole: (id: string, roleId: string, userIds: string[]) =>
    unwrap(api.put<StaffingRequirement>(
      `/staffing/requirements/${id}/roles/${roleId}/assignees`, { user_ids: userIds })),
  /** Live profit for a form, computed by the server's Formula Library. */
  moneyPreview: (rows: Record<string, unknown>[]) =>
    unwrap(api.post<StaffingMoneyPreview>('/staffing/money/preview', { rows })),
};

// ─── AE ramp & recency (0113) — the client's "StaffMind Dashboard Outline" ─────────
export type StaffingRampPeriod = 'week' | 'mtd' | 'qtd';
export type StaffingCohort = 'days_1_90' | 'days_91_180' | 'days_181_plus';

export type StaffingAccountPlacements = {
  last_interview_on: string | null; days_since_interview: number | null;
  last_deal_on: string | null; days_since_deal: number | null;
  consultants_working: number; weekly_gp: number | null;
  rolloffs: number; rolloff_weekly_gp: number | null; rolloff_first_end: string | null; rolloff_window_days: number;
  fulltime_placements_qtd: number; fulltime_fees_qtd: number | null;
  sow_running: number; sow_profit_running: number | null; sow_last_end: string | null;
  quarter_start: string;
};

export type StaffingCohortBenchmark = {
  net_new_meetings_per_week: [number, number | null];
  interviews_per_month: [number, number | null];
  interviews_from_day: number | null;
  deals_per_month: [number, number | null];
  flag_days_no_net_new: number | null;
  flag_days_no_interview: number | null;
  flag_interview_after_day: number | null;
  flag_days_no_deal: number | null;
};
export type StaffingBenchmarkConfig = {
  cohorts: Record<StaffingCohort, StaffingCohortBenchmark>;
  win_pct: { leads: number; released: number; interviews: number; offer: number };
  /** Money targets in whole dollars; null = no target set. */
  targets: {
    weekly_gp_per_week: number | null; hiring_fees_per_quarter: number | null; sow_profit_per_quarter: number | null;
  };
  alerts: {
    role_aging_days: number; feedback_stall_days: number; rolloff_days: number;
  };
};
export type StaffingBenchmarksResponse = {
  config: StaffingBenchmarkConfig;
  defaults: StaffingBenchmarkConfig;
  is_default: boolean;
  updated_at: string | null;
  updated_by_name: string | null;
  cohorts: { key: StaffingCohort; label: string }[];
  can_edit: boolean;
};

/** Week, MTD and QTD side by side — the client's table reads them as pairs. */
export type StaffingPeriodCounts = { week: number; mtd: number; qtd: number };
export type StaffingScorecardRow = {
  counts: {
    net_new_meetings: StaffingPeriodCounts; meetings: StaffingPeriodCounts;
    interviews: StaffingPeriodCounts; deals_won: StaffingPeriodCounts;
  };
  user_id: string; name: string; hire_date: string | null; reports_to_user_id: string | null;
  tenure_days: number | null; cohort: StaffingCohort | null; cohort_label: string | null;
  net_new_meetings: number; meetings: number; interviews: number;
  last_interview_on: string | null; days_since_interview: number | null;
  deals_won: number; last_deal_on: string | null; days_since_deal: number | null;
  days_since_net_new: number | null;
  weekly_gp_run_rate: number | null; hiring_fees_qtd: number | null;
  status: 'on_track' | 'behind' | 'not_set';
  misses: { code: string; text: string }[];
  flags: string[];
};
export type StaffingScorecard = {
  /** The client's "Reporting Period" line (QTD is the org's fiscal quarter). */
  reporting: {
    week_start: string; week_end: string; month_start: string;
    quarter_start: string; quarter_label: string; today: string;
  };
  period: StaffingRampPeriod; period_start: string; quarter_start: string;
  team: 'all' | 'mine' | 'self'; staffing_type: string | null; can_see_team: boolean;
  rows: StaffingScorecardRow[]; source: 'rule';
};

export type StaffingRampPipelineRow = {
  key: 'leads' | 'released' | 'interviews' | 'offer'; label: string; win_pct: number; seats: number;
  /** The role stages this row covers (empty for the leads row) — what its
   *  Positions count opens. */
  stages: string[];
  weekly_gp: number | null; weighted_weekly_gp: number | null;
  hiring_fees: number | null; weighted_hiring_fees: number | null;
  sow_profit: number | null; weighted_sow_profit: number | null;
  avg_days_in_stage: number | null; count: number;
};
export type StaffingPipelinePeriod = 'week' | 'month' | 'quarter';
/** One target card: won in the period + projected against the org's target,
 *  for ONE kind of money (they are never added together). */
export type StaffingPipelineTarget = {
  key: 'weekly_gp' | 'hiring_fees' | 'sow_profit'; label: string;
  target: number | null; target_set: boolean; target_basis: 'week' | 'quarter';
  won: number | null; projected: number | null;
  /** True for the quarter: covered = won + projected. A week has no close
   *  dates to project into, so it is measured by won alone. */
  counts_projected: boolean; covered: number | null;
  gap: number | null; pct: number | null; won_pct: number | null;
};
export type StaffingPipelineRoleStage = 'released' | 'interviews' | 'offer';
/** One role at a pipeline row: ITS open positions and the money they'd make. */
export type StaffingPipelineRoleRow = {
  role_id: string; role_title: string;
  requirement_id: string; short_id: string | null; requirement_title: string;
  account_id: string | null; account_name: string | null;
  owner_user_id: string | null; owner_name: string | null;
  staffing_type: string; staffing_type_short: string | null; stage: string;
  open_positions: number; total_positions: number; days_in_stage: number;
  weekly_gp: number | null; projected_weekly_gp: number | null;
  hiring_fees: number | null; projected_hiring_fees: number | null;
  sow_profit: number | null; projected_sow_profit: number | null;
};
export type StaffingPipelineRoles = {
  stage: StaffingPipelineRoleStage; label: string; stages: string[];
  staffing_type: string | null; scope: 'all' | 'self';
  items: StaffingPipelineRoleRow[]; total: number; page: number; page_size: number;
  /** The same totals the bar shows. */
  totals: {
    roles: number; open_positions: number;
    weekly_gp: number | null; projected_weekly_gp: number | null;
    hiring_fees: number | null; projected_hiring_fees: number | null;
    sow_profit: number | null; projected_sow_profit: number | null;
  };
};
export type StaffingRampPipeline = {
  period: StaffingPipelinePeriod; period_start: string; today: string; won_seats: number;
  targets: StaffingPipelineTarget[];
  staffing_type: string | null; scope: 'all' | 'self';
  /** Set when an Account Executive sees only their own pipeline. */
  owner_user_id: string | null;
  rows: StaffingRampPipelineRow[];
  total: {
    seats: number; weekly_gp: number | null; weighted_weekly_gp: number | null;
    hiring_fees: number | null; weighted_hiring_fees: number | null;
    sow_profit: number | null; weighted_sow_profit: number | null;
  };
  win_pct_source: 'org_policy';
};

export type StaffingAttentionItem = {
  kind: 'role_aging' | 'feedback_stall' | 'rolloff';
  label: string; severity: 'high' | 'medium'; detail: string; days: number | null;
  money: { amount: number | null; unit: 'week' | 'fee' | 'project' | 'project_ends' } | null;
  step: string;
  owner_user_id: string | null; owner_name: string | null; owner_cohort: string | null;
  requirement_id?: string; requirement_short_id?: string; role_id?: string; role_title?: string;
  staffing_type?: string; staffing_type_short?: string; account_id?: string; account_name?: string | null;
  end_date?: string;
  /** 2026-12-11: the positions this alert is about (roll-off: ending;
   *  feedback stall: interviewed; role aging: open) - its link outlines them. */
  position_ids?: string[];
};
export type StaffingAttention = {
  items: StaffingAttentionItem[];
  limits: StaffingBenchmarkConfig['alerts'];
  scope: 'all' | 'self'; source: 'rule';
  /** A manager's queue can be narrowed to the people who report to them. */
  team?: 'all' | 'mine' | 'self'; can_see_team?: boolean;
};

// ─── Staffing screens (2026-11-25) — the read models behind the V1 screens ──
export type StaffingDashboard = {
  period: string;
  since: string | null;
  /** 2026-12-10: a recruiter's Today. Then ONLY `top_positions_won` (without
   *  money) is filled - every company section below comes back null / empty
   *  and must not be read. */
  recruiter_view?: boolean;
  cards: {
    accounts: number; with_agreement: number; dormant: number; dormant_after_days: number;
    open_leads: number; unassigned_leads: number; open_requirements: number; open_positions: number;
    positions_won: number; positions_lost: number;
    /** For the page's period (item 3, 2026-12-14): meetings held and the
     *  NET-NEW ones (the AE scorecard's rule). 'team' = everyone's (Head of
     *  Operations, admins); 'mine' = the viewer's own (an AE). */
    meetings_scope: 'team' | 'mine';
    meetings: number; new_meetings: number;
    /** Leads / opportunities CREATED in the period; null for all time. */
    new_leads: number | null; new_requirements: number | null;
  };
  requirements_by_type: { rows: { staffing_type: string; label: string; count: number }[]; requirements: number; positions: number };
  leads_by_status: { rows: { status: string; label: string; count: number }[]; leads: number; accounts: number };
  positions: { won: number; lost: number; open: number; total: number };
  // `count_prior`/`delta` compare this period with the one before it.
  // `null` on both means there IS no previous period (all time) — which is
  // a different statement from "no change", and must not render as 0.
  /** 'recruiter' (a recruiter's Today, 2026-12-10): the rows are RECRUITERS
   *  ranked by positions won on the roles they work on; otherwise owners. */
  top_positions_won_by?: 'owner' | 'recruiter';
  top_positions_won: { rank: number; user_id: string; name: string; count: number;
    count_prior?: number | null; delta?: number | null;
    monthly_profit?: number | null; hiring_fees?: number | null;
    /** The signed-in person's own row (recruiter board). */
    is_you?: boolean;
    /** Starts leaders only: the type mix behind the count. */
    mix?: { type: string; label: string; count: number }[] }[];
  /** Starts leaders (2026-12-14): WON positions whose start date has arrived
   *  in the period, per owner, with the type mix (T&M, Enterprise, Full-Time,
   *  SOW). The PLANNED start, typed when the position was won. */
  top_starts: { rank: number; user_id: string; name: string; count: number;
    mix: { type: string; label: string; count: number }[] }[];
  /** Open reqs by account (2026-12-14): a req = a ROLE with an open
   *  position; `open` = its open positions; `mix` = reqs by type. */
  top_accounts_open: { account_id: string; name: string; open_reqs: number; open: number;
    mix: { type: string; label: string; count: number }[]; possible_monthly_profit: number | null }[];
  money: StaffingMoneyWithLeads;
};
export type StaffingAccountStats = {
  hiring_managers: number; leads_total: number; open_leads: number; converted_leads: number;
  requirements: number; open_requirements: number; positions: number; won: number; lost: number;
  open_positions: number; last_activity_at: string | null; last_activity_subject: string | null;
  last_activity_type: string | null; status: 'active' | 'dormant'; agreement_state: string;
  money: StaffingMoneyWithLeads;
};
export type StaffingContactStats = {
  open_leads: number; leads: number; requirements: number; positions: number; won: number;
  open_requirements: number; last_contact_at: string | null;
  money: StaffingMoneyWithLeads;
};
export type StaffingTimelineItem = {
  kind: 'activity' | 'event' | 'follow_up'; icon: string; title: string; detail: string | null;
  actor: string | null; at: string; is_future: boolean;
  /** The person's full name - "who did what" on a lead (2026-12-10). */
  actor_name?: string | null;
};
export type StaffingAccountsSummary = {
  total: number; with_agreement: number; dormant: number; dormant_after_days: number;
  with_open_leads: number; with_open_requirements: number; open_positions: number;
};
export type StaffingContactsSummary = {
  contacts: number; accounts: number; hiring_managers: number; hm_on_open_lead: number;
  hm_on_open_requirement: number; hm_not_contacted: number; not_contacted_days: number;
};
export type StaffingLeadsSummary = {
  // Renamed with the status vocabulary (2026-11-30, Srikanth): a lead ends
  // Closed Won / Closed Lost. `converted_into_requirements` below keeps its
  // name — it counts REQUIREMENTS, not leads, so it is a different noun.
  total: number; open: number; new: number; working: number; closed_won: number; closed_lost: number;
  unassigned: number; converted_into_requirements: number; estimated_positions_open: number;
  accounts_with_leads: number; total_accounts: number;
  by_status: Record<string, number>; by_type: Record<string, number>;
  /** Leads per stage x Net-new / Existing MSA / Existing, no MSA (2026-12-10). */
  by_stage_market?: Record<string, Record<string, number>>;
  status_labels?: Record<string, string>;
  market_labels?: Record<string, string>;
} & StaffingLeadEstimate;
export type StaffingRequirementsSummary = {
  total: number; open: number; closed: number; positions: number; open_positions: number;
  won: number; lost: number; by_type: Record<string, number>; by_status: Record<string, number>;
  money: StaffingMoney;
};

/** The signed-in person's own queue (0105) — self-scoped server-side. */
export type StaffingMyWork = {
  assigned_roles: {
    requirement_id: string; short_id: string; requirement_title: string;
    account_name: string | null; role_id: string; role_title: string;
    stage: string; status: 'open' | 'closed'; open_seats: number;
  }[];
  open_seats_assigned: number;
  owned_open_requirements: number;
  /** What this queue deliberately does NOT cover. Rendered, never hidden. */
  honest_gaps?: string[];
};

export const StaffingScreens = {
  myWork: () => unwrap(api.get<StaffingMyWork>('/staffing/my-work')),
  dashboard: (period: string) => unwrap(api.get<StaffingDashboard>('/staffing/dashboard', { params: { period } })),
  accountsSummary: () => unwrap(api.get<StaffingAccountsSummary>('/staffing/summary/accounts')),
  contactsSummary: () => unwrap(api.get<StaffingContactsSummary>('/staffing/summary/contacts')),
  leadsSummary: () => unwrap(api.get<StaffingLeadsSummary>('/staffing/summary/leads')),
  requirementsSummary: () => unwrap(api.get<StaffingRequirementsSummary>('/staffing/summary/requirements')),
  accountStats: (ids: string[]) =>
    ids.length ? unwrap(api.get<Record<string, StaffingAccountStats>>('/staffing/stats/accounts', { params: { ids: ids.join(',') } }))
      : Promise.resolve({} as Record<string, StaffingAccountStats>),
  contactStats: (ids: string[]) =>
    ids.length ? unwrap(api.get<Record<string, StaffingContactStats>>('/staffing/stats/contacts', { params: { ids: ids.join(',') } }))
      : Promise.resolve({} as Record<string, StaffingContactStats>),
  timeline: (kind: 'account' | 'contact' | 'lead' | 'requirement', id: string) =>
    unwrap(api.get<StaffingTimelineItem[]>('/staffing/timeline', { params: { kind, id } })),
};
