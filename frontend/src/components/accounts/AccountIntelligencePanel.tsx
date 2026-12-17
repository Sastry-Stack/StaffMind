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

const STALE_AFTER_DAYS = 90;

const ageInDays = (iso: string | null): number | null => {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  return Math.floor((Date.now() - t) / 86_400_000);
};

const coarseAge = (days: number): string => {
  if (days < 1) return 'today';
  if (days < 45) return `${days} day${days === 1 ? '' : 's'} ago`;
  const months = Math.round(days / 30);
  if (months < 18) return `${months} month${months === 1 ? '' : 's'} ago`;
  return `over a year ago`;
};

const NAME_NOISE = new Set([
  'mr', 'mrs', 'ms', 'miss', 'dr', 'prof', 'sir',
  'jr', 'sr', 'ii', 'iii', 'iv', 'phd', 'mba', 'cpa', 'cfa',
]);

export const nameTokens = (raw: string): string[] =>
  raw
    .normalize('NFKD').replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter((t) => t && !NAME_NOISE.has(t));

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

const RUN_OUTCOME: Record<string, string> = {
  approved: 'Accepted',
  rejected: 'Declined',
  pending: 'Awaiting review',
  overridden: 'Edited, then accepted',
  expired: 'Expired unreviewed',
};

type RunRow = {
  id: string;
  created_at: string;
  hitl_status: string;
  llm_provider: string;
};

const PREVIEW = 3;
const SOURCE_PREVIEW = 8;

export const AccountIntelligencePanel = ({
  accountId, reloadKey = 0, onEnrich, enriching = false, onAddContact,
  existingContacts, accountIndustry,
}: {
  accountId: string;
  reloadKey?: number;
  onEnrich?: () => void;
  enriching?: boolean;
  onAddContact?: (person: { name: string; title?: string }) => void;
  existingContacts?: Contact[];
  accountIndustry?: string | null;
}) => {
  const settings = useOrgSettings();
  const settingsReady = settings.status === 'ok' || settings.status === 'partial';
  const researchEnabled = settingsReady && settings.data.research_available === true;
  const [row, setRow] = useState<AccountIntelligenceRow | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [showAllMakers, setShowAllMakers] = useState(false);
  const [showAllNews, setShowAllNews] = useState(false);
  const [showAllSources, setShowAllSources] = useState(false);
  const [open, setOpen] = useState(false);
  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [runsOpen, setRunsOpen] = useState(false);
  const [runsFailed, setRunsFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setFailed(false);
    setShowAllMakers(false);
    setShowAllNews(false);
    setShowAllSources(false);
    setRuns(null);
    setRunsOpen(false);
    setRunsFailed(false);
    setOpen(reloadKey > 0);
    AccountsApi.intelligence(accountId)
      .then((r) => { if (!cancelled) setRow(r); })
      .catch(() => { if (!cancelled) setFailed(true); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [accountId, reloadKey]);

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
  const matched = new Map<number, Contact | null>(
    makers.map((m, i) => [i, matchExistingContact(asText(m.name), existingContacts)]),
  );
  const alreadyContacts = [...matched.values()].filter(Boolean).length;
  const news = [...(row.recent_news ?? [])].sort((a, b) => {
    const ta = Date.parse(asText(a.date));
    const tb = Date.parse(asText(b.date));
    if (Number.isNaN(ta) && Number.isNaN(tb)) return 0;
    if (Number.isNaN(ta)) return 1;
    if (Number.isNaN(tb)) return -1;
    return tb - ta;
  });
  const domainCounts = (row.sources ?? []).reduce((m, u) => {
    const d = siteOf(asText(u));
    return m.set(d, (m.get(d) ?? 0) + 1);
  }, new Map<string, number>());

  const age = ageInDays(row.captured_at);
  const stale = age !== null && age > STALE_AFTER_DAYS ? age : null;
  const summary = [
    makers.length ? `${makers.length} decision-maker${makers.length === 1 ? '' : 's'}` : null,
    news.length ? `${news.length} news item${news.length === 1 ? '' : 's'}` : null,
    sources.length ? `${sources.length} source${sources.length === 1 ? '' : 's'}` : null,
  ].filter(Boolean).join(' · ');

  return (
    <section className="rounded-xl border border-border bg-card shadow-card">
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

      {!(accountIndustry ?? '').trim() && (
        <p className="rounded-lg border border-border bg-muted/30 px-2.5 py-2 text-xs text-muted-foreground">
          <span className="font-medium text-foreground">Industry not set.</span>{' '}
          This run didn&rsquo;t return a usable value for it &mdash; the agent gave a
          description rather than a short label, so nothing was written. Set it
          from <span className="font-medium text-foreground">Edit</span> if you know it.
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-2 lg:items-start">
      {makers.length > 0 && (
        <Section icon={Users} title={`Decision-makers (${makers.length})`}>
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
          <div className="flex flex-wrap gap-1.5">
            {(showAllSources ? sources : sources.slice(0, SOURCE_PREVIEW)).map((u, i) => {
              const url = asText(u);
              const site = siteOf(url);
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
