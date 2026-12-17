
export function citationUrl(cite: string): string | null {
  if (!/^https?:\/\//i.test(cite)) return null;
  try {
    const url = new URL(cite);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

export function citationHref(cite: string): string | null {
  if (citationUrl(cite)) return null;
  const idx = cite.indexOf(':');
  if (idx === -1) return null;
  const type = cite.slice(0, idx);
  const id = cite.slice(idx + 1);
  if (!id) return null;
  switch (type) {
    case 'opportunity':
    case 'worry':
    case 'assessment':
      return `/deals/${id}`;
    case 'account':
      return `/accounts?account_id=${id}`;
    case 'contact':
      return `/contacts?contact_id=${id}`;
    case 'lead':
      return `/leads?lead_id=${id}`;
    case 'review':
    case 'revenue':
    case 'briefing':
    case 'snapshot':
      return '/revenue-attainment';
    case 'operations_review':
      return '/mission-control';
    case 'transcript':
    case 'meeting':
      return '/activities';
    case 'task':
      return '/activities';
    case 'notification':
    case 'changes':
      return '/today';
    case 'intent':
      return '/approvals';
    default:
      return null;
  }
}

const KIND_LABELS: Record<string, string> = {
  opportunity: 'Deal',
  worry: 'Deal',
  assessment: 'Deal risk',
  account: 'Account',
  contact: 'Contact',
  lead: 'Lead',
  review: 'Revenue review',
  snapshot: 'Revenue snapshot',
  revenue: 'Revenue',
  briefing: 'Revenue briefing',
  operations_review: 'Operations review',
  transcript: 'Meeting',
  meeting: 'Meeting',
  task: 'Task',
  notification: 'Update',
  changes: 'Update',
  pipeline: 'Pipeline',
  group: 'Breakdown',
  intent: 'AI action',
  research_news: 'News',
  research_item: 'News item',
};

const humanizeToken = (token: string): string => token.replace(/[_-]+/g, ' ').trim();

const UUID_ISH = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;

export function citationLabel(cite: string): string {
  if (citationUrl(cite)) return 'Source';
  const idx = cite.indexOf(':');
  if (idx === -1) {
    const bare = humanizeToken(cite);
    return bare.length > 16 ? `${bare.slice(0, 16)}…` : bare;
  }
  const kind = cite.slice(0, idx);
  const id = cite.slice(idx + 1);
  const noun = KIND_LABELS[kind] ?? capitalize(humanizeToken(kind));
  if (!id) return noun;
  const detail = UUID_ISH.test(id) ? id.slice(0, 8) : humanizeToken(id);
  return `${noun} · ${detail}`;
}

const capitalize = (t: string): string => (t ? t[0].toUpperCase() + t.slice(1) : t);

const TOOL_LABELS: Record<string, string> = {
  pipeline_query: 'Pipeline & forecast',
  leads_query: 'Leads',
  meeting_recap: 'Meeting notes',
  what_changed: 'Recent changes',
  my_focus: 'Your priorities',
  opportunity_lookup: 'Deal search',
  find_records: 'Searched your records',
  summarize_records: 'Counted across your records',
  opportunity_memory: 'Deal history',
  deal_assessment: 'Deal risk analysis',
  revenue_review: 'Revenue review',
  revenue_briefing: 'Revenue briefing',
  revenue_memory: 'Past revenue reviews',
  operations_review: 'Overnight operations review',
  customer_workspace: 'Customer overview',
  customer_briefing: 'Customer briefing',
  propose_create_task: 'Drafted a task',
  propose_follow_up: 'Drafted a follow-up email',
};

export function toolLabel(name: string): string {
  return TOOL_LABELS[name] ?? capitalize(humanizeToken(name));
}

export function evidenceCountLabel(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return 'nothing found';
  return count === 1 ? '1 result' : `${count} results`;
}

const MODE_LABELS: Record<string, string> = {
  runtime: 'Answered from your live data',
  pipeline: 'Answered from your live data',
  clarify: 'Asked you to clarify',
  greeting: 'Greeting',
  degraded: 'The AI service was unavailable',
};

export function traceModeLabel(mode: string): string {
  return MODE_LABELS[mode] ?? capitalize(humanizeToken(mode));
}

export function citationDisplay(cite: string, name?: string): string {
  const trimmed = (name ?? '').trim();
  if (!trimmed) return citationLabel(cite);
  return trimmed.length > 32 ? `${trimmed.slice(0, 32)}…` : trimmed;
}
