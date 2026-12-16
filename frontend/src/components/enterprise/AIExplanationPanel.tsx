/**
 * AIExplanationPanel — the "why" behind an AI output.
 *
 * StaffMind never shows an unexplained number. This panel renders a score/decision
 * with the exact evidence factors that produced it (score = sum of factor
 * points — the explained-health pattern generalised), an optional narrative,
 * provenance, and the model behind it. Composes SectionPanel + EvidencePill +
 * tone. Presentational: the caller passes factors the backend computed; this
 * never derives a score or fabricates a factor.
 */
import * as React from 'react';
import { Sparkles } from 'lucide-react';
import { cn } from '@/lib/utils';
import { SectionPanel } from './SectionPanel';
import { Tone, toneClasses } from './tone';

export interface ExplanationFactor {
  label: React.ReactNode;
  /** Signed contribution (e.g. +6, -16). Optional for non-numeric factors. */
  points?: number;
  /** The evidence sentence for this factor. */
  evidence: React.ReactNode;
  tone?: Tone;
}

export interface AIExplanationPanelProps {
  title?: React.ReactNode;
  /** Headline score/value the factors explain. */
  score?: React.ReactNode;
  /** e.g. "healthy", "elevated risk". */
  band?: React.ReactNode;
  bandTone?: Tone;
  /** Optional narrative (LLM read / summary). */
  narrative?: React.ReactNode;
  factors?: ExplanationFactor[];
  /** Provenance chips (e.g. <EvidencePill>s) and/or model footer. */
  provenance?: React.ReactNode;
  /** Actions slot. */
  actions?: React.ReactNode;
  className?: string;
}

const FactorRow = ({ factor }: { factor: ExplanationFactor }) => {
  const hasPoints = typeof factor.points === 'number';
  const dir: Tone = factor.tone ?? (hasPoints ? (factor.points! >= 0 ? 'success' : 'destructive') : 'neutral');
  const c = toneClasses(dir);
  return (
    <div className="flex items-start justify-between gap-3 py-1.5">
      <div className="min-w-0">
        <p className="text-xs font-medium">{factor.label}</p>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{factor.evidence}</p>
      </div>
      {hasPoints && (
        <span className={cn('shrink-0 rounded-md px-1.5 py-0.5 text-xs font-semibold tabular-nums', c.soft, c.text)}>
          {factor.points! >= 0 ? '+' : ''}{factor.points}
        </span>
      )}
    </div>
  );
};

export const AIExplanationPanel = ({
  title = 'Why this',
  score,
  band,
  bandTone = 'neutral',
  narrative,
  factors,
  provenance,
  actions,
  className,
}: AIExplanationPanelProps) => {
  const bandClasses = toneClasses(bandTone);
  return (
    <SectionPanel title={title} icon={Sparkles} actions={actions} className={className}>
      {(score !== undefined || band !== undefined) && (
        <div className="mb-3 flex items-baseline gap-2">
          {score !== undefined && <span className="text-2xl font-semibold tabular-nums leading-none">{score}</span>}
          {band !== undefined && (
            <span className={cn('rounded-full px-2 py-0.5 text-xs font-medium', bandClasses.soft, bandClasses.text)}>
              {band}
            </span>
          )}
        </div>
      )}

      {narrative && <p className="mb-3 text-sm leading-relaxed text-foreground/90">{narrative}</p>}

      {factors && factors.length > 0 && (
        <div className="divide-y divide-border/60 rounded-md border border-border/60 px-3">
          {factors.map((f, i) => <FactorRow key={i} factor={f} />)}
        </div>
      )}

      {provenance && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-border pt-2">
          {provenance}
        </div>
      )}
    </SectionPanel>
  );
};

export default AIExplanationPanel;
