/**
 * Agent Ops · Autonomous Ops — the nightly review of the whole book.
 *
 * Surfaces the EXISTING /operations/latest (MVP-5): the composed review + its
 * escalations, verbatim. Time-independent (it's the single latest cycle), so
 * the header shows the review's real "as of" timestamp instead of a window
 * picker. Leadership-gated server-side.
 */
import { AlertTriangle, Sparkles, Moon } from 'lucide-react';
import { Markdown } from '@/lib/markdown';
import { EvidencePill } from '@/components/enterprise';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { Operations, type OperationsReview, type OperationsEscalation } from '@/lib/api/endpoints';
import { AgentOpsHeader, asOfStamp } from './shared';

const SEV_TONE: Record<string, string> = {
  critical: 'bg-destructive/10 text-destructive border-destructive/30',
  high: 'bg-destructive/10 text-destructive border-destructive/30',
  warning: 'bg-warning/10 text-warning border-warning/30',
  medium: 'bg-warning/10 text-warning border-warning/30',
  info: 'bg-info/10 text-info border-info/30',
  low: 'bg-info/10 text-info border-info/30',
};

const AutonomousOps = () => {
  const state = useRemoteData<OperationsReview>(
    ['agent-ops', 'autonomous-ops'],
    Operations.latest,
    { isEmpty: (d) => !d || !d.available },
  );

  return (
    <div className="space-y-6">
      <AgentOpsHeader
        title="Autonomous Ops"
        description="A nightly review of the whole book that escalates anything needing a person's decision."
        showPicker={false}
      />
      <RemoteBoundary
        state={state}
        loadingRows={4}
        emptyTitle="No autonomous cycle yet"
        emptyMessage="The nightly operations cycle runs after the revenue snapshot. Once it has run for your org, its review and escalations appear here."
      >
        {(d) => <Review review={d} />}
      </RemoteBoundary>
    </div>
  );
};

const Review = ({ review }: { review: OperationsReview }) => {
  const escalations = review.escalations ?? [];
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-primary/10 px-2.5 py-1 font-medium text-primary">
          <Moon className="h-3.5 w-3.5" /> {review.trigger === 'on_demand' ? 'On-demand cycle' : 'Nightly cycle'}
        </span>
        {review.fiscal_year != null && <span>FY {review.fiscal_year}</span>}
        <span>{asOfStamp(review.as_of)}</span>
      </div>

      {/* The composed narrative (verbatim from the Revenue Controller et al.). */}
      {review.narrative && (
        <div className="rounded-xl border border-border bg-card p-5 shadow-card">
          <div className="mb-2 flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" />
            <h3 className="text-sm font-semibold">What the review found</h3>
          </div>
          <Markdown text={review.narrative} className="text-sm leading-relaxed text-foreground/90" />
        </div>
      )}

      {/* Escalations — real, capped, each with why + evidence. */}
      <div>
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-sm font-semibold">Escalations</h3>
          <span className="text-xs text-muted-foreground">{escalations.length} this cycle</span>
        </div>
        {escalations.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border bg-card px-6 py-10 text-center">
            <p className="text-sm font-medium">Nothing needed a human this cycle</p>
            <p className="mt-1 text-xs text-muted-foreground">The organization ran clean — no threshold was breached.</p>
          </div>
        ) : (
          <div className="space-y-3">
            {escalations.map((e, i) => <EscalationCard key={e.code ?? i} esc={e} />)}
          </div>
        )}
      </div>

      {review.evidence_refs?.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-muted-foreground">Sources:</span>
          {review.evidence_refs.slice(0, 12).map((ref, i) => (
            <EvidencePill key={i} source="snapshot" cite={ref} showIcon={false} />
          ))}
        </div>
      )}
    </div>
  );
};

const EscalationCard = ({ esc }: { esc: OperationsEscalation }) => {
  const sev = (esc.severity ?? 'info').toLowerCase();
  const tone = SEV_TONE[sev] ?? SEV_TONE.info;
  return (
    <div className="rounded-xl border border-border bg-card p-4 shadow-card">
      <div className="flex items-start gap-3">
        <div className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border ${tone}`}>
          <AlertTriangle className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium capitalize ${tone}`}>{sev}</span>
            {esc.code && <span className="font-mono text-[11px] text-muted-foreground">{esc.code}</span>}
            {(esc.audience ?? []).map((a) => (
              <span key={a} className="rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">{a}</span>
            ))}
          </div>
          {esc.why && <p className="mt-2 text-sm text-foreground/90">{esc.why}</p>}
          {esc.suggested_action && (
            <p className="mt-1.5 text-sm text-muted-foreground"><span className="font-medium text-foreground">Suggested:</span> {esc.suggested_action}</p>
          )}
          {esc.expected_outcome && (
            <p className="mt-1 text-xs text-muted-foreground">Expected outcome: {esc.expected_outcome}</p>
          )}
          {(esc.evidence ?? []).length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {(esc.evidence ?? []).slice(0, 8).map((ref, i) => (
                <EvidencePill key={i} source="snapshot" cite={ref} showIcon={false} />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default AutonomousOps;
