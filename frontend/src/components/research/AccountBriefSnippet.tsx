/**
 * The account page's slice of its brief: what the company does and its key
 * figures, each with its source, and a link to the whole brief. It reads the
 * read-only glance (`GET /research/brief/accounts/{id}/glance`), so viewing an
 * account never starts research; only opening the brief does.
 */
import { Link } from 'react-router-dom';
import { ArrowRight, Loader2, Search } from 'lucide-react';

import { Research, type AccountGlance } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';

import { KeyFigures } from './KeyFigures';
import { SourceLink } from './SourceLink';

export const AccountBriefSnippet = ({ accountId }: { accountId: string }) => {
  const state = useRemoteData<AccountGlance>(
    ['research', 'glance', accountId],
    () => Research.glance(accountId),
    { isEmpty: () => false },
  );
  const glance = state.status === 'ok' || state.status === 'partial' ? state.data : null;
  const hasContent = glance && (glance.what_they_do || glance.key_figures.length > 0);

  return (
    <section className="rounded-xl border border-border bg-card px-4 py-3 shadow-card" data-testid="account-brief-snippet">
      <div className="flex items-center gap-3">
        <p className="inline-flex flex-1 items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
          <Search aria-hidden className="h-3.5 w-3.5 text-primary" /> About the company
        </p>
        <Link
          to={`/brief/accounts/${accountId}`}
          className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-primary hover:underline"
        >
          Open the brief <ArrowRight aria-hidden className="h-3 w-3" />
        </Link>
      </div>
      {state.status === 'loading' && (
        <p className="mt-2 inline-flex items-center gap-1.5 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…
        </p>
      )}
      {(state.status === 'down' || state.status === 'forbidden') && (
        <p className="mt-2 text-xs text-destructive">Couldn&apos;t load what research found.</p>
      )}
      {glance && !hasContent && (
        <p className="mt-2 text-xs text-muted-foreground">
          {glance.researched ? 'Nothing found about the company yet.' : 'Not researched yet.'}
        </p>
      )}
      {glance?.what_they_do && (
        <div className="mt-2 flex flex-col gap-0.5">
          <p className="line-clamp-2 text-sm text-foreground">{glance.what_they_do.value}</p>
          <SourceLink source={glance.what_they_do.source} compact />
        </div>
      )}
      {glance && glance.key_figures.length > 0 && (
        <div className="mt-3"><KeyFigures figures={glance.key_figures} /></div>
      )}
    </section>
  );
};

export default AccountBriefSnippet;
