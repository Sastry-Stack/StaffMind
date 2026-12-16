/**
 * Client-side mirror of the backend `_REPORT_VIEWER_ROLES` gate in
 * `src/routers/reports.py`. Pages that fetch from
 * `/reports/sales-leader-dashboard` (and the other leadership reports)
 * should call `useRemoteData(..., { enabled: canViewLeaderReports(role) })`
 * so we don't fire a request that will 403 + toast for individual
 * contributors + restricted partners.
 *
 * Keep this list in lock-step with the backend set. Adding a role to
 * the backend's viewer set without updating this list is fine (they'll
 * just miss the enrichment); adding a role here that the backend
 * hasn't allowed will bring the 403 toast back.
 */
export const REPORT_VIEWER_ROLES = new Set<string>([
  'sales_manager',
  'sales_ops',
  'marketing_lead',
  'exec',
  'org_admin',
  'super_admin',
  'delivery_pmo_user',
]);

export function canViewLeaderReports(role?: string | null): boolean {
  return !!role && REPORT_VIEWER_ROLES.has(role);
}
