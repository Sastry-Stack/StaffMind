/**
 * About the prospect (a lead's or a contact's brief): Role, Before this, Talks
 * about, Recent posts, Reason for the conversation, In common, Contact with us
 * so far — in that order, and ONLY the rows the server sent. A row with
 * nothing in it is an absent key (research_rules.prospect_card), so a source
 * that is not wired (LinkedIn, ZoomInfo) produces no row and no placeholder.
 *
 * The reason is always Likely and names the items it rests on. "In common"
 * shows only what our records can prove: our customers who are theirs.
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

import type { AboutProspect, BriefItem, BriefKind, BriefOut, ResearchSource } from '@/lib/api/endpoints';

import { BriefCard, Tag, cardActionClass } from './BriefCard';
import { RECORD_NOUN, joinAnd, recordHref, shortDate } from './format';
import { SourceLink } from './SourceLink';

const Row = ({ label, runId, children }: { label: string; runId?: string | null; children: ReactNode }) => (
  <div
    data-prospect-row={label}
    data-run-id={runId ?? undefined}
    className="grid gap-1 border-b border-border py-2.5 pr-2 last:border-b-0 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-x-4"
  >
    <div className="pt-0.5 text-xs font-medium text-muted-foreground">{label}</div>
    <div className="flex min-w-0 flex-col gap-1 break-words text-sm text-foreground">{children}</div>
  </div>
);

/** Each distinct source once, in the order first met. */
const Sources = ({ sources }: { sources: ResearchSource[] }) => {
  const seen = new Set<string>();
  const unique = sources.filter((s) => (seen.has(s.url) ? false : (seen.add(s.url), true)));
  return (
    <div className="flex flex-wrap gap-x-3">
      {unique.map((s) => <SourceLink key={s.url} source={s} />)}
    </div>
  );
};

const years = (from: string | number | null, to: string | number | null) =>
  [from, to].filter((y) => y !== null && y !== '').join(' – ');

const Post = ({ item }: { item: BriefItem }) => (
  <li className="flex flex-col gap-0.5">
    <span>{item.headline}</span>
    <span className="flex flex-wrap items-baseline gap-x-2">
      <SourceLink source={item.source} />
      {item.confirmation_label && <span className="text-xs text-muted-foreground">{item.confirmation_label}</span>}
    </span>
  </li>
);

/** Ends with a full stop (for text after a colon). */
const ending = (text: string) => {
  const t = text.trim();
  return /[.!?]$/.test(t) ? t : `${t}.`;
};

/** A sentence on its own: capital first, full stop last. */
const sentence = (text: string) => {
  const t = ending(text);
  return `${t.charAt(0).toUpperCase()}${t.slice(1)}`;
};

/** What the card says when it has no rows: honest about why, by the run's
 *  status — a failed check WAS looked for, so it never reads "not looked for". */
const emptyLine = (name: string, run: BriefOut['person_run']): string => {
  if (!run) return 'This person has not been looked up yet.';
  switch (run.status) {
    case 'queued':
    case 'running':
      return 'Looking this person up now.';
    case 'failed':
      return `The check on this person could not be completed${run.note ? `: ${ending(run.note)}` : '.'}`;
    case 'capped':
      return 'The research budget is reached, so this person was not looked up.';
    case 'skipped':
      return run.note ? `Not looked for: ${ending(run.note)}` : 'Not looked for.';
    case 'done':
      // A done run may end early on purpose ("Not looked for: no company is known…").
      return run.note ? sentence(run.note) : `Nothing found about ${name} in public, professional sources.`;
    default:
      return run.note ? sentence(run.note) : 'This person has not been looked up yet.';
  }
};

export const AboutProspectCard = ({ kind, recordId, name, prospect, personRun = null }: {
  kind: BriefKind;
  recordId: string;
  name: string;
  prospect: AboutProspect;
  personRun?: BriefOut['person_run'];
}) => {
  const noun = RECORD_NOUN[kind];
  const { role, before_this, talks_about, posts, reason, in_common, contact_so_far } = prospect;
  const empty = !role && !before_this && !talks_about && !posts && !reason && !in_common && !contact_so_far;

  return (
    <BriefCard
      title="About the prospect"
      meta={name}
      action={<Link to={recordHref(kind, recordId)} className={cardActionClass}>{`Open the ${noun}`}</Link>}
    >
      {empty ? (
        <p className="text-sm text-muted-foreground">{emptyLine(name, personRun)}</p>
      ) : (
        <div>
          {role && (
            <Row label="Role" runId={role.run_id}>
              <span>
                {role.value}
                {role.role_since && ` since ${role.role_since.value}`}
                {role.reports_to && `; reports to ${role.reports_to.value}`}
              </span>
              <Sources sources={[role.source, role.role_since?.source, role.reports_to?.source].filter((s): s is ResearchSource => !!s)} />
            </Row>
          )}
          {before_this && (
            <Row label="Before this" runId={before_this[0]?.run_id}>
              <ul className="flex flex-col gap-1.5">
                {before_this.map((e, i) => (
                  <li key={i} className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-2">
                    <span className="text-xs text-muted-foreground">{years(e.from, e.to)}</span>
                    <span>{[e.title, e.org].filter(Boolean).join(', ')}</span>
                  </li>
                ))}
              </ul>
              <Sources sources={before_this.map((e) => e.source)} />
            </Row>
          )}
          {talks_about && (
            <Row label="Talks about">
              {talks_about.chips && (
                <span className="flex flex-wrap gap-1.5">
                  {talks_about.chips.map((c) => <Tag key={c}>{c}</Tag>)}
                </span>
              )}
              {talks_about.source && <Sources sources={[talks_about.source]} />}
              {talks_about.latest && <ul><Post item={talks_about.latest} /></ul>}
            </Row>
          )}
          {posts && (
            <Row label="Recent posts">
              <ul className="flex flex-col gap-1.5">
                {posts.map((p) => <Post key={p.id} item={p} />)}
              </ul>
            </Row>
          )}
          {reason && (
            <Row label="Reason for the conversation">
              <span className="flex flex-wrap items-baseline gap-1.5">
                <Tag tone="plain">Likely</Tag>
                <span>{reason.text}</span>
              </span>
              {reason.rests_on_headlines.length > 0 && (
                <span className="text-xs text-muted-foreground">{`Rests on: ${joinAnd(reason.rests_on_headlines)}`}</span>
              )}
            </Row>
          )}
          {in_common && (
            <Row label="In common">
              <ul className="flex flex-col gap-1">
                {in_common.customers.map((c) => (
                  <li key={c.account_id}>
                    <Link to={recordHref('accounts', c.account_id)} className="font-medium underline-offset-2 hover:underline">{c.name}</Link>
                    {' is our customer and theirs.'}
                  </li>
                ))}
              </ul>
              <span className="text-xs text-muted-foreground">Our records, joined to what research found</span>
            </Row>
          )}
          {contact_so_far && (
            <Row label="Contact with us so far">
              <span>{`${contact_so_far.count} ${contact_so_far.count === 1 ? 'activity' : 'activities'} in our records`}</span>
              <ul className="flex flex-col gap-0.5">
                {contact_so_far.last.map((a) => (
                  <li key={a.id} className="text-xs text-muted-foreground">
                    {[a.subject || a.type, shortDate(a.occurred_at)].filter(Boolean).join(' · ')}
                  </li>
                ))}
              </ul>
              <span className="text-xs text-muted-foreground">Our records</span>
            </Row>
          )}
        </div>
      )}
      <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
        Sources about a person: the company's own announcements, event programmes and public posts.
      </p>
    </BriefCard>
  );
};

export default AboutProspectCard;
