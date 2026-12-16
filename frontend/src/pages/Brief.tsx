/**
 * The brief: a record's own fields and its research, side by side — one page,
 * one layout, three cases (account, lead, contact). The sections come in the
 * same order for every kind; only the person slot differs: People we know there
 * for an account, About the prospect for a lead or a contact.
 *
 * Record data first, prose on demand: the header, the researched line and the
 * cards lead; the written Summary opens in the shared AiInsightsDrawer. Every
 * researched value is cited (SourceLink, quote on hover). Research never writes
 * the record — the only write is a person's Use this, through the record's own
 * service on the server.
 *
 * While a run (the company's or the person's) is queued or running the page
 * refetches every 5 s; it marks the
 * brief viewed once, after the first successful load, and keeps that load's
 * "new since you last looked" for the rest of the visit (marking it viewed
 * resets the server's list).
 */
import { useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Loader2, Printer, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';

import type { AiInsightsDrawerHandle } from '@/components/enterprise';
import { AboutCompanyCard } from '@/components/research/AboutCompanyCard';
import { AboutProspectCard } from '@/components/research/AboutProspectCard';
import { AtAGlanceStrip } from '@/components/research/AtAGlanceStrip';
import { BriefSummaryDrawer } from '@/components/research/BriefSummaryDrawer';
import { CappedNote } from '@/components/research/CappedNote';
import { CompetitorsCard } from '@/components/research/CompetitorsCard';
import { KeyFigures } from '@/components/research/KeyFigures';
import { NewsCard } from '@/components/research/NewsCard';
import { PeopleWeKnowCard } from '@/components/research/PeopleWeKnowCard';
import { ResearchedLine } from '@/components/research/ResearchedLine';
import { RECORD_NOUN, STATUS_LABELS, initials, joinAnd, recordHref } from '@/components/research/format';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { Button } from '@/components/ui/button';
import useDocumentTitle from '@/hooks/useDocumentTitle';
import { Research, type BriefFact, type BriefKind, type BriefOut } from '@/lib/api/endpoints';
import { apiErrorBody, formatApiError } from '@/lib/api/formatError';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';

const KINDS: readonly BriefKind[] = ['accounts', 'leads', 'contacts'];
const LIST_LABEL: Record<BriefKind, string> = { accounts: 'Accounts', leads: 'Leads', contacts: 'Contacts' };
/** How often an open brief asks again while its run is queued or running. */
export const BRIEF_POLL_MS = 5000;

const inFlight = (status: string) => status === 'queued' || status === 'running';

const RunState = ({ run }: { run: BriefOut['run'] }) => {
  if (inFlight(run.status)) {
    return (
      <p className="inline-flex items-center gap-1.5 text-xs text-muted-foreground" data-run-id={run.id}>
        <Loader2 className="h-3 w-3 animate-spin" /> Checking now; this page updates when the check finishes.
      </p>
    );
  }
  if (run.status === 'failed') {
    return (
      <p role="status" className="text-xs text-destructive" data-run-id={run.id}>
        {`The last check could not be completed${run.note ? `: ${run.note}` : '.'}`}
      </p>
    );
  }
  return null;
};

const BriefBody = ({ kind, id, brief, retry }: {
  kind: BriefKind;
  id: string;
  brief: BriefOut;
  retry: () => Promise<unknown>;
}) => {
  const noun = RECORD_NOUN[kind];
  const summaryRef = useRef<AiInsightsDrawerHandle>(null);
  const [checking, setChecking] = useState(false);
  const [busyField, setBusyField] = useState<string | null>(null);
  // "New since you last looked", as the first load of this visit saw it.
  const [newIds, setNewIds] = useState<Set<string>>(() => new Set(brief.news.new_ids));
  useEffect(() => {
    setNewIds((prev) => (brief.news.new_ids.every((n) => prev.has(n))
      ? prev : new Set([...prev, ...brief.news.new_ids])));
  }, [brief.news.new_ids]);

  const running = inFlight(brief.run.status);
  const isAccount = kind === 'accounts';

  const checkAgain = async () => {
    setChecking(true);
    try {
      await Research.check(kind, id);
      toast.success('Checking again now');
    } catch (err) {
      toast.error(formatApiError(err));
    } finally {
      setChecking(false);
      void retry();
    }
  };

  // Talent Solutions: Use this never replaces a value the user typed without
  // asking. The server answers USE_THIS_NEEDS_CONFIRM with both values; this
  // holds them while the shared confirm dialog asks.
  const [replacing, setReplacing] = useState<
    { fact: BriefFact; current: string; next: string; label: string } | null
  >(null);

  const useThis = async (fact: BriefFact, replace = false) => {
    if (!fact.id) {
      toast.error('This value cannot be copied; reload the brief.');
      return;
    }
    setBusyField(fact.field);
    let asked = false;
    try {
      // `replace` is sent only once the person agreed, so an ordinary Use this
      // (and every Services one) sends exactly what it always did.
      await Research.useThis(kind, id, replace ? { fact_id: fact.id, replace: true } : { fact_id: fact.id });
      toast.success(`Copied onto the ${noun}`);
    } catch (err) {
      const body = apiErrorBody(err);
      if (body?.code === 'USE_THIS_NEEDS_CONFIRM' && !replace) {
        asked = true;
        const row = brief.about_company.rows.find((r) => r.field === fact.field);
        setReplacing({
          fact,
          current: String(body.details.current ?? ''),
          next: String(body.details.new ?? fact.value),
          label: row?.label ?? fact.field,
        });
      } else {
        toast.error(formatApiError(err));
      }
    } finally {
      setBusyField(null);
      if (!asked) void retry();
    }
  };

  const { status, owner, company } = brief.record;
  const who = [
    !isAccount && company ? company : null,
    status ? (STATUS_LABELS[status] ?? status) : null,
    owner ? `Owner: ${owner}` : null,
  ].filter(Boolean);

  return (
    <div className="space-y-4">
      <header className="space-y-3">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          <Link to={`/${kind}`} className="hover:text-foreground hover:underline">{LIST_LABEL[kind]}</Link>
          <span aria-hidden>/</span>
          <Link to={recordHref(kind, id)} className="hover:text-foreground hover:underline">{brief.record.name}</Link>
          <span aria-hidden>/</span>
          <span className="text-foreground">Brief</span>
        </nav>
        <div className="flex flex-wrap items-start gap-3">
          <span aria-hidden className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-sm font-semibold text-primary">
            {initials(brief.record.name)}
          </span>
          <div className="min-w-0 flex-1">
            <h1 className="text-xl font-semibold text-foreground">{`Brief: ${brief.record.name}`}</h1>
            <p className="flex flex-wrap gap-x-2 text-sm text-muted-foreground">
              {who.map((w, i) => <span key={i}>{i > 0 && <span aria-hidden className="mr-2">·</span>}{w}</span>)}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 print:hidden">
            <Button asChild variant="outline" size="sm">
              <Link to={recordHref(kind, id)}>{`Open the ${noun}`}</Link>
            </Button>
            <Button variant="outline" size="sm" onClick={checkAgain} disabled={checking || running}>
              {checking || running
                ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                : <RefreshCw className="mr-1.5 h-3.5 w-3.5" />}
              Check again now
            </Button>
            <Button variant="outline" size="sm" onClick={() => summaryRef.current?.open()}>Summary</Button>
            <Button variant="outline" size="icon" className="h-9 w-9" aria-label="Print" title="Print" onClick={() => window.print()}>
              <Printer className="h-4 w-4" />
            </Button>
          </div>
        </div>
        {/* Under the name, aligned with it (past the 2.5rem mark + 0.75rem gap). */}
        <div className="sm:pl-[3.25rem]"><KeyFigures figures={brief.key_figures ?? []} /></div>
        <div className="space-y-1.5">
          {brief.researched
            ? <ResearchedLine line={brief.researched} kind={kind} />
            : !running && <p className="text-xs text-muted-foreground">{`This ${noun} has not been researched yet.`}</p>}
          <RunState run={brief.run} />
          {brief.services_missing.length > 0 && (
            <p className="text-xs text-muted-foreground">
              {`Not looked in, because it is not connected: ${joinAnd(brief.services_missing)}.`}
            </p>
          )}
          {brief.capped && <CappedNote capped={brief.capped} />}
        </div>
      </header>

      <div data-brief-section="at_a_glance"><AtAGlanceStrip slots={brief.at_a_glance} /></div>

      <div className="grid gap-4 xl:grid-cols-2 [&>*]:min-w-0">
        <div data-brief-section="about_company">
          <AboutCompanyCard
            kind={kind} recordId={id} about={brief.about_company} onUseThis={useThis}
            busyField={busyField} runNote={brief.run.note} accountId={brief.record.account_id ?? null}
          />
        </div>
        <div data-brief-section="person">
          {isAccount ? (
            <PeopleWeKnowCard
              people={brief.people?.known ?? []} found={brief.people?.found ?? []}
              accountId={id} accountName={brief.record.name} onAdded={() => void retry()}
            />
          ) : (
            <AboutProspectCard
              kind={kind} recordId={id} name={brief.record.name}
              prospect={brief.about_prospect ?? {}} personRun={brief.person_run ?? null}
            />
          )}
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-2 [&>*]:min-w-0">
        <div data-brief-section="competitors">
          <CompetitorsCard
            kind={kind} recordId={id} companyName={isAccount ? brief.record.name : (company ?? brief.record.name)}
            competitors={brief.competitors} onChanged={() => void retry()}
          />
        </div>
        <div data-brief-section="news">
          <NewsCard kind={kind} recordId={id} news={brief.news} newIds={newIds} />
        </div>
      </div>

      <BriefSummaryDrawer ref={summaryRef} kind={kind} recordId={id} />

      <ConfirmActionDialog
        open={replacing !== null}
        onClose={() => setReplacing(null)}
        title={`Replace ${replacing?.label ?? 'this value'}?`}
        message={
          replacing && (
            <span className="space-y-2">
              <span className="block">
                {`This ${noun} already has `}<b>{replacing.current}</b>{'.'}
              </span>
              <span className="block">
                {'Replace it with '}<b>{replacing.next}</b>{' from research?'}
              </span>
              <span className="block text-xs text-muted-foreground">
                {`Source: ${replacing.fact.source.title || replacing.fact.source.url}`}
              </span>
            </span>
          )
        }
        confirmLabel="Replace"
        onConfirm={async () => {
          if (replacing) await useThis(replacing.fact, true);
        }}
      />
    </div>
  );
};

const Brief = () => {
  const params = useParams<{ kind: string; id: string }>();
  const kind = KINDS.includes(params.kind as BriefKind) ? (params.kind as BriefKind) : null;
  const id = params.id ?? '';
  useDocumentTitle('Brief');

  const state = useRemoteData<BriefOut>(
    ['research', 'brief', kind ?? 'none', id],
    () => Research.brief(kind as BriefKind, id),
    { isEmpty: () => false, enabled: kind !== null && id !== '' },
  );
  const data = state.status === 'ok' || state.status === 'partial' ? state.data : null;

  // The latest retry, so the interval below never calls a stale one.
  const retryRef = useRef(state.retry);
  retryRef.current = state.retry;

  const running = data !== null
    && (inFlight(data.run.status) || (data.person_run != null && inFlight(data.person_run.status)));
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => { void retryRef.current(); }, BRIEF_POLL_MS);
    return () => clearInterval(t);
  }, [running]);

  // Viewed once, after the first successful load; a failed mark is tried again
  // on the next load rather than dropped.
  const viewedRef = useRef(false);
  useEffect(() => {
    if (data === null || kind === null || viewedRef.current) return;
    viewedRef.current = true;
    Research.viewed(kind, id).catch(() => { viewedRef.current = false; });
  }, [data, kind, id]);

  if (kind === null) {
    return <p className="text-sm text-muted-foreground">There is no brief for this kind of record.</p>;
  }
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No brief here"
      emptyMessage="Company research is off for your organization, or this record is not one you can open."
    >
      {(b) => <BriefBody kind={kind} id={id} brief={b} retry={state.retry} />}
    </RemoteBoundary>
  );
};

export default Brief;
