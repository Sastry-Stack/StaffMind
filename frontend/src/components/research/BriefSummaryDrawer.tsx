/**
 * Summary: the brief's written summary, on demand, in the shared
 * AiInsightsDrawer (record data first, prose one click away). The body mounts
 * only while the drawer is open, so the model is asked only when a person asks.
 *
 * A summary the model wrote carries its decision (`data-decision-id`); when
 * the server returns the plain read (no decision — capped, nothing researched
 * yet, or the model failed) it is labelled as the brief's own lines, never as
 * written by Researcher.
 */
import { forwardRef } from 'react';

import { AiInsightsDrawer, type AiInsightsDrawerHandle } from '@/components/enterprise';
import { Research, type BriefKind, type BriefSummary } from '@/lib/api/endpoints';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { Markdown } from '@/lib/markdown';

const SummaryBody = ({ kind, recordId }: { kind: BriefKind; recordId: string }) => {
  const state = useRemoteData<BriefSummary>(
    ['research', 'summary', kind, recordId],
    () => Research.summary(kind, recordId),
    { isEmpty: (d) => !d?.text },
  );
  return (
    <RemoteBoundary state={state} emptyTitle="No summary" emptyMessage="There is nothing on the brief to summarise yet.">
      {(s) => (
        <div data-decision-id={s.decision_id ?? undefined} className="flex flex-col gap-3">
          <p className="text-xs text-muted-foreground">
            {s.decision_id
              ? 'written by Researcher from the facts and news on this brief'
              : "The brief's own lines; no written summary is available right now."}
          </p>
          <Markdown text={s.text} className="text-sm" />
        </div>
      )}
    </RemoteBoundary>
  );
};

export const BriefSummaryDrawer = forwardRef<AiInsightsDrawerHandle, { kind: BriefKind; recordId: string }>(
  ({ kind, recordId }, ref) => (
    <AiInsightsDrawer ref={ref} hideTrigger title="Summary" description="Written from what this brief holds; the facts and their sources stay on the page.">
      <SummaryBody kind={kind} recordId={recordId} />
    </AiInsightsDrawer>
  ),
);
BriefSummaryDrawer.displayName = 'BriefSummaryDrawer';

export default BriefSummaryDrawer;
