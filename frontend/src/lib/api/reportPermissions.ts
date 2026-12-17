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
