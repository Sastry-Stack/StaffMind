/**
 * AccountIntelligencePanel — what an approved enrichment run left behind.
 *
 * Distinct from the "Enrich with AI" dialog, which RUNS the agent and shows a
 * transient result. This reads the STORED row, so decision-makers, news and
 * the source URLs behind them are still there tomorrow without paying for the
 * research again.
 *
 * Honest states, in the order they matter:
 *   - Nobody has researched this account -> say so, and say how to fix it.
 *   - Researched, but the run fell back to training data -> say that too. "We
 *     looked this up" and "we remembered it" are different claims and the
 *     reader decides how much to trust the row.
 *   - Researched -> every fact carries its source link where the run gave one.
 *
 * PRESENTATION, reworked 2026-08-19 after a real run was reported as "not user
 * friendly": the data was right and unreadable. Seventeen bare URLs stacked one
 * per line pushed the rest of the record off screen, five job titles ran
 * together into a paragraph, and a dead "+7 more" label looked clickable while
 * leaving those sources unreachable. So: two lines per person, headlines clamped
 * with date and publisher beneath, sources as site chips, and every truncation
 * behind a REAL toggle. Nothing was removed - long lists start collapsed.
 *
 * Promoting a decision-maker into a Contact is OFFERED, never automatic
 * (`onAddContact`, added 2026-08-19). A name a web search produced is a lead on
 * who to talk to, not someone we have a relationship with, so the button opens
 * the account's existing add-contact form pre-filled and the human confirms it -
 * quietly creating contacts from research would put unverified people into every
 * picker, and the research gives no email anyway. Without the handler the list
 * stays read-only.
 */
import { useEffect, useState } from 'react';
import {
  ChevronDown, ExternalLink, History, Loader2, Newspaper, Search, Sparkles,
  UserCheck, UserPlus, Users,
} from 'lucide-react';

import {
  Accounts as AccountsApi, Decisions, type AccountIntelligenceRow,
} from '@/lib/api/endpoints';
import { formatDate } from '@/lib/format';
import type { Contact } from '@/lib/types';
import { cn } from '@/lib/utils';
import { useOrgSettings } from '@/lib/useOrgSettings';
import { AccountBriefSnippet } from '@/components/research/AccountBriefSnippet';

/** Anything stored, as text React can render. The server coerces on write,
 *  but a panel that CRASHES the page on an unexpected shape is a worse
 *  failure than one that renders it plainly — this data originates from a
 *  language model, and its shape is a hope, not a guarantee. */
export const asText = (v: unknown): string => {
  if (v === null || v === undefined) return '';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) return v.map(asText).filter(Boolean).join(', ');
  if (typeof v === 'object') {
    return Object.entries(v as Record<string, unknown>)
      .filter(([, val]) => val !== null && val !== undefined && val !== '')
      .map(([k, val]) => `${k.replace(/_/g, ' ')}: ${asText(val)}`)
      .join(' · ');
  }
  return String(v);
};

/** A bare URL is unreadable at a glance and costs a whole line each. Show the
 *  site ("zoominfo.com"), which is what a reader actually judges a source by,
 *  and keep the full URL on the href and the tooltip. */
/** The last meaningful path segment, for telling two chips from the same site
 *  apart. Returns '' when the URL is just a domain. */
const pathHint = (url: string): string => {
  try {
    const parts = new URL(url).pathname.split('/').filter(Boolean);
    const last = parts[parts.length - 1] ?? '';
    if (!last) return '';
    const trimmed = last.replace(/\.(html?|php|aspx)$/i, '');
    return trimmed ? ` /${trimmed.slice(0, 18)}` : '';
  } catch {
    return '';
  }
};

const siteOf = (url: string): string => {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url.replace(/^https?:\/\//, '').split('/')[0] || url;
  }
};

/** Collapse long lists behind a REAL toggle. The previous panel printed a
 *  "+7 more" line that looked clickable and wasn't, so those sources were
 *  simply unreachable. */
const MoreToggle = ({ hidden, expanded, onToggle }: {
  hidden: number; expanded: boolean; onToggle: () => void;
}) => {
  if (hidden <= 0) return null;
  return (
    <button
      type="button"
      onClick={onToggle}
      className="mt-1 text-xs font-medium text-primary hover:underline"
    >
      {expanded ? 'Show fewer' : `Show all (+${hidden})`}
    </button>
  );
};

const Section = ({ icon: Icon, title, children }: {
  icon: typeof Users; title: string; children: React.ReactNode;
}) => (
  <div>
    <p className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
      <Icon className="h-3.5 w-3.5 text-primary" /> {title}
    </p>
    {children}
  </div>
);

/** Past this, research is old enough that a reader should be told. People move,
 *  funding lands, companies get acquired - and a nine-month-old run currently
 *  reads exactly like this morning's. Not a hard expiry: the data is still shown,
 *  it just stops presenting itself as current. */
const STALE_AFTER_DAYS = 90;

const ageInDays = (iso: string | null): number | null => {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  return Math.floor((Date.now() - t) / 86_400_000);
};

/** "7 months" / "4 days" - coarse on purpose. The exact date is right next to
 *  it; what the reader needs here is the order of magnitude. */
const coarseAge = (days: number): string => {
  if (days < 1) return 'today';
  if (days < 45) return `${days} day${days === 1 ? '' : 's'} ago`;
  const months = Math.round(days / 30);
  if (months < 18) return `${months} month${months === 1 ? '' : 's'} ago`;
  return `over a year ago`;
};

/** Tokens that are decoration, not identity. Present on one side and absent on
 *  the other ("Dr. Jane Roe" from a web page vs "Jane Roe" in the StaffMind) they
 *  would defeat an otherwise exact match. */
const NAME_NOISE = new Set([
  'mr', 'mrs', 'ms', 'miss', 'dr', 'prof', 'sir',
  'jr', 'sr', 'ii', 'iii', 'iv', 'phd', 'mba', 'cpa', 'cfa',
]);

/** A name reduced to comparable parts: accents folded, case dropped,
 *  punctuation neutralised (O'Brien / Smith-Jones), honorifics and suffixes
 *  removed. Exported for the tests, which are the specification of the rule. */
export const nameTokens = (raw: string): string[] =>
  raw
    .normalize('NFKD').replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter((t) => t && !NAME_NOISE.has(t));

/**
 * The contact this researched person already is, or null.
 *
 * DELIBERATELY CONSERVATIVE, because the two mistakes are not equal. Showing
 * "Add" for someone who IS already a contact costs a duplicate the user can see
 * and merge. Showing "Contact" for someone who is NOT silently removes the only
 * affordance for adding them, and the user has no way to tell it was wrong. So
 * this errs toward Add whenever identity is not plain:
 *
 *   - first AND last token must match; middle names and initials-as-middle are
 *     tolerated ("Mary Jane Watson" = "Mary Watson")
 *   - a single-token name NEVER matches: "David" is not evidence
 *   - an initial never stands in for a name: "J. Smith" is not "John Smith",
 *     because it is equally not "Jane Smith"
 *   - no fuzzy/nickname matching: "Bob" is not "Robert" here. Guessing that
 *     right some of the time is not worth being confidently wrong the rest
 *
 * Scope is the ONE account's contacts, passed in by the caller — a name
 * collision across the whole org says nothing about this relationship.
 */
export const matchExistingContact = (
  researchedName: string,
  contacts: Contact[] | undefined,
): Contact | null => {
  const a = nameTokens(researchedName);
  if (a.length < 2) return null;
  const first = a[0];
  const last = a[a.length - 1];
  if (first.length < 2 || last.length < 2) return null;
  for (const c of contacts ?? []) {
    const b = nameTokens(c.name ?? '');
    if (b.length < 2) continue;
    if (b[0] === first && b[b.length - 1] === last) return c;
  }
  return null;
};

/** What a past run's recorded state means in plain words. These describe the
 *  DECISION ROW, not a downstream write: a decision can be accepted and have
 *  its actual application carried by an Action-Engine intent, so "Applied"
 *  would be claiming more than this data knows. */
const RUN_OUTCOME: Record<string, string> = {
  approved: 'Accepted',
  rejected: 'Declined',
  pending: 'Awaiting review',
  overridden: 'Edited, then accepted',
  expired: 'Expired unreviewed',
};

/** One past run of the research agent against this account. */
type RunRow = {
  id: string;
  created_at: string;
  hitl_status: string;
  llm_provider: string;
};

/** Rows shown before a section needs opening. Three keeps a section reading as
 *  a summary rather than a dump; sources are chips, so more fit on a line. */
const PREVIEW = 3;
const SOURCE_PREVIEW = 8;

export const AccountIntelligencePanel = ({
  accountId, reloadKey = 0, onEnrich, enriching = false, onAddContact,
  existingContacts, accountIndustry,
}: {
  accountId: string;
  /** Bump after an enrichment is approved so the stored row refreshes. */
  reloadKey?: number;
  /** Opens the review dialog. The trigger lives HERE rather than in the record
   *  header so the action sits with the thing it acts on: an empty panel that
   *  says "run Enrich with AI" while the button lives elsewhere on the page
   *  makes the reader hunt for it. */
  onEnrich?: () => void;
  enriching?: boolean;
  /** Promote a researched decision-maker into a real Contact. Optional: without
   *  it the list stays read-only, which is the correct default for a surface
   *  that shows names a web search produced. */
  onAddContact?: (person: { name: string; title?: string }) => void;
  /** The contacts ALREADY on this account, so a researched person the StaffMind
   *  already knows is labelled instead of offered again. Omit it and every
   *  person shows "Add" — the safe default (see `matchExistingContact`: a
   *  duplicate is visible, a wrongly hidden action is not). */
  existingContacts?: Contact[];
  /** The account's CURRENT industry. Used only to explain an absence: research
   *  ran, yet the field is still blank, which looks like the panel silently
   *  failed. It did not - the agent's answer was a description rather than a
   *  value, so the write was refused. Saying so beats a bare dash. */
  accountIndustry?: string | null;
}) => {
  // Neither button until the org's settings are read: rendering Enrich while
  // they load and then swapping it for Brief is a button that moves under the
  // cursor, and Enrich is refused on the server while research is on.
  const settings = useOrgSettings();
  const settingsReady = settings.status === 'ok' || settings.status === 'partial';
  const researchEnabled = settingsReady && settings.data.research_available === true;
  const [row, setRow] = useState<AccountIntelligenceRow | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [showAllMakers, setShowAllMakers] = useState(false);
  const [showAllNews, setShowAllNews] = useState(false);
  const [showAllSources, setShowAllSources] = useState(false);
  /** Collapsed by default: this is reference material, and expanded it pushed
   *  the rest of the record off screen. The header still states what is inside
   *  (counts + when it was researched), so collapsing hides bulk, not the fact
   *  that intelligence exists. */
  const [open, setOpen] = useState(false);
  /** Past runs. Fetched lazily on FIRST open of the disclosure — most readers
   *  want the current result, and a request nobody asked for is a request. */
  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [runsOpen, setRunsOpen] = useState(false);
  const [runsFailed, setRunsFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setFailed(false);
    // Collapse again for a different account: carrying the previous account's
    // expanded state over makes the next one open as a wall of text.
    setShowAllMakers(false);
    setShowAllNews(false);
    setShowAllSources(false);
    // A different account's run history is not this one's.
    setRuns(null);
    setRunsOpen(false);
    setRunsFailed(false);
    // Open automatically ONLY when a run has just been approved (reloadKey is
    // bumped by the caller). Freshly researched data should be visible without
    // a hunt; merely opening an account should not.
    setOpen(reloadKey > 0);
    AccountsApi.intelligence(accountId)
      .then((r) => { if (!cancelled) setRow(r); })
      // A failed fetch is NOT "no intelligence" — saying "not researched yet"
      // when we simply could not read it would be a confident wrong answer.
      .catch(() => { if (!cancelled) setFailed(true); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [accountId, reloadKey]);

  /** The Enrich trigger, styled like the record's other small actions. While
   *  company research is on the panel is the brief's snippet instead (below):
   *  the old enrichment flow is refused on the server then. */
  const enrichButton = !settingsReady || researchEnabled ? null : onEnrich ? (
    <button
      type="button"
      onClick={onEnrich}
      disabled={enriching}
      title="Ask the agent to research this account, then review before anything is saved"
      className="inline-flex shrink-0 items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2 py-1 text-xs font-medium text-primary hover:bg-primary/20 disabled:opacity-50"
    >
      {enriching
        ? <Loader2 className="h-3 w-3 animate-spin" />
        : <Sparkles className="h-3 w-3" />}
      {row && row.captured_at ? 'Re-enrich' : 'Enrich with AI'}
    </button>
  ) : null;

  /** Every state wears the same shell, so this reads as one panel whatever it
   *  currently knows — a bare sentence floating under a card looked like a
   *  layout accident rather than the empty state of something. */
  const Shell = ({ children }: { children: React.ReactNode }) => (
    <section className="rounded-xl border border-border bg-card shadow-card">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3">
        <p className="inline-flex shrink-0 items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
          <Search className="h-3.5 w-3.5 text-primary" /> Market intelligence
        </p>
        <div className="min-w-0 flex-1 text-xs text-muted-foreground">{children}</div>
        {enrichButton}
      </div>
    </section>
  );

  // With company research on, the brief is the one place research lives: the
  // panel shows its slice (what they do, key figures) and links to it.
  if (researchEnabled) return <AccountBriefSnippet accountId={accountId} />;

  if (loading) {
    return (
      <Shell>
        <span className="inline-flex items-center gap-1.5">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…
        </span>
      </Shell>
    );
  }
  if (failed) {
    // NOT "no intelligence": saying "not researched yet" when we simply could
    // not read it would be a confident wrong answer.
    return <Shell><span className="text-destructive">Couldn&apos;t load market intelligence.</span></Shell>;
  }
  if (!row || !row.captured_at) {
    return (
      <Shell>
        Not researched yet — run it, then accept the result to save Industry and Revenue band. Nothing is written until you accept.
      </Shell>
    );
  }

  const makers = row.decision_makers ?? [];
  const sources = row.sources ?? [];
  /** Match each researched person against the account's existing contacts ONCE
   *  per render rather than inside the row, keyed by index so the row stays a
   *  render. */
  const matched = new Map<number, Contact | null>(
    makers.map((m, i) => [i, matchExistingContact(asText(m.name), existingContacts)]),
  );
  const alreadyContacts = [...matched.values()].filter(Boolean).length;
  /** NEWEST FIRST. The agent returns items in no particular order - a real run
   *  came back 2024-12-02, 2024-12-03, 2025-03-17, 2025-05-06, 2026-01-01,
   *  2025-09-21 - so the collapsed preview was showing the three OLDEST while
   *  the most recent hid behind "Show all". A section titled "Recent news" has
   *  to lead with the recent ones.
   *
   *  Undated items sort last rather than being dropped: an item we cannot date
   *  is still news, and silently hiding it would lose research. */
  const news = [...(row.recent_news ?? [])].sort((a, b) => {
    const ta = Date.parse(asText(a.date));
    const tb = Date.parse(asText(b.date));
    if (Number.isNaN(ta) && Number.isNaN(tb)) return 0;
    if (Number.isNaN(ta)) return 1;
    if (Number.isNaN(tb)) return -1;
    return tb - ta;
  });
  /** The header has to be worth reading while collapsed, or collapsing just
   *  hides the panel. Counts say what is inside without opening it. */
  /** How many times each site appears, so repeats can be labelled apart. */
  const domainCounts = (row.sources ?? []).reduce((m, u) => {
    const d = siteOf(asText(u));
    return m.set(d, (m.get(d) ?? 0) + 1);
  }, new Map<string, number>());

  /** Non-null only when the run is old enough to warn about. */
  const age = ageInDays(row.captured_at);
  const stale = age !== null && age > STALE_AFTER_DAYS ? age : null;
  const summary = [
    makers.length ? `${makers.length} decision-maker${makers.length === 1 ? '' : 's'}` : null,
    news.length ? `${news.length} news item${news.length === 1 ? '' : 's'}` : null,
    sources.length ? `${sources.length} source${sources.length === 1 ? '' : 's'}` : null,
  ].filter(Boolean).join(' · ');

  return (
    <section className="rounded-xl border border-border bg-card shadow-card">
      {/* The whole header is the toggle: a chevron-only hit area is a target
          hunt, and this row has nothing else clickable in it. */}
      <div className="flex items-start gap-2 px-4 py-3">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="-mx-1 flex min-w-0 flex-1 items-start gap-2 rounded-lg px-1 text-left transition-colors hover:bg-accent/40"
      >
        <Search className="mt-0.5 h-4 w-4 shrink-0 text-primary" />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-foreground">
              Market intelligence
            </span>
            {/* Never hidden, collapsed or not: a training-data run is a weaker
                claim than a live search, and that caveat must not be behind a
                click. */}
            {row.web_search_used ? (
              <span className="rounded-full border border-success/30 bg-success/10 px-2 py-0.5 text-xs font-medium text-success">
                Live web search
              </span>
            ) : (
              <span className="rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-xs font-medium text-warning">
                Training data only · verify before relying on it
              </span>
            )}
            {row.source_agent && (
              <span className="rounded-full border border-border px-2 py-0.5 text-xs text-muted-foreground">
                {row.source_agent}
              </span>
            )}
          </span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            {summary || 'Nothing recorded'} &middot; researched{' '}
            <span className="font-medium text-foreground">{formatDate(row.captured_at)}</span>
            {stale !== null && (
              <span className="text-warning"> &middot; {coarseAge(stale)} &middot; may be out of date</span>
            )}
          </span>
        </span>
        <ChevronDown
          className={cn('mt-0.5 h-4 w-4 shrink-0 text-muted-foreground transition-transform',
            open && 'rotate-180')}
        />
      </button>
      {enrichButton}
      </div>

      {open && (
      <div className="space-y-4 border-t border-border/60 px-4 pb-4 pt-3">

      {/* Research ran but Industry is still empty. Left unexplained this reads
          as a broken apply; in fact the agent returned prose ("Financial
          Services - NBFC; offers commercial finance, consumer loans...") and a
          description is not a field value, so it was refused rather than stored
          truncated. */}
      {!(accountIndustry ?? '').trim() && (
        <p className="rounded-lg border border-border bg-muted/30 px-2.5 py-2 text-xs text-muted-foreground">
          <span className="font-medium text-foreground">Industry not set.</span>{' '}
          This run didn&rsquo;t return a usable value for it &mdash; the agent gave a
          description rather than a short label, so nothing was written. Set it
          from <span className="font-medium text-foreground">Edit</span> if you know it.
        </p>
      )}

      {/* People LEFT, news RIGHT, sources full-width below (org layout request
          2026-08-19). Both halves are short lists that were previously stacked,
          so the panel ran long while half the width sat empty. Single column
          under lg: side-by-side lists of truncated titles are unreadable narrow. */}
      <div className="grid gap-4 lg:grid-cols-2 lg:items-start">
      {makers.length > 0 && (
        <Section icon={Users} title={`Decision-makers (${makers.length})`}>
          {/* Two lines per person: the name is what you scan for, the title is
              context. Running them together made five people read as one
              paragraph. */}
          <ul className="divide-y divide-border/60 overflow-hidden rounded-lg border border-border">
            {(showAllMakers ? makers : makers.slice(0, PREVIEW)).map((m, i) => (
              <li key={i} className="flex items-start gap-2 px-2.5 py-1.5">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-foreground">
                    {asText(m.name) || '—'}
                  </p>
                  {m.title && (
                    <p className="truncate text-xs text-muted-foreground" title={asText(m.title)}>
                      {asText(m.title)}
                    </p>
                  )}
                </div>
                <span className="mt-0.5 flex shrink-0 items-center gap-1.5">
                  {/* Already in the StaffMind -> say so instead of offering to add
                      them again. The matched name is in the tooltip so a wrong
                      match is inspectable rather than invisible. */}
                  {asText(m.name) && matched.get(i) ? (
                    <span
                      title={`Already a contact on this account as “${matched.get(i)?.name}”`}
                      className="inline-flex items-center gap-1 rounded-md border border-success/30 bg-success/10 px-1.5 py-0.5 text-xs font-medium text-success"
                    >
                      <UserCheck className="h-3 w-3" /> Contact
                    </span>
                  ) : onAddContact && asText(m.name) ? (
                    <button
                      type="button"
                      onClick={() => onAddContact({
                        name: asText(m.name), title: asText(m.title) || undefined,
                      })}
                      title={`Add ${asText(m.name)} as a contact on this account`}
                      aria-label={`Add ${asText(m.name)} as a contact`}
                      className="inline-flex items-center gap-1 rounded-md border border-border bg-card px-1.5 py-0.5 text-xs font-medium text-muted-foreground hover:border-primary/40 hover:text-primary"
                    >
                      <UserPlus className="h-3 w-3" /> Add
                    </button>
                  ) : null}
                  {m.source_url && (
                    <a
                      href={m.source_url} target="_blank" rel="noreferrer"
                      title={m.source_url}
                      aria-label={`Source for ${asText(m.name) || 'this person'}`}
                      className="text-muted-foreground hover:text-primary"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                </span>
              </li>
            ))}
          </ul>
          <MoreToggle
            hidden={makers.length - PREVIEW} expanded={showAllMakers}
            onToggle={() => setShowAllMakers((v) => !v)}
          />
        </Section>
      )}

      {news.length > 0 && (
        <Section icon={Newspaper} title={`Recent news (${news.length})`}>
          <ul className="space-y-1.5 text-xs">
            {(showAllNews ? news : news.slice(0, PREVIEW)).map((n, i) => {
              const text = asText(n.headline) || asText(n.title) || '—';
              const href = n.url;
              const meta = [asText(n.date), asText(n.source)].filter(Boolean).join(' · ');
              return (
                <li key={i}>
                  {href ? (
                    <a
                      href={href} target="_blank" rel="noreferrer" title={text}
                      className="line-clamp-2 text-primary hover:underline"
                    >
                      {text}
                    </a>
                  ) : (
                    <span className="line-clamp-2 text-foreground">{text}</span>
                  )}
                  {meta && <p className="mt-0.5 text-muted-foreground">{meta}</p>}
                </li>
              );
            })}
          </ul>
          <MoreToggle
            hidden={news.length - PREVIEW} expanded={showAllNews}
            onToggle={() => setShowAllNews((v) => !v)}
          />
        </Section>
      )}
      </div>

      {sources.length > 0 && (
        <Section icon={Search} title={`Sources (${sources.length})`}>
          {/* Chips, not a column of raw URLs: 17 links stacked vertically pushed
              the rest of the record off screen, and the URL text is not what a
              reader judges a source by. The full URL stays on the link. */}
          <div className="flex flex-wrap gap-1.5">
            {(showAllSources ? sources : sources.slice(0, SOURCE_PREVIEW)).map((u, i) => {
              const url = asText(u);
              const site = siteOf(url);
              // Two chips reading "prnewswire.com" are two DIFFERENT articles,
              // but they look like a rendering bug. Where a site appears more
              // than once, add a path hint so each chip is distinguishable.
              const label = domainCounts.get(site)! > 1
                ? `${site}${pathHint(url)}`
                : site;
              return (
                <a
                  key={i} href={url} target="_blank" rel="noreferrer" title={url}
                  className="inline-flex max-w-[15rem] items-center gap-1 rounded-full border border-border bg-card px-2 py-0.5 text-xs text-foreground hover:border-primary/50 hover:text-primary"
                >
                  <span className="truncate">{label}</span>
                  <ExternalLink className="h-2.5 w-2.5 shrink-0 opacity-60" />
                </a>
              );
            })}
          </div>
          <MoreToggle
            hidden={sources.length - SOURCE_PREVIEW} expanded={showAllSources}
            onToggle={() => setShowAllSources((v) => !v)}
          />
        </Section>
      )}

      {/* PREVIOUS RUNS. A re-enrich overwrites what this panel shows, so the
          panel alone cannot answer "has anyone researched this before, and did
          we accept it?" - a run someone reviewed and DECLINED left no trace
          here at all, and the next reader would re-run it and re-decide from
          scratch. This is the trail: one line per run, newest first.

          No confidence figure appears (F-15/H-3: the platform's confidence is
          three constants derived from stop_reason, so it is not calibrated and
          is displayed nowhere). Provider is named only when the run came from
          the MOCK provider - a mock run is not research, and a reader comparing
          two runs must not mistake one for the other (rule 3). */}
      <div className="border-t border-border/60 pt-3">
        <button
          type="button"
          aria-expanded={runsOpen}
          onClick={() => {
            const next = !runsOpen;
            setRunsOpen(next);
            if (next && runs === null && !runsFailed) {
              Decisions.history('AGT-01', 'accounts', accountId, 10)
                .then((rows) => setRuns((rows as unknown as RunRow[]) ?? []))
                // NOT an empty history: "never run before" and "we could not
                // read the history" are different claims.
                .catch(() => setRunsFailed(true));
            }
          }}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
        >
          <History className="h-3.5 w-3.5" />
          Previous runs
          <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', runsOpen && 'rotate-180')} />
        </button>
        {runsOpen && (
          <div className="mt-2 text-xs">
            {runsFailed ? (
              <p className="text-destructive">Couldn&apos;t load the run history.</p>
            ) : runs === null ? (
              <p className="inline-flex items-center gap-1.5 text-muted-foreground">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading&hellip;
              </p>
            ) : runs.length === 0 ? (
              <p className="text-muted-foreground">No runs recorded.</p>
            ) : (
              <>
                <ul className="divide-y divide-border/60 overflow-hidden rounded-lg border border-border">
                  {runs.map((r) => (
                    <li key={r.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 px-2.5 py-1.5">
                      <span className="font-medium text-foreground">{formatDate(r.created_at)}</span>
                      <span className="text-muted-foreground">
                        {RUN_OUTCOME[r.hitl_status] ?? r.hitl_status}
                      </span>
                      {r.llm_provider === 'mock' && (
                        <span className="rounded-full border border-warning/30 bg-warning/10 px-1.5 py-0.5 font-medium text-warning">
                          mock provider &middot; not real research
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
                {runs.length === 1 && (
                  <p className="mt-1.5 text-muted-foreground">This is the only run on record.</p>
                )}
                {runs.length >= 10 && (
                  <p className="mt-1.5 text-muted-foreground">
                    Showing the 10 most recent. The full trail is in the audit log.
                  </p>
                )}
              </>
            )}
          </div>
        )}
      </div>
      </div>
      )}
    </section>
  );
};

export default AccountIntelligencePanel;
