import { useMemo } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Sparkles, AlertTriangle, Clock, Target, FileText, Layers,
  TrendingDown, ArrowRight, ShieldAlert,
} from 'lucide-react';
import type { Opportunity } from '@/lib/types';
import { formatCurrencyShort } from '@/lib/format';

/**
 * AIInsightStrip — Slice H.
 *
 * Surfaces a small set of actionable signals for a single opportunity.
 * Each insight is honestly sourced — either:
 *   • "agent"  — pulled from a real backend agent (currently only the
 *                AT-RISK agent via the dashboard endpoint), OR
 *   • "field"  — derived from a real backend field (daysInStage,
 *                expectedClose, notes), OR
 *   • "rule"   — a transparent client-side rule combining real fields
 *                (e.g. "low probability × high TCV").
 *
 * The source is rendered as a subtle pill on each card so users can
 * tell agent-emitted signals apart from client heuristics. This
 * keeps the AI-native presentation honest until AGT-07 / AGT-13 /
 * AGT-14 expose per-opportunity endpoints.
 *
 * Designed to be drop-in: pass an Opportunity + optional at-risk
 * heat (when known from /reports/sales-leader-dashboard) and the
 * strip computes its own insights. Empty when nothing fires.
 */

export type InsightSource = 'agent' | 'field' | 'rule';
export type InsightTone = 'destructive' | 'warning' | 'info' | 'success';

export type Insight = {
  key: string;
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  detail: string;
  source: InsightSource;
  tone: InsightTone;
};

// Severity for cross-panel sorting — destructive first, warning next, then
// info, then the (rare) success signals. Consumers that want to preview the
// top-N risks can sort insights with this before slicing.
export const insightSeverity: Record<InsightTone, number> = {
  destructive: 3,
  warning: 2,
  info: 1,
  success: 0,
};

// Stable DOM id for anchor navigation (e.g. Health Score card links here).
export const AI_INSIGHTS_ANCHOR_ID = 'ai-deal-insights';

const sourceLabel: Record<InsightSource, string> = {
  agent: 'agent',
  field: 'live field',
  rule: 'heuristic',
};

const toneClasses: Record<InsightTone, { border: string; bg: string; iconBg: string; sourcePill: string }> = {
  destructive: {
    border: 'border-destructive/30',
    bg: 'bg-card dark:bg-destructive/5',
    iconBg: 'bg-destructive/15 text-destructive',
    sourcePill: 'bg-destructive/10 text-destructive',
  },
  warning: {
    border: 'border-warning/30',
    bg: 'bg-card dark:bg-warning/5',
    iconBg: 'bg-warning/15 text-warning',
    sourcePill: 'bg-warning/10 text-warning',
  },
  info: {
    border: 'border-info/30',
    bg: 'bg-card dark:bg-info/5',
    iconBg: 'bg-info/15 text-info',
    sourcePill: 'bg-info/10 text-info',
  },
  success: {
    border: 'border-success/30',
    bg: 'bg-card dark:bg-success/5',
    iconBg: 'bg-success/15 text-success',
    sourcePill: 'bg-success/10 text-success',
  },
};

type Props = {
  opp: Opportunity;
  /** When provided (from /reports/sales-leader-dashboard.at_risk), promotes
   *  the at-risk signal from a derivation to an agent attribution. */
  atRiskHeat?: 'critical' | 'warning' | string | null;
};

const daysUntil = (isoDate: string): number | null => {
  if (!isoDate) return null;
  const t = Date.parse(isoDate);
  if (!Number.isFinite(t)) return null;
  return Math.ceil((t - Date.now()) / 86_400_000);
};

export const buildInsights = (opp: Opportunity, atRiskHeat?: Props['atRiskHeat']): Insight[] => {
  const out: Insight[] = [];

  // (1) At-risk signal from the agent — most important when present.
  if (atRiskHeat) {
    const tone: InsightTone = atRiskHeat === 'critical' ? 'destructive' : 'warning';
    out.push({
      key: 'at-risk',
      icon: ShieldAlert,
      title: `Flagged ${atRiskHeat.toUpperCase()} by AT-RISK agent`,
      detail: 'This deal appears on the leadership at-risk roster. Review and confirm next step.',
      source: 'agent',
      tone,
    });
  }

  // (2) Stale-deal warning — pure live field (daysInStage).
  if (opp.daysInStage > 21) {
    out.push({
      key: 'comatose',
      icon: Clock,
      title: `Comatose — ${opp.daysInStage} days in ${opp.stage.replace('_', ' ')}`,
      detail: 'No stage movement for over three weeks. Either advance, downgrade probability, or disqualify.',
      source: 'field',
      tone: 'destructive',
    });
  } else if (opp.daysInStage > 14) {
    out.push({
      key: 'stale',
      icon: Clock,
      title: `Stale — ${opp.daysInStage} days in ${opp.stage.replace('_', ' ')}`,
      detail: 'Approaching the comatose threshold. Log an activity or move the deal.',
      source: 'field',
      tone: 'warning',
    });
  }

  // (3) Close-date proximity — derived from a real ISO date field.
  if (opp.expectedClose) {
    const days = daysUntil(opp.expectedClose);
    if (days !== null) {
      if (days < 0) {
        out.push({
          key: 'close-past',
          icon: AlertTriangle,
          title: `Expected close ${Math.abs(days)} day${Math.abs(days) === 1 ? '' : 's'} ago`,
          detail: 'Update the expected_close_date or close the deal Won/Lost — leaderboard data is stale.',
          source: 'field',
          tone: 'destructive',
        });
      } else if (days <= 7) {
        out.push({
          key: 'close-soon',
          icon: Target,
          title: `Closes in ${days} day${days === 1 ? '' : 's'}`,
          detail: 'Confirm proposal status, partner alignment, and approvals before the date hits.',
          source: 'field',
          tone: 'warning',
        });
      } else if (days <= 30 && opp.probability < 50) {
        out.push({
          key: 'close-near-low-prob',
          icon: TrendingDown,
          title: `Closes in ${days}d at only ${opp.probability}% probability`,
          detail: 'Tight window with low confidence. Either tighten the forecast or push the close date.',
          source: 'rule',
          tone: 'warning',
        });
      }
    }
  }

  // (4) Low-probability × high-TCV combo — transparent client rule.
  if (opp.probability > 0 && opp.probability < 40 && opp.value >= 1_500_000) {
    out.push({
      key: 'high-risk-deal',
      icon: TrendingDown,
      title: `High-risk: ${opp.probability}% × ${formatCurrencyShort(opp.value, opp.currency)}`,
      detail: 'Large deal with low confidence. Validate champion, decision criteria, and competitor posture.',
      source: 'rule',
      tone: 'destructive',
    });
  }

  // (5) Notes empty — nudges the rep to capture context.
  if (!opp.notes || opp.notes.trim().length === 0) {
    out.push({
      key: 'notes-empty',
      icon: FileText,
      title: 'No deal notes yet',
      detail: 'Capture customer constraints, competitive intel, or internal context — handover lives or dies on this.',
      source: 'field',
      tone: 'info',
    });
  }

  // (6) Big deal, no team — client rule combining value + team length.
  if (opp.value >= 2_000_000 && (opp.team?.length ?? 0) === 0) {
    out.push({
      key: 'lonely-big-deal',
      icon: Layers,
      title: `${formatCurrencyShort(opp.value, opp.currency)} deal with no support team`,
      detail: 'Deals of this size typically need pre-sales / SA support — assign someone before the next call.',
      source: 'rule',
      tone: 'warning',
    });
  }

  return out;
};

export const AIInsightStrip = ({ opp, atRiskHeat }: Props) => {
  const insights = useMemo(() => buildInsights(opp, atRiskHeat), [opp, atRiskHeat]);

  return (
    <motion.div
      id={AI_INSIGHTS_ANCHOR_ID}
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: 0.1 }}
      className="rounded-xl border border-border bg-card p-5 shadow-card overflow-hidden relative scroll-mt-24"
    >
      {/* Decorative corner glow — picks up the strongest insight tone */}
      {insights.length > 0 && (
        <div
          aria-hidden
          className="pointer-events-none absolute -right-12 -top-12 h-40 w-40 rounded-full opacity-30 blur-3xl"
          style={{
            background: `radial-gradient(circle, hsl(${
              insights[0].tone === 'destructive' ? '0 72% 51%'
              : insights[0].tone === 'warning' ? '32 95% 44%'
              : insights[0].tone === 'success' ? '152 69% 31%'
              : '245 58% 51%'
            } / 0.5) 0%, transparent 60%)`,
          }}
        />
      )}

      <div className="relative mb-4 flex items-center gap-2">
        <Sparkles className="h-5 w-5 text-primary" />
        <h3 className="text-sm font-semibold">AI Deal Insights</h3>
        {insights.length > 0 && (
          <span className="rounded-full bg-primary/10 px-1.5 text-xs font-semibold text-primary tabular-nums">
            {insights.length}
          </span>
        )}
      </div>

      {insights.length === 0 ? (
        <div className="relative rounded-lg border border-dashed border-border bg-muted/20 p-4 text-center">
          <Sparkles className="mx-auto mb-1 h-4 w-4 text-muted-foreground" />
          <p className="text-xs text-muted-foreground">
            No signals firing on this deal — healthy by current heuristics.
          </p>
          <p className="mt-1 text-xs text-muted-foreground/70">
            More signals will appear as your AI teammates publish deal-level insights.
          </p>
        </div>
      ) : (
        <div className="relative space-y-2">
          <AnimatePresence>
            {insights.map((i, idx) => {
              const c = toneClasses[i.tone];
              const Icon = i.icon;
              return (
                <motion.div
                  key={i.key}
                  initial={{ opacity: 0, x: -8 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: idx * 0.04 }}
                  className={`flex items-start gap-3 rounded-lg border ${c.border} ${c.bg} p-3`}
                >
                  <div className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${c.iconBg}`}>
                    <Icon className="h-3.5 w-3.5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="text-xs font-semibold leading-snug">{i.title}</p>
                      <span
                        className={`shrink-0 rounded-full px-1.5 text-xs font-medium uppercase tracking-wide ${c.sourcePill}`}
                        title={`Signal source: ${i.source === 'agent' ? 'real backend agent' : i.source === 'field' ? 'live backend field' : 'client-side heuristic combining real fields'}`}
                      >
                        {sourceLabel[i.source]}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                      {i.detail}
                    </p>
                  </div>
                </motion.div>
              );
            })}
          </AnimatePresence>
          <p className="mt-2 flex items-center gap-1 text-xs text-muted-foreground/70">
            <ArrowRight className="h-2.5 w-2.5" />
            Source pills: <strong className="ml-0.5 font-medium">agent</strong> = real backend agent;{' '}
            <strong className="font-medium">live field</strong> = real backend column;{' '}
            <strong className="font-medium">heuristic</strong> = client-side rule.
          </p>
        </div>
      )}
    </motion.div>
  );
};

export default AIInsightStrip;
