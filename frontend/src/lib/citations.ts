/**
 * Agent-output humanising — ONE place that turns the assistant's INTERNAL
 * vocabulary into words a salesperson reads without flinching.
 *
 * Everything an AI answer shows about its own working arrives as identifiers
 * meant for us, not for the reader: a citation is `kind:uuid`, a trace entry is
 * a tool function name and a row count, a turn's mode is `runtime`. Rendered
 * raw, a perfectly honest answer looked like a stack trace — "opportunity_lookup
 * · 0 rows" tells a seller nothing and costs trust in the answer above it.
 *
 * Ask StaffMind, StaffMind dock and the approval cards all render this material,
 * so it is humanised HERE and nowhere else (rule 12 — one canonical helper).
 * Adding a tool or a citation kind means adding its label here; an unmapped one
 * still degrades to something readable rather than to its raw identifier.
 */

/**
 * A source page cited by its address (a news item's page), or null. Not a
 * `kind:id` pointer, so it never routes in the app: it opens the page itself,
 * in a new tab. Only http(s) — anything else (javascript:, data:) is not a
 * source and is never made a link.
 */
export function citationUrl(cite: string): string | null {
  if (!/^https?:\/\//i.test(cite)) return null;
  try {
    const url = new URL(cite);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

/** The in-app route a citation points at, or null when it isn't navigable. */
export function citationHref(cite: string): string | null {
  if (citationUrl(cite)) return null;
  const idx = cite.indexOf(':');
  if (idx === -1) return null;
  const type = cite.slice(0, idx);
  const id = cite.slice(idx + 1);
  if (!id) return null;
  switch (type) {
    case 'opportunity':
    case 'worry': // the cite id IS the opportunity id
    case 'assessment': // a deal assessment — open its deal is the useful jump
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
    // A dated snapshot of the revenue position. The page shows that
    // position, which is the useful jump -- and it is where `review:`
    // already goes, so the two halves of one answer land together.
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
    // A governed action the engine executed. Approvals is where its record
    // lives, and it is open to every role that can be shown one (the sole
    // exclusion, restricted_partner, executes none).
    case 'intent':
      return '/approvals';
    default:
      return null;
  }
}

/** Human nouns for citation kinds. The reader sees what a source IS, never the
 *  internal key we route on. */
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
  // A breakdown computed over the live data. There is no single record
  // behind a group, so the chip names what it is and does not pretend to
  // a destination; the deals inside it are cited as themselves.
  group: 'Breakdown',
  intent: 'AI action',
  // Today's news card and the item it cites; a brief is addressed by its
  // record, not by the item, so neither routes (test_citation_parity.py).
  research_news: 'News',
  research_item: 'News item',
};

/** Read an identifier as words: `leadership_only` -> `leadership only`. */
const humanizeToken = (token: string): string => token.replace(/[_-]+/g, ' ').trim();

const UUID_ISH = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;

/**
 * A readable citation label.
 *
 * `opportunity:3f2a91c4-…` -> `Deal · 3f2a91c4`
 * `revenue_review:leadership_only` -> `Revenue review · leadership only`
 *
 * A uuid is kept, shortened, because two chips on one answer must be
 * distinguishable — but it follows the noun rather than standing in for it.
 * The full id stays in the chip's tooltip for anyone who needs it.
 */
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

/** What each read tool actually DID, in the reader's language. The trace names
 *  the work, not the function that performed it. */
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

/** "nothing found" reads as an outcome; "0 rows" reads as a database. */
export function evidenceCountLabel(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return 'nothing found';
  return count === 1 ? '1 result' : `${count} results`;
}

/** How the turn was answered. `runtime` / `clarify` are our words, not theirs. */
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

/**
 * What a citation chip should READ as.
 *
 * Prefer the record's own name — "Litware Logistics" is what the seller
 * recognises; "Deal · 3f2a91c4" is what we had to settle for before the turn
 * carried names. Long names are trimmed for the chip; the full name and the raw
 * id both stay in the tooltip, so nothing is lost for anyone debugging.
 */
export function citationDisplay(cite: string, name?: string): string {
  const trimmed = (name ?? '').trim();
  if (!trimmed) return citationLabel(cite);
  return trimmed.length > 32 ? `${trimmed.slice(0, 32)}…` : trimmed;
}
