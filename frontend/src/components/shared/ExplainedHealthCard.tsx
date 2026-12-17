
import type { ReactNode } from 'react';
import { ArrowRight, HeartPulse, HelpCircle } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import type { HealthBand, HealthFactor, HealthRubricRow } from '@/lib/api/endpoints';

export type { HealthBand, HealthFactor, HealthRubricRow };

export const healthBandColor = (band: HealthBand) =>
  band === 'healthy' ? 'text-success'
  : band === 'watch' ? 'text-warning'
  : band === 'at_risk' ? 'text-destructive'
  : 'text-muted-foreground';

export const healthBandBg = (band: HealthBand) =>
  band === 'healthy' ? 'bg-card dark:bg-success/10 border-success/20'
  : band === 'watch' ? 'bg-card dark:bg-warning/10 border-warning/20'
  : band === 'at_risk' ? 'bg-card dark:bg-destructive/10 border-destructive/20'
  : 'bg-card border-border';

export const healthBandBar = (band: HealthBand) =>
  band === 'healthy' ? 'bg-success'
  : band === 'watch' ? 'bg-warning'
  : band === 'at_risk' ? 'bg-destructive'
  : 'bg-muted-foreground';

export const healthBandLabel: Record<HealthBand, string> = {
  healthy: 'Healthy',
  watch: 'Watch',
  at_risk: 'At risk',
  unestablished: 'Not established',
};

export const humanizeHealthCode = (code: string): string => {
  const words = code.replace(/_/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

const RubricPopover = ({ title, rubric, maxScore }: {
  title: string;
  rubric: HealthRubricRow[];
  maxScore?: number;
}) => (
  <Popover>
    <PopoverTrigger asChild>
      <button
        type="button"
        title="How is this scored?"
        aria-label={`How is ${title} calculated?`}
        className="ml-auto inline-flex shrink-0 items-center rounded-md p-1 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      >
        <HelpCircle className="h-3.5 w-3.5" />
      </button>
    </PopoverTrigger>
    <PopoverContent align="end" className="w-80 text-xs">
      <p className="mb-2 text-sm font-semibold">How {title.toLowerCase()} works</p>
      <p className="mb-2 leading-snug text-muted-foreground">
        The score is the <span className="font-medium text-foreground">exact sum</span> of the
        factors on the card — nothing hidden{maxScore ? `, out of a possible ${maxScore}` : ''}.
        Every factor the model can apply:
      </p>
      <div className="space-y-2">
        {rubric.map((r) => (
          <div key={r.label} className="flex items-start gap-2">
            <span
              className={`mt-0.5 shrink-0 rounded px-1 font-mono font-semibold tabular-nums ${
                r.max_points > 0 ? 'bg-success/10 text-success'
                : r.max_points < 0 ? 'bg-destructive/10 text-destructive'
                : 'bg-muted text-muted-foreground'
              }`}
            >
              {r.max_points > 0 ? `+${r.max_points}` : r.max_points}
            </span>
            <span className="leading-snug">
              <span className="font-medium">{humanizeHealthCode(r.label)}</span>
              <span className="text-muted-foreground"> — {r.description}</span>
            </span>
          </div>
        ))}
      </div>
    </PopoverContent>
  </Popover>
);

export type ExplainedHealthCardProps = {
  title: string;
  score: number | null;
  band: HealthBand;
  factors: HealthFactor[];
  sourceLabel: string;
  sourceTitle: string;
  why?: string;
  verdict?: string;
  nextAction?: string;
  rubric?: HealthRubricRow[];
  maxScore?: number;
  honestGaps?: string[];
  footer?: ReactNode;
};

export const ExplainedHealthCard = ({
  title, score, band, factors, sourceLabel, sourceTitle,
  why, verdict, nextAction, rubric, maxScore, honestGaps, footer,
}: ExplainedHealthCardProps) => {
  const scored = score !== null && score !== undefined;

  return (
    <div className={`rounded-xl border p-5 shadow-card ${healthBandBg(band)}`}>
      <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold">
        <HeartPulse className={`h-4 w-4 ${healthBandColor(band)}`} />
        <span className="min-w-0 truncate">{title}</span>
        <span
          className="shrink-0 rounded-full bg-primary/10 px-1.5 text-xs font-medium uppercase tracking-wide text-primary"
          title={sourceTitle}
        >
          {sourceLabel}
        </span>
        {rubric && rubric.length > 0 && (
          <RubricPopover title={title} rubric={rubric} maxScore={maxScore} />
        )}
      </h3>

      {scored ? (
        <>
          <div className="flex items-end gap-2">
            <span className={`text-3xl font-bold ${healthBandColor(band)}`}>{score}</span>
            <span className="mb-1 text-xs text-muted-foreground">/100</span>
            <span
              className={`mb-1 ml-auto rounded-full px-2 py-0.5 text-xs font-medium ${healthBandBg(band)} ${healthBandColor(band)}`}
            >
              {healthBandLabel[band]}
            </span>
          </div>
          <div className="mt-2 h-2 w-full rounded-full bg-background/50">
            <div
              className={`h-2 rounded-full ${healthBandBar(band)}`}
              style={{ width: `${Math.max(0, Math.min(100, score))}%` }}
              role="progressbar"
              aria-valuenow={score}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={`${title}: ${score} of 100`}
            />
          </div>
        </>
      ) : (
        <div className="rounded-lg border border-dashed border-border bg-background/40 p-3">
          <p className="text-sm font-medium">{healthBandLabel[band]}</p>
          {why && <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{why}</p>}
        </div>
      )}

      {verdict && scored && (
        <p className="mt-3 text-sm font-medium leading-snug text-foreground">{verdict}</p>
      )}
      {nextAction && (
        <div className="mt-2 flex items-start gap-2 rounded-lg border border-primary/20 bg-primary/5 p-2.5">
          <ArrowRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />
          <p className="text-xs leading-snug">
            <span className="font-semibold uppercase tracking-wide text-primary">Next</span>
            <span className="text-foreground/90"> — {nextAction}</span>
          </p>
        </div>
      )}

      {factors.length > 0 && (
        <ul className="mt-3 space-y-1.5 border-t border-border/60 pt-3">
          {factors.map((f, i) => (
            <li key={`${f.label}-${i}`} className="flex items-start gap-2 text-xs">
              <span
                className={`mt-0.5 shrink-0 rounded px-1 font-mono font-semibold tabular-nums ${
                  f.points > 0 ? 'bg-success/10 text-success'
                  : f.points < 0 ? 'bg-destructive/10 text-destructive'
                  : 'bg-muted text-muted-foreground'
                }`}
              >
                {f.points > 0 ? `+${f.points}` : f.points}
              </span>
              <span className="leading-snug text-foreground/90">
                <span className="font-medium">{humanizeHealthCode(f.label)}</span>
                <span className="text-muted-foreground"> — {f.evidence}</span>
              </span>
            </li>
          ))}
        </ul>
      )}

      {honestGaps && honestGaps.length > 0 && (
        <ul className="mt-3 space-y-1 border-t border-border/60 pt-3">
          {honestGaps.map((g) => (
            <li key={g} className="text-xs leading-snug text-muted-foreground">
              <span className="font-medium text-foreground/70">Not counted:</span> {g}
            </li>
          ))}
        </ul>
      )}

      {footer && <div className="mt-3 border-t border-border/60 pt-3 text-xs">{footer}</div>}
    </div>
  );
};
