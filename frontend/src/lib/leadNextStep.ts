/**
 * nextStepFor — the ONE place that decides "what does this lead need next?"
 * (CLAUDE.md rule 12). Rendered two ways from the same brain: a glanceable
 * chip on the Leads grid row, and the primary CTA on the lead detail hero.
 *
 * It reads the lifecycle the backend actually enforces (MQL gate → SQL gate →
 * convert), so the guidance never contradicts what the gates allow. It only
 * RECOMMENDS the forward motion; the human still approves each gate. Gate
 * *decisions* (approve/reject) stay on their own controls — the CTA routes to
 * the safe forward action (log activity to work the lead, or promote once SQL
 * is signed off), never auto-approving a gate.
 */
export type LeadNextStepKind = 'contact' | 'promote' | 'view_opp' | 'none';

export interface LeadNextStep {
  /** Short glanceable phrase (grid chip + hero subtitle). */
  hint: string;
  /** Hero primary-button label ('' when there's no forward action). */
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
  // mql pending — the lead still needs marketing qualification.
  return { hint: 'Needs MQL review', ctaLabel: 'Log activity', ctaKind: 'contact', tone: 'primary' };
}
