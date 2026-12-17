export type LeadNextStepKind = 'contact' | 'promote' | 'view_opp' | 'none';

export interface LeadNextStep {
  hint: string;
  ctaLabel: string;
  ctaKind: LeadNextStepKind;
  tone: 'primary' | 'success' | 'muted';
}

export interface LeadLifecycleLike {
  status: string;
  mqlStatus?: string | null;
  sqlStatus?: string | null;
  convertedOpportunityId?: string | null;
}

export function nextStepFor(l: LeadLifecycleLike): LeadNextStep {
  const mql = l.mqlStatus ?? 'pending';
  const sql = l.sqlStatus ?? 'pending';

  if (l.status === 'converted' || l.convertedOpportunityId) {
    return { hint: 'Converted', ctaLabel: 'View opportunity', ctaKind: 'view_opp', tone: 'muted' };
  }
  if (l.status === 'disqualified') {
    return { hint: 'Disqualified', ctaLabel: '', ctaKind: 'none', tone: 'muted' };
  }
  if (sql === 'approved') {
    return { hint: 'Ready to promote', ctaLabel: 'Promote to Opportunity', ctaKind: 'promote', tone: 'success' };
  }
  if (sql === 'rejected') {
    return { hint: 'SQL rejected', ctaLabel: 'Log activity', ctaKind: 'contact', tone: 'muted' };
  }
  if (mql === 'approved' || mql === 'not_applicable') {
    return { hint: 'Needs SQL sign-off', ctaLabel: 'Log activity', ctaKind: 'contact', tone: 'primary' };
  }
  if (mql === 'rejected') {
    return { hint: 'MQL rejected', ctaLabel: 'Log activity', ctaKind: 'contact', tone: 'muted' };
  }
  return { hint: 'Needs MQL review', ctaLabel: 'Log activity', ctaKind: 'contact', tone: 'primary' };
}
