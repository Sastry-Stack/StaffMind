export const MANAGER_PLUS_ROLES = ['sales_manager', 'exec', 'org_admin', 'super_admin', 'staffing_head'] as const;
export const ADMIN_ROLES = ['org_admin', 'super_admin'] as const;

export const isManagerPlus = (role?: string | null): boolean =>
  !!role && (MANAGER_PLUS_ROLES as readonly string[]).includes(role);

export const isAdmin = (role?: string | null): boolean =>
  !!role && (ADMIN_ROLES as readonly string[]).includes(role);

export const PIPELINE_WRITE_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin', 'restricted_partner',
  'staffing_head', 'account_manager', 'recruiter',
] as const;

export const STAFFING_ROLES = ['staffing_head', 'account_manager', 'recruiter'] as const;
export const STAFFING_MANAGER_ROLES = ['staffing_head', 'org_admin', 'super_admin'] as const;
export const isStaffingRole = (role?: string | null): boolean =>
  !!role && (STAFFING_ROLES as readonly string[]).includes(role);
export const isStaffingManager = (role?: string | null): boolean =>
  !!role && (STAFFING_MANAGER_ROLES as readonly string[]).includes(role);
export const LEAD_WRITE_ROLES = [...PIPELINE_WRITE_ROLES, 'marketing_lead'] as const;
export const CONTACT_WRITE_ROLES = [...PIPELINE_WRITE_ROLES, 'marketing_lead', 'pre_sales'] as const;

export const OPPORTUNITY_OWNER_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin',
] as const;
export const LEAD_OWNER_ROLES = [...OPPORTUNITY_OWNER_ROLES, 'marketing_lead'] as const;

export const canWritePipeline = (role?: string | null): boolean =>
  !!role && (PIPELINE_WRITE_ROLES as readonly string[]).includes(role);
export const canWriteLeads = (role?: string | null): boolean =>
  !!role && (LEAD_WRITE_ROLES as readonly string[]).includes(role);
export const canWriteContacts = (role?: string | null): boolean =>
  !!role && (CONTACT_WRITE_ROLES as readonly string[]).includes(role);


export const DOCUMENT_INCOMPLETE_STATUSES = ['pending_upload', 'failed'] as const;

export const DOCUMENT_CONTRACT_EVIDENCE_STATUSES = [
  'uploaded', 'ready', 'archived',
] as const;

export const canSelfDeleteDocument = (
  doc: { status: string; category?: string | null;
         owner_user_id?: string | null; uploaded_by_user_id?: string | null },
  user: { id?: string | null; role?: string | null } | null | undefined,
  entityWriteRoles: readonly string[],
): boolean => {
  if (!user?.id || !user?.role) return false;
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

const IMPORT_EXTERNAL_ROLES: readonly string[] = ['restricted_partner'];

export const canImport = (entity: 'account' | 'contact' | 'lead' | 'opportunity',
                          role?: string | null): boolean => {
  if (entity === 'lead') return canWriteLeads(role);
  if (!!role && IMPORT_EXTERNAL_ROLES.includes(role)) return false;
  return entity === 'contact' ? canWriteContacts(role) : canWritePipeline(role);
};

export const CATALOG_CREATE_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'marketing_lead',
  'exec', 'org_admin', 'super_admin',
] as const;

export const canAddCatalogEntry = (role?: string | null): boolean =>
  !!role && (CATALOG_CREATE_ROLES as readonly string[]).includes(role);

export const REGION_SCOPED_ROLES = [
  'pre_sales', 'restricted_partner',
] as const;

export const isRegionLocked = (role?: string | null): boolean =>
  !!role && (REGION_SCOPED_ROLES as readonly string[]).includes(role);

export const canAddRegion = (role?: string | null): boolean =>
  canAddCatalogEntry(role) && !isRegionLocked(role);

export const MQL_APPROVE_ROLES = [
  'marketing_lead', 'sales_manager', 'exec', 'org_admin', 'super_admin',
] as const;

export const SQL_APPROVE_AT_CREATE_ROLES = [
  'sales_rep', 'sales_ops', 'sales_manager', 'exec', 'org_admin', 'super_admin',
] as const;

export const canApproveMqlAtCreate = (role?: string | null): boolean =>
  !!role && (MQL_APPROVE_ROLES as readonly string[]).includes(role);

export const canApproveSqlAtCreate = (role?: string | null): boolean =>
  !!role && (SQL_APPROVE_AT_CREATE_ROLES as readonly string[]).includes(role);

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

export const roleLabel = (code?: string | null): string => {
  if (!code) return '—';
  return USER_ROLE_LABEL[code]
    ?? code.split('_').map((w) => (w ? w[0].toUpperCase() + w.slice(1) : '')).join(' ');
};
