/**
 * Wording and dates shared by the brief's cards. Plain English, never AI
 * lingo; no cadence copy anywhere (a check is never described as "every N hours").
 */
import type { BriefKind, ResearchSource } from '@/lib/api/endpoints';

/** A date-only string ('2026-08-14') is a calendar day, not a UTC instant. */
const asDate = (iso: string) => new Date(/^\d{4}-\d{2}-\d{2}$/.test(iso) ? `${iso}T12:00:00Z` : iso);

/** "14 Aug 2026". */
export const shortDate = (iso: string | null | undefined): string => {
  if (!iso) return '';
  const d = asDate(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
};

/** A source's date as the brief says it: "30 Apr 2026" when the page was
 *  published then; "as of 5 Nov 2026" when the page states no date of its own
 *  and the date is the day it was read (owner decision 2026-11-05). The one
 *  wording for a source date — never spell it out at a call site. */
export const sourceDate = (source: Pick<ResearchSource, 'published_at' | 'date_basis'>): string => {
  const day = shortDate(source.published_at);
  return day && source.date_basis === 'read' ? `as of ${day}` : day;
};

/** Said on hover over an "as of" date. */
export const READ_DATE_NOTE = 'The page has no date of its own; this is the day it was read.';

/** "Thursday 29 October at 18:40". */
export const longWhen = (iso: string | null | undefined): string => {
  if (!iso) return '';
  const d = asDate(iso);
  if (Number.isNaN(d.getTime())) return '';
  const day = d.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' });
  const time = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  return `${day.replace(',', '')} at ${time}`;
};

/** "Exa, SEC EDGAR and Claude". */
export const joinAnd = (parts: string[]): string =>
  parts.length <= 1
    ? (parts[0] ?? '')
    : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;

export const money = (value: number | string): string => `$${Number(value).toFixed(2)}`;

/** A key figure, short: "$4.68B" for money, "1,700" for staff, else the
 *  words its page used. The full wording stays available on hover. */
export const keyFigureText = (
  f: { field: string; value: string; value_number: number | string | null; currency: string | null },
): string => {
  const n = f.value_number === null || f.value_number === '' ? NaN : Number(f.value_number);
  if (!Number.isFinite(n)) return f.value;
  if (f.field === 'staff') return new Intl.NumberFormat('en-US').format(Math.round(n));
  if (f.currency) {
    try {
      return new Intl.NumberFormat('en-US', {
        style: 'currency', currency: f.currency, notation: 'compact', maximumFractionDigits: 2,
      }).format(n);
    } catch {
      return f.value;
    }
  }
  return f.value;
};

/** The record noun per brief kind: "account", "lead", "contact". */
export const RECORD_NOUN: Record<BriefKind, string> = {
  accounts: 'account',
  leads: 'lead',
  contacts: 'contact',
};

/** Where "Open the account / lead / contact" goes. */
export const recordHref = (kind: BriefKind, id: string): string =>
  kind === 'accounts' ? `/accounts?account_id=${id}`
  : kind === 'contacts' ? `/contacts?contact_id=${id}`
  : `/leads?lead_id=${id}`;

/** How the run that produced the brief began. */
export const triggerPhrase = (trigger: string, kind: BriefKind): string => {
  const noun = RECORD_NOUN[kind];
  switch (trigger) {
    case 'added': return `Researched when the ${noun} was added`;
    case 'opened': return 'Researched when the brief was first opened';
    case 'on_demand': return 'Checked again on request';
    case 'followed': return 'Researched when it was followed';
    case 'migrated': return `Researched when the ${noun} was imported`;
    case 'watch': return 'Refreshed';
    default: return 'Researched';
  }
};

export const KIND_LABELS: Record<string, string> = {
  ownership: 'Ownership',
  results: 'Results',
  contract: 'Contract',
  compliance: 'Compliance',
  security: 'Security',
  operations: 'Operations',
  leadership: 'Leadership',
  post: 'Post',
};

export const TONE_LABELS: Record<string, string> = {
  good: 'Good',
  watch: 'Watch',
  mixed: 'Mixed',
};

/** The record's status, as the brief's who line says it. */
export const STATUS_LABELS: Record<string, string> = {
  prospect: 'Prospect',
  active_customer: 'Active customer',
  inactive: 'Inactive',
  lost: 'Lost',
  do_not_pursue: 'Do not pursue',
  // A lead's status (a contact has none).
  new: 'New lead',
  attempting_contact: 'Attempting contact',
  engaged: 'Engaged',
  qualified: 'Qualified',
  converted: 'Converted',
  disqualified: 'Disqualified',
};

/** A contact's relationship band, as its own relationship-health score names it. */
export const BAND_LABELS: Record<string, string> = {
  healthy: 'Healthy',
  watch: 'Watch',
  at_risk: 'At risk',
  unestablished: 'Not established',
};

/** "TH" for "Tomás Herrera". */
export const initials = (name: string): string =>
  name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]!.toUpperCase()).join('');

/** The query that pages a record's news from `GET /research/items`. */
export const itemsParam = (kind: BriefKind, id: string) =>
  kind === 'accounts' ? { account_id: id }
  : kind === 'contacts' ? { contact_id: id }
  : { lead_id: id };

/** A research service as people name it (mirrors research_rules.SERVICE_LABELS). */
export const SERVICE_LABELS: Record<string, string> = {
  exa: 'Exa',
  claude: 'Claude',
  sec: 'SEC EDGAR',
  newsroom_feed: 'newsroom feed',
  regulator_feed: 'regulator feed',
  zoominfo: 'ZoomInfo',
  linkedin: 'LinkedIn, via your account',
};

/** "Researcher" for "researcher". */
export const agentLabel = (agent: string): string =>
  agent ? `${agent[0]!.toUpperCase()}${agent.slice(1).replace(/_/g, ' ')}` : agent;

/** The record a followed subject sits on, or that it sits on none. */
export const WHERE_LABELS: Record<string, string> = {
  accounts: 'Account',
  leads: 'Lead',
  contacts: 'Contact',
  competitor: 'Competitor',
  followed_only: 'Followed only',
};

/** A record kind the brief can open (a followed-only subject has none). */
export const isRecordKind = (where: string): where is BriefKind =>
  where === 'accounts' || where === 'leads' || where === 'contacts';

/** The day an item belongs to, as a local yyyy-mm-dd key. */
export const dayKey = (iso: string): string => {
  const d = asDate(iso);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

/** "Today, Thursday 5 November" / "Yesterday, …" / "Monday 2 November". */
export const dayHeading = (iso: string, now: Date = new Date()): string => {
  const d = asDate(iso);
  const day = d.toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' }).replace(',', '');
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((startOf(now) - startOf(d)) / 86_400_000);
  if (diff === 0) return `Today, ${day}`;
  if (diff === 1) return `Yesterday, ${day}`;
  return day;
};

/** "Nadia Olsen" → first "Nadia", last "Olsen"; the rest of the name is the last name. */
export const splitName = (name: string) => {
  const [first = '', ...rest] = name.trim().split(/\s+/);
  return { firstName: first, lastName: rest.join(' ') };
};
