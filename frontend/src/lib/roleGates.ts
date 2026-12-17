
export const needsRoleAssignment = (
  user: { approval_status?: string } | null | undefined,
): boolean => (user?.approval_status ?? 'approved') !== 'approved';

export const REPORT_VIEWER = [
  'sales_manager', 'sales_ops', 'marketing_lead', 'exec', 'org_admin',
  'super_admin', 'delivery_pmo_user',
];

export const IMPORT_ROLES: string[] = [
  'org_admin', 'super_admin', 'sales_ops', 'sales_manager', 'exec',
  'marketing_lead', 'sales_rep', 'restricted_partner', 'pre_sales',
];

export const RESEARCH_SPEND_ROLES: string[] = [
  'sales_manager', 'sales_ops', 'marketing_lead', 'exec', 'org_admin',
  'super_admin', 'delivery_pmo_user',
  'staffing_head',
];

export const PLATFORM_ADMIN_PATHS: string[] = [
  '/settings/platform',
];

export const platformAdminCanAccess = (path: string): boolean =>
  PLATFORM_ADMIN_PATHS.some((p) => path === p || path.startsWith(`${p}/`));

export const ROLE_GATES: Record<string, string[]> = {
  '/mission-control': ['sales_manager', 'sales_ops', 'exec', 'org_admin', 'super_admin'],

  '/reports': REPORT_VIEWER,
  '/reports/quota': REPORT_VIEWER,
  '/reports/regional': REPORT_VIEWER,

  '/revenue-attainment': REPORT_VIEWER,
  '/revenue-attainment/targets': ['sales_manager', 'exec', 'org_admin', 'super_admin'],
  '/book-of-business': REPORT_VIEWER,
  '/forecasting': REPORT_VIEWER,


  '/approvals': [
    'sales_rep', 'pre_sales', 'marketing_lead', 'sales_ops', 'sales_manager',
    'org_admin', 'super_admin', 'exec', 'delivery_pmo_user',
  ],

  '/ai-agents': ['org_admin', 'super_admin', 'exec'],
  '/agent-ops':            ['org_admin', 'super_admin', 'exec'],
  '/agent-ops/activity':   ['org_admin', 'super_admin', 'exec'],
  '/agent-ops/agents':     ['org_admin', 'super_admin', 'exec'],
  '/agent-ops/autonomous': ['org_admin', 'super_admin', 'exec'],

  '/settings':               ['org_admin', 'super_admin'],
  '/settings/users':         ['org_admin', 'super_admin'],
  '/settings/pairings':      ['sales_manager', 'org_admin', 'super_admin'],
  '/settings/staffing-benchmarks': ['staffing_head', 'org_admin', 'super_admin'],
  '/settings/bob-upload':    ['org_admin', 'super_admin', 'delivery_pmo_user', 'delivery_pmo_system'],
  '/settings/lead-statuses':     ['org_admin', 'super_admin'],
  '/settings/lead-sources':      ['org_admin', 'super_admin'],
  '/settings/ai-models':         ['org_admin', 'super_admin'],
  '/settings/regions':           ['org_admin', 'super_admin'],
  '/settings/service-offerings': ['org_admin', 'super_admin'],
  '/settings/bulk-import':       IMPORT_ROLES,
  '/settings/d365-migration':    ['sales_ops', 'org_admin', 'super_admin'],
  '/settings/email-integration': ['org_admin', 'super_admin'],
  '/settings/email-digests':     ['org_admin', 'super_admin'],
  '/settings/email-hub':         ['org_admin', 'super_admin'],
  '/settings/knowledge-base':    ['org_admin', 'super_admin'],
  '/settings/deleted-records':   ['org_admin', 'super_admin'],
  '/settings/platform':          ['platform_admin'],
  '/audit-log':                  ['org_admin', 'super_admin'],
};
