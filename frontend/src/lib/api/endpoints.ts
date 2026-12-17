import { api, IMPORT_TIMEOUT_MS, unwrap, Paginated, type RequestOptions } from './client';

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
  role: string;
  org_id: string;
  region_id: string | null;
  is_restricted_partner: boolean;
  is_active: boolean;
  timezone?: string | null;
  is_platform_admin?: boolean;
  requested_role?: string | null;
  approval_status?: string;
  division?: string;
  enabled_divisions?: string[];
};

export type AppUser = UserMe & {
  name: string;
  roles: string[];
};

export type RemoteRecord = Record<string, unknown>;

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
  ssoStart: (email: string) =>
    unwrap(api.post<SsoStartResponse>('/auth/sso/start', { email })),
  me: () => unwrap(api.get<UserMe>('/auth/me')),
  requestRole: (body: { requested_role: string | null; note: string | null }) =>
    unwrap(api.post<UserMe>('/auth/me/role-request', body)),
  updateMe: (body: { timezone: string | null }) =>
    unwrap(api.patch<UserMe>('/auth/me', body)),
  logout: () => api.post('/auth/logout'),
  refresh: () => unwrap(api.post<TokenResponse>('/auth/refresh')),
  register: (body: RegisterBody) =>
    unwrap(api.post<RegisterResponse>('/auth/register', body)),
  forgotPassword: (email: string) =>
    unwrap(api.post<ForgotPasswordResponse>('/auth/forgot-password', { email })),
  resetPassword: (body: { token: string; new_password: string; confirm_password: string }) =>
    unwrap(api.post<{ message: string }>('/auth/reset-password', body)),
};

export type AccountIntelligenceRow = {
  account_id: string;
  captured_at: string | null;
  decision_makers: Array<{ name?: string; title?: string; source_url?: string }>;
  recent_news: Array<{ headline?: string; title?: string; source?: string; date?: string; url?: string }>;
  sources: string[];
  web_search_used: boolean;
  source_agent: string | null;
};

export const Accounts = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/accounts', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/accounts/${id}`)),
  intelligence: (id: string) =>
    unwrap(api.get<AccountIntelligenceRow>(`/accounts/${id}/intelligence`)),
  create: (body: RemoteRecord) => unwrap(api.post<RemoteRecord>('/accounts', body)),
  update: (id: string, body: Record<string, unknown>) =>
    unwrap(api.patch<RemoteRecord>(`/accounts/${id}`, body)),
  deactivate: (id: string) => unwrap(api.post<RemoteRecord>(`/accounts/${id}/deactivate`, {})),
  reactivate: (id: string) => unwrap(api.post<RemoteRecord>(`/accounts/${id}/reactivate`, {})),
  remove: (id: string) => unwrap(api.delete(`/accounts/${id}`)),
  bulkDelete: (ids: string[]) => unwrap(api.post<{ affected: number }>('/accounts/bulk-delete', { ids })),
  bulkRestore: (ids: string[]) => unwrap(api.post<{ affected: number }>('/accounts/bulk-restore', { ids })),
  dedupCheck: (name: string) =>
    unwrap(api.post<RemoteRecord>('/accounts/dedup-check', null, { params: { name } })),
};

export type DigestSubscription = {
  id: string;
  user_id: string;
  digest_type: string;
  day_of_week: number | null;
  local_hour: number;
  user_timezone: string;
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
  sendNow: (digest_type = 'sales_leader_weekly', to_email?: string) =>
    unwrap(api.post<{
      subject: string; html_preview: string; smtp_status: string; to: string;
    }>('/digests/send-now', { digest_type, to_email: to_email ?? null })),
  dispatchNow: () =>
    unwrap(api.post<{ considered: number; sent: number; skipped: number; errors: number }>(
      '/digests/dispatch-now',
    )),
  bulkSubscribe: (body: BulkSubscribeRequest) =>
    unwrap(api.post<{ created: number; updated: number; skipped: number }>('/digests/subscriptions/bulk', body)),
  listOrg: (digest_type?: string) =>
    unwrap(api.get<DigestSubscription[]>('/digests/subscriptions/org', {
      params: digest_type ? { digest_type } : undefined,
    })),
};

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
  dismiss: (id: string) =>
    unwrap(api.delete<void>(`/notifications/${id}`)),
};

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

export type SavedViewPayload = {
  q: string;
  sort: string;
  order: 'asc' | 'desc';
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
  is_default: boolean;
  visibility?: 'private' | 'org' | 'users';
  is_mine?: boolean;
  owner_name?: string | null;
  created_at: string | null;
  updated_at: string | null;
};

export type ShareTarget = { id: string; name: string };

export const SavedViews = {
  list: (entity: string) =>
    unwrap(api.get<{ items: SavedViewRecord[] }>('/saved-views', { params: { entity } })),
  save: (body: {
    entity: string; name: string; payload: SavedViewPayload; is_default?: boolean;
  }) => unwrap(api.post<SavedViewRecord>('/saved-views', body)),
  update: (
    id: string,
    body: { name?: string; payload?: SavedViewPayload; is_default?: boolean },
  ) => unwrap(api.patch<SavedViewRecord>(`/saved-views/${id}`, body)),
  remove: (id: string) =>
    unwrap(api.delete<{ removed: number }>(`/saved-views/${id}`)),

  shares: (id: string) =>
    unwrap(api.get<{ items: Array<{ user_id: string; name: string }> }>(
      `/saved-views/${id}/shares`)),
  setShares: (id: string, visibility: 'private' | 'org' | 'users', userIds: string[]) =>
    unwrap(api.put<SavedViewRecord>(`/saved-views/${id}/shares`, {
      visibility, user_ids: userIds,
    })),
  shareCount: (id: string) =>
    unwrap(api.get<{ count: number }>(`/saved-views/${id}/share-count`)),
  setMyDefault: (id: string, on: boolean) =>
    unwrap(api.post<{ ok: boolean }>(`/saved-views/${id}/my-default`, { on })),
  hide: (id: string, on = true) =>
    unwrap(api.post<{ ok: boolean }>(`/saved-views/${id}/hide`, { on })),
  duplicate: (id: string) =>
    unwrap(api.post<SavedViewRecord>(`/saved-views/${id}/duplicate`)),
};

export const ShareTargets = {
  search: (q: string) =>
    unwrap(api.get<ShareTarget[]>('/users/share-targets', { params: { q } })),
};

export type OnboardingChecklistItem = {
  key: string;
  label: string;
  done: boolean;
  detail: string;
  href: string;
  action: string;
  auto: boolean;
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

export type TodayItemType =
  | 'approval' | 'coach_risk' | 'commitment' | 'ai_completed' | 'what_changed'
  | 'revenue_insight' | 'lead_conversion'
  | 'customer_renewal' | 'customer_health'
  | 'mql_review'
  | 'sql_review'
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
  source_employee: string;
  action: {
    kind: TodayActionKind;
    approval_id?: string;
    opportunity_id?: string;
    task_id?: string;
    intent_id?: string;
    lead_id?: string;
    account_id?: string;
    brief_kind?: BriefKind;
    record_id?: string;
  };
  subject: { type: string; id: string | null };
  revenue_impact: number;
  urgency: number;
  evidence_strength: number;
  pinned: boolean;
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

export type KpiRange =
  | { period: TodayKpiPeriod; start?: undefined; end?: undefined }
  | { period: 'custom'; start: string; end: string };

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
  drill_to?: string | null;
};

export type KpiTile = TodayKpiTile;

export type LeadPipelineCountsResponse = Record<string, number>;

export type OppBoardCounts = {
  all: number;
  open: number;
  stages: Record<string, number>;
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

export type AccountKpisResponse = {
  entity: 'accounts';
  total: number;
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

export type TodaySpan = 'third' | 'two_thirds' | 'full';
export type TodayWidget = {
  key: string; title: string; description: string; visible: boolean;
  span: TodaySpan;
  spans: TodaySpan[];
};
export type TodayCatalogItem = { key: string; title: string; description: string; spans: TodaySpan[] };
export type TodayLayoutResponse = { widgets: TodayWidget[]; catalog: TodayCatalogItem[] };

export const Today = {
  queue: () => unwrap(api.get<TodayQueueResponse>('/today')),
  layout: () => unwrap(api.get<TodayLayoutResponse>('/today/layout')),
  saveLayout: (widgets: { key: string; visible: boolean; span?: TodaySpan }[]) =>
    unwrap(api.put<TodayLayoutResponse>('/today/layout', { widgets })),
  kpis: (range: KpiRange) =>
    unwrap(api.get<TodayKpisResponse>('/today/kpis', {
      params: { period: range.period, start: range.start, end: range.end },
    })),
  dismiss: (body: { fingerprint: string; reason: TodayDismissReason; snooze_hours?: number }) =>
    unwrap(api.post<{ fingerprint: string; reason: string; snoozed_until: string | null }>(
      '/today/dismiss', body,
    )),
};

export type OperationsEscalation = {
  code?: string;
  severity?: string;
  why?: string;
  expected_outcome?: string;
  suggested_action?: string;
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
  period_start?: string | null;
  period_end?: string | null;
  generated_at?: string;
  review_as_of?: string | null;
  review_age_seconds?: number | null;
  refreshed?: boolean;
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
  refreshBriefing: () =>
    unwrap(api.post<RevenueBriefing>('/revenue-intelligence/briefing/refresh')),
};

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

export type ImportEntityType = 'account' | 'contact' | 'lead' | 'opportunity';

export type MappingSuggestion = {
  header: string;
  field: string | null;
  score: number;
  basis: 'exact' | 'alias' | 'fuzzy' | 'none' | string;
  confident: boolean;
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

export type ImportRowError = { row: number; field: string; message: string };

export type ImportDuplicateRow = { row: number; value: string; reason: string };

export type ImportAccountPlan = {
  matched: string[];
  will_create: string[];
  unmatched_effect: 'created' | 'imported_unlinked' | 'refused';
};

export type UnlinkedDealAccount = string | null;

export type ImportRegionPlan = {
  column: string | null;
  from_file: number;
  unresolved_values: string[];
  left_blank: number;
  actor_region: string | null;
};

export type ImportAnalysis = {
  entity_type: string;
  file_name: string;
  total_rows: number;
  importable_rows: number;
  row_issues: ImportRowIssue[];
  row_errors: ImportRowError[];
  row_errors_truncated: boolean;
  duplicate_rows: ImportDuplicateRow[];
  duplicate_note?: string | null;
  account_plan: ImportAccountPlan;
  region_plan?: ImportRegionPlan | null;
  headers: string[];
  suggestions: MappingSuggestion[];
  missing_required: string[];
  unmapped_headers: string[];
  sample: Record<string, string>[];
  fields: ImportFieldOption[];
};

const commitChunk = (jobId: string, limit?: number) =>
  unwrap(api.post<{ committed: number; failed: number; remaining: number }>(
    `/bulk-import/jobs/${jobId}/commit`,
    undefined,
    { params: limit ? { limit } : undefined, timeout: IMPORT_TIMEOUT_MS },
  ));

export const BulkImport = {
  analyze: (
    entity_type: ImportEntityType,
    file: File,
    columnMapping?: Record<string, string>,
    sourceSystem?: string,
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
      timeout: IMPORT_TIMEOUT_MS,
    }));
  },
  upload: (
    entity_type: ImportEntityType,
    file: File,
    opts?: {
      columnMapping?: Record<string, string>;
      sourceChannel?: string;
      sourceSystem?: string;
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
    if (opts?.promiseOpenDeals) fd.append('promise_open_deals', 'true');
    return unwrap(api.post<BulkImportJob>('/bulk-import/upload', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: IMPORT_TIMEOUT_MS,
    }));
  },
  listJobs: (limit = 50) =>
    unwrap(api.get<BulkImportJob[]>('/bulk-import/jobs', { params: { limit } })),
  getJob: (id: string) =>
    unwrap(api.get<BulkImportJob>(`/bulk-import/jobs/${id}`)),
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
  commit: (jobId: string, limit?: number) => commitChunk(jobId, limit),
  commitAll: async (
    jobId: string,
    onProgress?: (done: number, failed: number) => void,
    chunk = 250,
  ) => {
    let committed = 0;
    let failed = 0;
    for (let pass = 0; pass < 1000; pass += 1) {
      const r = await commitChunk(jobId, chunk);
      committed += r.committed;
      failed += r.failed;
      onProgress?.(committed + failed, failed);
      if (!r.remaining) break;
      if (r.committed === 0 && r.failed === 0) break;
    }
    return { committed, failed };
  },
  failedRowsCsv: (jobId: string, status?: string) =>
    api.get<Blob>(`/bulk-import/jobs/${jobId}/failed-rows.csv`, {
      params: status ? { status } : undefined,
      responseType: 'blob',
    }),

  templateXlsx: (entity_type: ImportEntityType) =>
    api.get<Blob>(`/bulk-import/template/${entity_type}.xlsx`, {
      responseType: 'blob',
    }),
};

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
  global: (q: string, opts?: { limit_per_type?: number; types?: string }) => {
    const params: Record<string, unknown> = { q };
    if (opts?.limit_per_type) params.limit_per_type = opts.limit_per_type;
    if (opts?.types)          params.types          = opts.types;
    return unwrap(api.get<SearchResponse>('/search', { params }));
  },
};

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
  lifecycle_stage?: string | null;
  lead_status?: string | null;
  preferred_channel?: string | null;
  last_interaction_at?: string | null;
  is_hiring_manager?: boolean;
  contact_department?: string | null;
  account_id?: string;
};

export type BulkOwnerAssignment = {
  contact_id: string;
  owner_user_id: string | null;
};

export type HealthBand = 'healthy' | 'watch' | 'at_risk' | 'unestablished';
export type HealthFactor = { label: string; points: number; evidence: string };
export type HealthRubricRow = { label: string; max_points: number; description: string };

export type ContactRelationshipHealth = {
  contact_id: string;
  as_of: string;
  last_interaction_at: string | null;
  score: number | null;
  band: HealthBand;
  factors: HealthFactor[];
  why?: string;
  verdict: string;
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

export type EmailIntegrationState = {
  is_connected: boolean;
  provider?: string | null;
  from_address?: string | null;
  smtp_host?: string | null;
  smtp_port?: number | null;
  smtp_username?: string | null;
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
  test: () => unwrap(api.post<EmailTestResult>('/org/email-integration/test', {})),
  save: (body: EmailIntegrationConfig) =>
    unwrap(api.post<EmailIntegrationState>('/org/email-integration', body)),
  clear: () => unwrap(api.delete<void>('/org/email-integration')),
};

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
  setBant: (id: string, body: Partial<Record<'budget' | 'authority' | 'need' | 'timeline' | 'competitive', boolean>>) =>
    unwrap(api.patch<RemoteRecord>(`/leads/${id}/bant`, body)),
  delete: (id: string) => api.delete<void>(`/leads/${id}`),
  removalPreview: (id: string) =>
    unwrap(api.get<{
      lead_id: string; lead_subject: string;
      opportunity: { id: string; name: string; stage: string; close_outcome: string | null } | null;
      blocked_reason: string | null;
      lead_only_available: boolean;
      cascade_effects: string[];
      not_removed: string[];
    }>(`/leads/${id}/removal-preview`)),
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
  setScore: (id: string, body: { mql_score: number; agent_recommended?: boolean }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/score`, body)),
  sqlApprove: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/sql/approve`, body)),
  sqlReject: (id: string, body: RemoteRecord = {}) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/sql/reject`, body)),
  saveContact: (id: string) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/save-contact`, {})),
  reopen: (id: string, body: { reason: string }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/reopen`, body)),
  closeWithoutConversion: (id: string, body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/close-without-conversion`, body)),
  reassign: (id: string, body: { new_owner_user_id: string }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/reassign`, body)),
  changeStatus: (id: string, body: { new_status: string; reason?: string }) =>
    unwrap(api.post<RemoteRecord>(`/leads/${id}/status`, body)),
};

export const Opportunities = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/opportunities', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/opportunities/${id}`)),
  delete: (id: string) => api.delete<void>(`/opportunities/${id}`),
  bulkDelete: (ids: string[]) => unwrap(api.post<{ affected: number }>('/opportunities/bulk-delete', { ids })),
  bulkRestore: (ids: string[]) => unwrap(api.post<{ affected: number }>('/opportunities/bulk-restore', { ids })),
  contacts: (id: string) =>
    unwrap(api.get<RemoteRecord[]>(`/opportunities/${id}/contacts`)),
  create: (body: RemoteRecord) => unwrap(api.post<RemoteRecord>('/opportunities', body)),
  reopen: (id: string, reason: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/reopen`, { reason })),
  revertWon: (id: string, reason: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/revert-won`, { reason })),
  changeStage: (id: string, stage: string, reason?: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/stage`, { new_stage: stage, reason })),
  changeSubStatus: (id: string, sub_status: string | null) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/sub-status`, { sub_status })),
  changeHeat: (id: string, heat: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/heat`, { heat })),
  changeProbability: (id: string, probability_pct: number) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/probability`, { probability_pct })),
  promise: (id: string, body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/promise`, body)),
  updateDetails: (id: string, body: {
    name?: string;
    tcv_amount?: number | null;
    tcv_currency?: string;
    expected_close_date?: string | null;
    notes?: string | null;
    competitor_intel?: string | null;
    region_id?: string;
    primary_contact_id?: string | null;
    service_offering_id?: string;
    engagement_type?: string | null;
    account_id?: string;
  }) =>
    unwrap(api.patch<RemoteRecord>(`/opportunities/${id}/details`, body)),
  reassign: (id: string, body: { new_owner_user_id: string }) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/reassign`, body)),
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
  patchProposalUrl: (id: string, url: string | null) =>
    unwrap(api.patch<RemoteRecord>(`/opportunities/${id}/proposal-url`, { url })),
  closeWon: (
    id: string,
    body: {
      provisional?: boolean;
      reasons?: string[];
      reason?: string;
      notes?: string;
      won_exception_reason?: string;
      evidence_ref?: string;
      won_amount?: string;
      won_currency?: string;
    } = {},
  ) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/close-won`, body)),
  closeLost: (id: string, reason: string, competitor?: string, notes?: string) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/close-lost`, { reason, competitor, notes })),
  downSize: (id: string, body: RemoteRecord) =>
    unwrap(api.post<RemoteRecord>(`/opportunities/${id}/down-size`, body)),
};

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
  category: string;
  entity_type: string;
  entity_id: string | null;
  entity_label: string | null;
  changes: AuditChange[];
  detail: Record<string, unknown> | null;
};

export type AuditPage = { items: AuditEntry[]; total: number; page: number; page_size: number };

export type AuditActionFacet = {
  action: string; label: string; category: string; count: number;
};

export const Audit = {
  record: (params: {
    entity_type: 'accounts' | 'leads' | 'opportunities' | 'contacts';
    entity_id: string;
    include_system?: boolean;
    limit?: number;
    offset?: number;
  }) => unwrap(api.get<AuditPage>('/audit/record', { params })),
  global: (params?: Record<string, unknown>) =>
    unwrap(api.get<AuditPage>('/audit', { params })),
  actions: () => unwrap(api.get<AuditActionFacet[]>('/audit/actions')),
  entityTypes: () =>
    unwrap(api.get<{ value: string; label: string }[]>('/audit/entity-types')),
};

export const Activities = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<RemoteRecord>('/activities', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/activities/${id}`)),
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

export const Quotes = {
  listForOpportunity: (opportunity_id: string) =>
    unwrap(api.get<{ items: RemoteRecord[] }>('/quotes', { params: { opportunity_id } })),
  draft: (body: {
    opportunity_id: string; amount: string; currency: string;
    validity_until?: string | null; narrative?: string | null;
    document_sections?: Record<string, string> | null;
  }) => unwrap(api.post<RemoteRecord>('/quotes', body)),
  draftNarrative: (body: {
    opportunity_id: string; amount?: string; currency?: string;
    want_document?: boolean; want_email?: boolean;
  }) =>
    unwrap(api.post<{
      narrative: string; document_sections?: Record<string, string>;
      email_subject?: string; email_body?: string;
    }>(
      '/quotes/draft-narrative', body,
    )),
  update: (quote_id: string, body: {
    amount?: string; currency?: string;
    validity_until?: string | null; narrative?: string | null;
    document_sections?: Record<string, string> | null;
    email_subject?: string | null; email_body?: string | null;
  }) => unwrap(api.patch<RemoteRecord>(`/quotes/${quote_id}`, body)),
  document: (quote_id: string) =>
    api.get<Blob>(`/quotes/${quote_id}/document.pdf`, { responseType: 'blob' }),
  remove: (quote_id: string) => unwrap(api.delete<void>(`/quotes/${quote_id}`)),
  send: (quote_id: string, body: {
    to_contact_id: string; subject?: string | null;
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
  has_data: boolean;
  basis: string;
};

export const Reports = {
  fiscalYearRange: () =>
    unwrap(api.get<FiscalYearRange>('/reports/fiscal-year-range')),
  salesLeaderDashboard: (params?: { fiscal_year?: number; quarter?: number }) =>
    unwrap(api.get<RemoteRecord>('/reports/sales-leader-dashboard', { params })),
  winLoss: () => unwrap(api.get<RemoteRecord>('/reports/win-loss')),
  aging: () => unwrap(api.get<RemoteRecord>('/reports/aging')),
  goalRollup: (dimension?: 'region' | 'service_offering' | 'account') =>
    unwrap(
      api.get<RemoteRecord>('/reports/goal-rollup', {
        params: dimension ? { dimension } : undefined,
      }),
    ),
  leaderboard: (fiscal_year?: number) =>
    unwrap(
      api.get<RemoteRecord>('/reports/leaderboard', {
        params: fiscal_year ? { fiscal_year } : undefined,
      }),
    ),
  multiCurrencyRollup: (base = 'USD') =>
    unwrap(api.get<RemoteRecord>('/reports/multi-currency-rollup', { params: { base_currency: base } })),
  sisterCompanies: () => unwrap(api.get<RemoteRecord>('/reports/sister-companies')),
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

export const EmailTemplates = {
  list: (params?: { category?: string; search?: string }) =>
    unwrap(api.get<RemoteRecord[]>('/email-templates', { params })),
  create: (body: { name: string; category: string; subject: string; body: string; is_shared?: boolean }) =>
    unwrap(api.post<RemoteRecord>('/email-templates', body)),
  update: (id: string, body: Partial<{ name: string; category: string; subject: string; body: string; is_shared: boolean }>) =>
    unwrap(api.patch<RemoteRecord>(`/email-templates/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/email-templates/${id}`),
};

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

export type MigrationRunRow = {
  entity: string;
  completed_at: string | null;
  rows_total: number;
  rows_created: number;
  rows_skipped: number;
  error_count: number;
  running?: boolean;
  run_count?: number;
};

export type MigrationStatus = {
  configured: boolean;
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

export type MigrationRefusal = {
  file_name: string;
  row: number;
  status: string;
  reason: string;
  identity: string;
};

export type MigrationReconciliationLine = {
  entity: string;
  source_rows: number;
  imported: number;
  already_held: number;
  refused: number;
  in_flight: number;
  unknown: number;
  live_records: number;
  unaccounted: number;
  live_gap: number;
  verdict: string;
  refusals: MigrationRefusal[];
};

export type MigrationReconciliation = {
  source_system: string;
  entities: MigrationReconciliationLine[];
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
  not_covered: string[];
};

export const MigrationApi = {
  status: () => unwrap(api.get<MigrationStatus>('/migration/status')),
  recordCounts: () =>
    unwrap(api.get<{ counts: Record<string, number> }>('/migration/record-counts')),
  reconciliation: (sourceSystem: string) =>
    unwrap(api.get<MigrationReconciliation>('/migration/reconciliation', {
      params: { source_system: sourceSystem },
    })),
  signReconciliation: (sourceSystem: string, note: string) =>
    unwrap(api.post<MigrationReconciliation>('/migration/reconciliation/sign', {
      source_system: sourceSystem, note,
    })),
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
  list: (params?: { source_channel?: string }) =>
    unwrap(api.get<LeadSubChannelRow[]>('/lead-sub-channels', { params })),
  create: (body: LeadSubChannelCreateBody) =>
    unwrap(api.post<LeadSubChannelRow>('/lead-sub-channels', body)),
  update: (id: string, body: LeadSubChannelPatch) =>
    unwrap(api.patch<LeadSubChannelRow>(`/lead-sub-channels/${id}`, body)),
  delete: (id: string) => api.delete<void>(`/lead-sub-channels/${id}`),
};

export type ExportFormat = 'csv' | 'xlsx' | 'pdf';

export type ExportDataset =
  | 'accounts' | 'contacts' | 'leads' | 'opportunities' | 'revenue-attainment'
  | 'requirements'
  | 'agent-activity'
  | 'audit'
  | 'research-spend';

const blobGet = (path: string, params?: Record<string, unknown>) =>
  api.get<Blob>(path, { params, responseType: 'blob' });

export type DeletedEntity =
  'accounts' | 'contacts' | 'leads' | 'opportunities' | 'requirements' | 'documents';

export const ADMIN_ONLY_DELETED_ENTITIES: readonly DeletedEntity[] = ['documents'];

export type DeletedRecord = {
  id: string;
  entity: DeletedEntity;
  label: string;
  deleted_at: string | null;
  deleted_by: string | null;
  deleted_by_name: string | null;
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
  purge: (entity: DeletedEntity, id: string) =>
    unwrap(api.delete<{ entity: string; id: string; label: string; permanent: boolean }>(
      `/recycle-bin/${entity}/${id}`)),
};

export const Exports = {
  dataset: (dataset: ExportDataset, fmt: ExportFormat, params?: Record<string, unknown>) =>
    blobGet(`/exports/${dataset}.${fmt}`, params),
  report: (reportName: string, fmt: ExportFormat, params?: Record<string, unknown>) =>
    blobGet(`/exports/${reportName}.${fmt}`, params),
};

const AGENT_LLM_TIMEOUT_MS = 240_000;
const _llmCfg = { timeout: AGENT_LLM_TIMEOUT_MS };

export type AgentBudget = {
  budget_usd?: string;
  remaining_usd?: string;
  spent_usd?: string;
  [k: string]: unknown;
};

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
  kind?: 'operator' | 'researcher' | 'capability';
};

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
  registry: () => unwrap(api.get<AgentRegistryRow[]>('/agents/cockpit/settings')),
  budget: () => unwrap(api.get<AgentBudget>('/agents/budget')),
  telemetry: (windowDays = 30) =>
    unwrap(api.get<AgentTelemetryRow[]>('/agents/cockpit/telemetry', { params: { window_days: windowDays } })),
  agentTelemetry: (agentId: string, windowDays = 30) =>
    unwrap(api.get<AgentTelemetryRow>(`/agents/cockpit/telemetry/${agentId}`, { params: { window_days: windowDays } })),
  usageSeries: (windowDays = 30) =>
    unwrap(api.get<AgentUsageSeries>('/agents/cockpit/usage-series', { params: { window_days: windowDays } })),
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

export const Decisions = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<RemoteRecord>('/agents/decisions/pending', { params })),
  latest: (agent_id: string, entity_type: string, entity_id: string) =>
    unwrap(api.get<RemoteRecord | null>('/agents/decisions/latest', {
      params: { agent_id, entity_type, entity_id },
    })),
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
  status: string;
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
  send: (sessionId: string, text: string) =>
    unwrap(api.post<StaffMindMessageRecord>(`/ask-staffmind/sessions/${sessionId}/messages`, { text }, _llmCfg)),
  confirmAction: (messageId: string) =>
    unwrap(api.post<StaffMindConfirmResult>(`/ask-staffmind/messages/${messageId}/confirm-action`, {}, _llmCfg)),
};

export type CoachRiskCoaching = {
  impact: string;
  action: string;
  expected_outcome: string;
  priority: 1 | 2 | 3;
};

export type CoachRisk = {
  code: string;
  label: string;
  severity: 'high' | 'medium';
  evidence: string[];
  coaching: CoachRiskCoaching;
};

export type CoachAssessment = {
  id: string;
  opportunity_id: string;
  trigger: string;
  signals: Record<string, unknown>;
  risks: CoachRisk[];
  risk_score: number;
  narrative: string;
  evidence_refs: string[];
  assessed_at: string | null;
};

export type CoachWorry = {
  opportunity_id: string;
  opportunity_name: string;
  assessment_id: string;
  risk_score: number;
  tcv_amount: number;
  top_risks: string[];
  top_risk_labels: string[];
  assessed_at: string | null;
};

export const Coach = {
  assessment: (opportunityId: string) =>
    unwrap(api.get<CoachAssessment>(`/coach/opportunities/${opportunityId}`, _llmCfg)),
  reassess: (opportunityId: string) =>
    unwrap(api.post<CoachAssessment>(`/coach/opportunities/${opportunityId}/assess`, {}, _llmCfg)),
  worries: () => unwrap(api.get<CoachWorry[]>('/coach/worries')),
};

export type MissionMode = 'executive' | 'manager' | 'revops';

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

export type ControllerInsight = {
  code: string;
  severity: 'high' | 'medium';
  evidence: string[];
  coaching: CoachRiskCoaching;
};

export type ControllerRead = {
  id: string;
  narrative: string;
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
  top_risks: string[];
  top_risk_labels: string[];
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
    circuit_state: string;
    last_failure_at: string | null;
  }[];
  absent_honestly: string[];
};

export type MissionControlResponse = {
  mode: MissionMode;
  as_of: string;
  blocks: {
    movement: MissionMovement;
    controller_read: ControllerRead | null;
    top_risks: {
      coach_worries: MissionCoachWorry[];
      controller_insights: ControllerInsight[];
    };
    approval_bottlenecks: MissionApprovalBottleneck[];
    forecast_call_brief: ForecastCallBrief;
    staffmind_prompts: string[];
    scenario_bands?: { available: false; note: string };
    machine_health?: MissionMachineHealth;
  };
};

export const MissionControl = {
  briefing: () =>
    unwrap(api.get<MissionControlResponse>('/mission-control', _llmCfg)),
};

export const Goals = {
  list: (params?: Record<string, unknown>) =>
    unwrap(api.get<Paginated<RemoteRecord>>('/goals', { params })),
  get: (id: string) => unwrap(api.get<RemoteRecord>(`/goals/${id}`)),
  rollup: (id: string) => unwrap(api.get<RemoteRecord>(`/goals/${id}/rollup`)),
  create: (body: {
    account_id: string;
    name: string;
    target_currency: string;
    fiscal_year: number;
    target_tcv?: number | null;
  }) => unwrap(api.post<RemoteRecord>('/goals', body)),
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
  quarterly: (fiscal_year: number, quarter: number, region_id?: string) =>
    unwrap(api.get<RemoteRecord>('/forecast/quarterly-report', {
      params: { fiscal_year, quarter, ...(region_id ? { region_id } : {}) },
    })),
  recompute: () => unwrap(api.post<RemoteRecord>('/forecast/recompute', {})),
};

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

export type TargetListParams = {
  fiscal_year?: number;
  quarter?: number;
  salesperson_user_id?: string;
  service_offering_id?: string;
  region_id?: string;
};

export const Targets = {
  list: (params?: number | TargetListParams) => {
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
  bulkUpsert: (targets: TargetUpsertBody[]) =>
    unwrap(api.post<{ upserted: number }>('/targets/bulk', { targets })),
  update: (target_id: string, target_amount: number, version_label?: string) =>
    unwrap(
      api.patch<RemoteRecord>(`/targets/${target_id}`, {
        target_amount,
        version_label: version_label || null,
      }),
    ),
  remove: (target_id: string) => unwrap(api.delete<void>(`/targets/${target_id}`)),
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

export type UserDirectoryItem = {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  full_name: string;
  role: string;
  region_id: string;
  is_active: boolean;
  approval_status?: string;
  data_scope?: string;
  access_region_count?: number;
  division?: string;
  hire_date?: string | null;
  reports_to_user_id?: string | null;
};

export type UserDetail = UserDirectoryItem & {
  is_locked: boolean;
  is_restricted_partner: boolean;
  requested_role?: string | null;
  requested_role_note?: string | null;
  data_scope?: string;
  access_region_ids?: string[];
};

export type UserCreateBody = {
  email: string;
  first_name: string;
  last_name: string;
  role: string;
  region_id: string;
  is_restricted_partner?: boolean;
  data_scope?: string;
  access_region_ids?: string[];
  division?: string;
  hire_date?: string | null;
  reports_to_user_id?: string | null;
  username?: string;
  mobile_number?: string;
  department?: string;
  job_title?: string;
  work_location?: string;
  password?: string;
  confirm_password?: string;
};

export type UserUpdateBody = {
  first_name?: string;
  last_name?: string;
  email?: string;
  role?: string;
  region_id?: string;
  is_active?: boolean;
  is_locked?: boolean;
  is_restricted_partner?: boolean;
  data_scope?: string;
  access_region_ids?: string[];
  division?: string;
  hire_date?: string | null;
  reports_to_user_id?: string | null;
  mobile_number?: string;
  department?: string;
  job_title?: string;
  work_location?: string;
  password?: string;
  confirm_password?: string;
};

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
  list: async () => {
    const r = (await unwrap(api.get<RemoteRecord>('/reports/leaderboard'))) as {
      leaderboard?: Array<{ id: string; name: string; region: string | null }>;
    };
    return r.leaderboard ?? [];
  },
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
  get: (id: string) => unwrap(api.get<UserDetail>(`/users/${id}`)),
  create: (body: UserCreateBody) => unwrap(api.post<UserDetail>('/users', body)),
  update: (id: string, body: UserUpdateBody) =>
    unwrap(api.patch<UserDetail>(`/users/${id}`, body)),
  deactivate: (id: string) => unwrap(api.delete<UserDetail>(`/users/${id}`)),
  pending: () => unwrap(api.get<UserDetail[]>('/users/pending')),
  approve: (id: string, body: { notes?: string; role?: string; region_id?: string }) =>
    unwrap(api.post<UserDetail>(`/users/${id}/approve`, body)),
  reject: (id: string, body: { notes?: string }) =>
    unwrap(api.post<UserDetail>(`/users/${id}/reject`, body)),
  handoff: (fromId: string, body: HandoffBody) =>
    unwrap(api.post<HandoffResponse>(`/users/${fromId}/handoff`, body)),
};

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

export type WorkspaceHealthFactor = {
  label: string;
  points: number;
  evidence: string;
};

export type WorkspaceHealthRubric = {
  baseline: number;
  risk_point_cost: number;
  credits: { label: string; points: string; when: string }[];
  bands: { band: 'healthy' | 'watch' | 'at_risk'; min: number; label: string }[];
};

export type WorkspaceHealth = {
  score: number;
  band: 'healthy' | 'watch' | 'at_risk';
  factors: WorkspaceHealthFactor[];
  rubric?: WorkspaceHealthRubric;
};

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
  not_tracked: string[];
  risks: WorkspaceRelationshipSignal[];
  note: string;
};

export type WorkspaceNextBestAction = {
  action: string;
  why: string;
  evidence: string[];
  source: 'deal_coach' | 'readiness' | 'cadence';
};

export type WorkspaceRecommendations = {
  next_best_action: WorkspaceNextBestAction;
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

export type WorkspaceTimelineEvent = {
  ts: string;
  kind: string;
  title: string;
  ref: { type: string; id: string };
  source: string;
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
  get: (opportunityId: string) =>
    unwrap(api.get<OpportunityWorkspaceRecord>(
      `/opportunities/${opportunityId}/workspace`, _llmCfg,
    )),
};

export type CustomerHealthFactor = {
  label: string;
  points: number;
  evidence: string;
};

export type CustomerHealth = {
  score: number;
  band: 'healthy' | 'watch' | 'at_risk';
  factors: CustomerHealthFactor[];
  rubric?: HealthRubricRow[];
  max_score?: number;
};

export type CustomerContractStatus = {
  status: string | null;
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
  code: string;
  evidence: string;
  action: string;
};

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
  source: string;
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

export type CustomerTimelineEvent = {
  ts: string;
  kind: string;
  title: string;
  ref: { type: string; id: string };
  source: string;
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
  get: (accountId: string) =>
    unwrap(api.get<CustomerWorkspaceRecord>(`/customer-workspace/${accountId}`)),
  memory: (accountId: string) =>
    unwrap(api.get<CustomerMemory>(`/customer-workspace/${accountId}/memory`)),
};

export const Meetings = {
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

export type OrgSettingsRow = {
  dedup_auto_merge_threshold: number;
  dedup_suggest_threshold: number;
  down_size_approval_threshold: number;
  fiscal_year_start_month: number;
  research_enabled: boolean;
  person_research_enabled: boolean;
  research_budget_usd_month: number;
  research_subject_cap_usd_month: number;
  research_available: boolean;
};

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

export type BriefKind = 'accounts' | 'leads' | 'contacts';

export type ResearchSource = {
  title: string;
  url: string;
  quote: string;
  published_at: string | null;
  service?: string;
  date_basis?: ResearchDateBasis;
};

export type ResearchDateBasis = 'published' | 'read';

export type BriefSlot = {
  key: string;
  label: string;
  value: string | null;
  source: ResearchSource | null;
  likely: boolean;
  new: boolean;
  looked_for: string | null;
};

export type BriefKeyFigure = {
  field: string;
  label: string;
  value: string;
  value_number: number | string | null;
  currency: string | null;
  source: ResearchSource;
};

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

export type BriefFact = {
  id: string | null;
  field: string;
  value: string;
  value_number: number | string | null;
  source: ResearchSource;
  run_id: string | null;
};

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
  subject_name: string | null;
  confirmation_label: string | null;
};

export type ResearchedLine = {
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

export type BriefPersonFound = {
  name: string;
  title: string | null;
  source: ResearchSource;
  run_id: string | null;
};

export type ProspectPart = { value: string; source: ResearchSource; run_id: string | null };

export type ProspectTimelineEntry = {
  kind: 'career' | 'education' | string;
  title: string | null;
  org: string | null;
  from: string | number | null;
  to: string | number | null;
  source: ResearchSource;
  run_id: string | null;
};

export type AboutProspect = {
  role?: ProspectPart & { role_since?: ProspectPart; reports_to?: ProspectPart };
  before_this?: ProspectTimelineEntry[];
  talks_about?: { chips?: string[]; source?: ResearchSource; latest?: BriefItem };
  posts?: BriefItem[];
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
    account_id?: string | null;
  };
  run: BriefRun;
  researched: ResearchedLine | null;
  key_figures: BriefKeyFigure[];
  at_a_glance: BriefSlot[];
  about_company: {
    rows: BriefRow[];
    not_found: string[];
    ask_for_website?: boolean;
  };
  people?: { known: BriefPerson[]; found: BriefPersonFound[] };
  person_run?: BriefRun | null;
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

export type FollowedSubject = {
  id: string;
  kind: 'company' | 'person';
  display_name: string;
  website_domain: string | null;
  company_number: string | null;
  linkedin_url: string | null;
  origin: 'record' | 'followed' | 'competitor' | string;
  record: { kind: BriefKind; id: string } | null;
  watch: boolean;
  follow_competitors: boolean;
  followed_at: string | null;
};

export type FollowingWhere = BriefKind | 'competitor' | 'followed_only';

export type FollowingFilter = 'all' | 'companies' | 'people' | 'competitors' | 'watch' | 'mine';

export type FollowingItem = BriefItem & {
  service: string;
  subject: {
    id: string;
    name: string;
    kind: 'company' | 'person';
    in_staffmind: FollowingWhere;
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

export type FollowedRow = {
  subject_id: string;
  name: string;
  in_staffmind: FollowingWhere;
  record_id: string | null;
  followed_through: string[];
  last_item_at: string | null;
  new_30d: number;
  added_by: string | null;
  followed_at: string | null;
  follow_competitors?: boolean;
  spent_30d?: number | string;
};

export type FollowedPage = { rows: FollowedRow[]; total: number; page: number; page_size: number };

export type SpendCut = 'company' | 'agent' | 'service';

export type SpendRow = {
  total: number | string;
  subject_id?: string | null;
  name?: string;
  in_staffmind?: boolean;
  by_service?: Record<string, number | string>;
  agent?: string;
  service?: string;
};

export type SpendPage = { rows: SpendRow[]; total: number; page: number; page_size: number };

export type BriefSummary = { text: string; decision_id: string | null; prompt_version: string };

const _brief = (kind: BriefKind, id: string) => `/research/brief/${kind}/${id}`;

export const Research = {
  brief: (kind: BriefKind, id: string) => unwrap(api.get<BriefOut>(_brief(kind, id))),
  accountStatus: (ids: string[]) =>
    unwrap(api.get<{ items: AccountResearchStatusMap }>('/research/accounts/status', { params: { ids: ids.join(',') } }))
      .then((r) => r.items),
  glance: (accountId: string) =>
    unwrap(api.get<AccountGlance>(`${_brief('accounts', accountId)}/glance`)),
  check: (kind: BriefKind, id: string) =>
    unwrap(api.post<{ run_id: string; status: string }>(`${_brief(kind, id)}/check`)),
  viewed: (kind: BriefKind, id: string) =>
    api.post(`${_brief(kind, id)}/viewed`).then(() => undefined),
  useThis: (kind: BriefKind, id: string, body: { fact_id: string; replace?: boolean }) =>
    unwrap(api.post<{ field: string; value: string; record: RemoteRecord }>(
      `${_brief(kind, id)}/use`, body,
    )),
  setCompetitors: (kind: BriefKind, id: string, body: { names: string[] }) =>
    unwrap(api.put<{ subject_id: string; name: string; added_by: string }[]>(
      `${_brief(kind, id)}/competitors`, body,
    )),
  summary: (kind: BriefKind, id: string) =>
    unwrap(api.get<BriefSummary>(`${_brief(kind, id)}/summary`, _llmCfg)),
  items: (params: {
    account_id?: string; lead_id?: string; contact_id?: string; subject_id?: string;
    page?: number; page_size?: number;
  }) => unwrap(api.get<ResearchItemsPage>('/research/items', { params })),
  follow: (query: string) =>
    unwrap(api.post<FollowedSubject>('/research/follow', { query })),
  unfollow: (subjectId: string) =>
    api.delete(`/research/follow/${subjectId}`).then(() => undefined),
  join: (subjectId: string, body: { kind: 'accounts' | 'contacts'; record_id: string }) =>
    unwrap(api.post<{ joined: boolean; reason: string | null; subject: FollowedSubject }>(
      `/research/subjects/${subjectId}/join`, body,
    )),
  setFollowCompetitors: (subjectId: string, on: boolean) =>
    unwrap(api.patch<FollowedSubject>(`/research/subjects/${subjectId}`, { follow_competitors: on })),
  feed: (params: { filter: FollowingFilter; page: number; page_size: number }) =>
    unwrap(api.get<FollowingItemsPage>('/research/following/items', { params })),
  companies: (params: { page: number; page_size: number }) =>
    unwrap(api.get<FollowedPage>('/research/following/companies', { params })),
  people: (params: { page: number; page_size: number }) =>
    unwrap(api.get<FollowedPage>('/research/following/people', { params })),
  spend: (params: { cut: SpendCut; days?: number; page: number; page_size: number }) =>
    unwrap(api.get<SpendPage>('/research/spend', { params })),
};

export type DocumentEntityType = 'account' | 'contact' | 'lead' | 'opportunity';

export type DocumentRecord = {
  id: string;
  entity_type: DocumentEntityType;
  entity_id: string;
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
    api_key?: string | null;
    default_model?: string;
    embedding_model?: string;
    routes?: Record<string, string>;
    enabled?: boolean;
  }) => unwrap(api.put<LlmConfigView>('/llm-config', body)),
  test: () => unwrap(api.post<{ ok: boolean; message: string }>('/llm-config/test')),
};

export type OrgCounts = {
  users: number;
  accounts: number;
  contacts: number;
  leads: number;
  opportunities: number;
};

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

export type StaffingLeadStart = 'account' | 'contact' | 'account_hm' | 'new_company';
export type StaffingDiscoveryMeeting = {
  id: string; occurred_at: string; is_future: boolean; subject: string | null;
  contact_id: string | null; contact_name: string | null; held_by: string | null;
  meeting_source: string | null; meeting_source_label: string | null;
  pain_points: string | null; upcoming_projects: string | null; notes: string | null;
};
export type StaffingLead = {
  id: string;
  subject: string;
  status: 'new' | 'working' | 'closed_won' | 'closed_lost';
  status_label: string;
  staffing_type: string | null;
  staffing_type_label: string | null;
  staffing_type_short?: string | null;
  lead_origin: string | null;
  lead_origin_label: string | null;
  lead_start?: StaffingLeadStart | null;
  lead_start_label?: string | null;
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
  est_bill_rate: number | null; est_pay_rate: number | null; est_salary: number | null;
  est_fee_pct: number | null; est_project_value: number | null; est_project_cost: number | null;
  est_profit_per_hour: number | null; est_margin: number | null; est_monthly_profit: number | null;
  est_hiring_fee: number | null; est_hiring_fees: number | null; est_project_profit: number | null;
  market?: StaffingLeadMarket | null;
  market_label?: string | null;
};

export type StaffingLeadMarket = 'net_new' | 'existing_msa' | 'existing_no_msa';

export type StaffingPosition = {
  role_id?: string;
  id: string;
  seq: number;
  number?: number | null;
  outcome: 'open' | 'won' | 'lost';
  outcome_reason: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  start_date?: string | null;
  end_date?: string | null;
  loss_reason?: StaffingLossReason | null;
  loss_reason_label?: string | null;
  progress?: { kind: StaffingEventKind; interview_round: string | null; label: string; occurred_on: string } | null;
};

export type StaffingLossReason = 'rate' | 'competitor' | 'client_hold' | 'other';
export type StaffingMeetingSource = 'net_new_lead_list' | 'msa_new_manager' | 'msa_check_in';
export type StaffingEventKind = 'sourcing' | 'submittal' | 'interview_scheduled' | 'interview_completed' | 'offer';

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
  position_id?: string | null;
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
  stage: StaffingStage; stage_label: string; next_stage: StaffingStage | null;
  bill_rate: number | null; pay_rate: number | null; vms_fee_pct: number | null;
  salary: number | null; fee_pct: number | null; project_value: number | null; project_cost: number | null;
  has_rates: boolean; profit_per_hour: number | null; margin: number | null;
  monthly_billing_won: number | null; monthly_profit_won: number | null; monthly_profit_open: number | null;
  hiring_fee: number | null; hiring_fees_won: number | null; hiring_fees_open: number | null;
  project_profit: number | null;
  money_working?: StaffingMoneyWorking | null;
  roles?: StaffingRole[];
  role_events?: StaffingRoleEvent[];
};

export type StaffingRole = {
  id: string;
  seq: number;
  title: string;
  staffing_type: string;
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
  position_ids: string[];
  bill_rate: number | null; pay_rate: number | null; vms_fee_pct: number | null;
  salary: number | null; fee_pct: number | null;
  project_value: number | null; project_cost: number | null;
  has_rates: boolean; profit_per_hour: number | null; margin: number | null;
  monthly_billing_won: number | null; monthly_profit_won: number | null;
  monthly_profit_open: number | null;
  hiring_fee: number | null; hiring_fees_won: number | null; hiring_fees_open: number | null;
  project_profit: number | null;
  assignees: StaffingAssignee[];
  handoff_on?: string | null;
  events?: StaffingRoleEventSummary;
  profit_per_week?: number | null;
};

export type StaffingAssignee = { user_id: string; name: string | null };

export type StaffingMoneyWorking = {
  title: string;
  steps: { label: string; how: string; result: string }[];
  note: string | null;
};

export type StaffingStage = 'open' | 'sourcing' | 'submitted' | 'interviewing' | 'offer' | 'closed';

export type StaffingMoney = {
  monthly_billing: number | null; monthly_profit: number | null; margin: number | null;
  hiring_fees: number | null; possible_monthly_profit: number | null; possible_hiring_fees: number | null;
  roles_without_rates: number;
  requirements?: number;
  roles?: number;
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
  leadDiscovery: (id: string) =>
    unwrap(api.get<{ lead_id: string; items: StaffingDiscoveryMeeting[] }>(`/staffing/leads/${id}/discovery`)),
  updateLead: (id: string, body: Record<string, unknown>) =>
    unwrap(api.patch<StaffingLead>(`/staffing/leads/${id}`, body)),
  setLeadStatus: (id: string, status: string, reason?: string) =>
    unwrap(api.post<StaffingLead>(`/staffing/leads/${id}/status`, { status, reason })),
  reassignLead: (id: string, owner_user_id: string) =>
    unwrap(api.post<StaffingLead>(`/staffing/leads/${id}/reassign`, { owner_user_id })),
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
  decidePosition: (
    id: string,
    positionId: string,
    outcome: 'won' | 'lost',
    reason?: string,
    extra?: { start_date?: string | null; end_date?: string | null; loss_reason?: StaffingLossReason | null },
  ) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/positions/${positionId}/decide`, { outcome, reason, ...(extra ?? {}) })),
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
  setStage: (id: string, stage: StaffingStage) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/stage`, { stage })),
  addRole: (id: string, body: Record<string, unknown>) =>
    unwrap(api.post<StaffingRequirement>(`/staffing/requirements/${id}/roles`, body)),
  updateRole: (id: string, roleId: string, body: Record<string, unknown>) =>
    unwrap(api.patch<StaffingRequirement>(`/staffing/requirements/${id}/roles/${roleId}`, body)),
  removeRole: (id: string, roleId: string) =>
    unwrap(api.delete<StaffingRequirement>(`/staffing/requirements/${id}/roles/${roleId}`)),
  setRoleStage: (id: string, roleId: string, stage: StaffingStage) =>
    unwrap(api.post<StaffingRequirement>(
      `/staffing/requirements/${id}/roles/${roleId}/stage`, { stage })),
  assignRole: (id: string, roleId: string, userIds: string[]) =>
    unwrap(api.put<StaffingRequirement>(
      `/staffing/requirements/${id}/roles/${roleId}/assignees`, { user_ids: userIds })),
  moneyPreview: (rows: Record<string, unknown>[]) =>
    unwrap(api.post<StaffingMoneyPreview>('/staffing/money/preview', { rows })),
};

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
  stages: string[];
  weekly_gp: number | null; weighted_weekly_gp: number | null;
  hiring_fees: number | null; weighted_hiring_fees: number | null;
  sow_profit: number | null; weighted_sow_profit: number | null;
  avg_days_in_stage: number | null; count: number;
};
export type StaffingPipelinePeriod = 'week' | 'month' | 'quarter';
export type StaffingPipelineTarget = {
  key: 'weekly_gp' | 'hiring_fees' | 'sow_profit'; label: string;
  target: number | null; target_set: boolean; target_basis: 'week' | 'quarter';
  won: number | null; projected: number | null;
  counts_projected: boolean; covered: number | null;
  gap: number | null; pct: number | null; won_pct: number | null;
};
export type StaffingPipelineRoleStage = 'released' | 'interviews' | 'offer';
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
  position_ids?: string[];
};
export type StaffingAttention = {
  items: StaffingAttentionItem[];
  limits: StaffingBenchmarkConfig['alerts'];
  scope: 'all' | 'self'; source: 'rule';
  team?: 'all' | 'mine' | 'self'; can_see_team?: boolean;
};

export type StaffingDashboard = {
  period: string;
  since: string | null;
  recruiter_view?: boolean;
  cards: {
    accounts: number; with_agreement: number; dormant: number; dormant_after_days: number;
    open_leads: number; unassigned_leads: number; open_requirements: number; open_positions: number;
    positions_won: number; positions_lost: number;
    meetings_scope: 'team' | 'mine';
    meetings: number; new_meetings: number;
    new_leads: number | null; new_requirements: number | null;
  };
  requirements_by_type: { rows: { staffing_type: string; label: string; count: number }[]; requirements: number; positions: number };
  leads_by_status: { rows: { status: string; label: string; count: number }[]; leads: number; accounts: number };
  positions: { won: number; lost: number; open: number; total: number };
  top_positions_won_by?: 'owner' | 'recruiter';
  top_positions_won: { rank: number; user_id: string; name: string; count: number;
    count_prior?: number | null; delta?: number | null;
    monthly_profit?: number | null; hiring_fees?: number | null;
    is_you?: boolean;
    mix?: { type: string; label: string; count: number }[] }[];
  top_starts: { rank: number; user_id: string; name: string; count: number;
    mix: { type: string; label: string; count: number }[] }[];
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
  total: number; open: number; new: number; working: number; closed_won: number; closed_lost: number;
  unassigned: number; converted_into_requirements: number; estimated_positions_open: number;
  accounts_with_leads: number; total_accounts: number;
  by_status: Record<string, number>; by_type: Record<string, number>;
  by_stage_market?: Record<string, Record<string, number>>;
  status_labels?: Record<string, string>;
  market_labels?: Record<string, string>;
} & StaffingLeadEstimate;
export type StaffingRequirementsSummary = {
  total: number; open: number; closed: number; positions: number; open_positions: number;
  won: number; lost: number; by_type: Record<string, number>; by_status: Record<string, number>;
  money: StaffingMoney;
};

export type StaffingMyWork = {
  assigned_roles: {
    requirement_id: string; short_id: string; requirement_title: string;
    account_name: string | null; role_id: string; role_title: string;
    stage: string; status: 'open' | 'closed'; open_seats: number;
  }[];
  open_seats_assigned: number;
  owned_open_requirements: number;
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
