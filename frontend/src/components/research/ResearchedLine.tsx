/**
 * "found by Researcher · via Exa, SEC EDGAR and Claude · Researched when
 * the account was added, Thursday 29 October at 18:40 · 16 sources · Spent on
 * this company this month: $0.84 (Exa $0.52, Claude $0.32); counts toward its
 * cost of acquisition".
 *
 * The money is leadership only, and the SERVER decides that: a rep's line
 * arrives with `spend: null` and ends at the source count. This component just
 * renders what it gets — it never decides who may see money.
 */
import type { BriefKind, ResearchedLine as Line } from '@/lib/api/endpoints';

import { joinAnd, longWhen, money, triggerPhrase } from './format';

export const ResearchedLine = ({ line, kind = 'accounts' }: {
  /** Carries `run_id`, the done run it describes (no AI-labelled element
   *  without a run reference). */
  line: Line;
  kind?: BriefKind;
}) => {
  const when = longWhen(line.when.at);
  const spend = line.spend;
  const split = spend
    ? Object.entries(spend.by_service).map(([s, v]) => `${s} ${money(v)}`).join(', ')
    : '';
  return (
    <p data-run-id={line.run_id} className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-muted-foreground">
      <span className="font-medium text-foreground">found by {line.found_by}</span>
      {line.via.length > 0 && <><span aria-hidden>·</span><span>via {joinAnd(line.via)}</span></>}
      <span aria-hidden>·</span>
      <span>{triggerPhrase(line.when.trigger, kind)}{when ? `, ${when}` : ''}</span>
      <span aria-hidden>·</span>
      <span>{line.sources} {line.sources === 1 ? 'source' : 'sources'}</span>
      {spend && (
        <>
          <span aria-hidden>·</span>
          <span>
            {`Spent on this company this month: ${money(spend.total)}${split ? ` (${split})` : ''}; counts toward ${spend.counts_toward}`}
          </span>
          <span className="rounded border border-border px-1.5 py-0.5 text-xs">leadership only</span>
        </>
      )}
    </p>
  );
};

export default ResearchedLine;
