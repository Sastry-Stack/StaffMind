/**
 * Mission Control — the leadership surface (MISSION-007, 005 §7).
 *
 * Movement-FIRST and composition-ONLY: every block renders a specialist's
 * verbatim output (Revenue Controller movement + read, Deal Coach worry
 * ranking, the approval store, the forecast-call brief the backend already
 * assembled). Nothing here computes revenue, risk, or ranking — the sources
 * own their numbers and their ordering; this page owns the calm.
 *
 * Block accounting (005 §7: ≤6 major blocks per mode; movement is always #1):
 *   1. Movement since last snapshot
 *   2. Revenue Controller read
 *   3. Top risks (Coach worries + high-severity portfolio insights)
 *   4. Forecast call brief (executive mode folds the scenario-bands
 *      unavailable-note into this block's header to stay within budget)
 *   5. Machine health (revops mode only)
 *   6. Ask StaffMind
 * Approval bottlenecks render as a compact strip between blocks 3 and 4 —
 * 005 §7's own classification ("approval bottlenecks appear in all modes as
 * a strip"), which keeps every mode, revops included, at ≤6 major blocks.
 *
 * Honest states: skeletons while loading; error + Retry when down; when a
 * rep lands here the backend 403s and we show its message plus the way to
 * their own surface (/today) — never a dead end. Refresh is manual + on
 * window focus (Today's pattern) — no polling loops.
 */
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Activity, AlertTriangle, ArrowRight, Bot, CheckCircle2, ChevronDown,
  ChevronRight, ClipboardList, Radar, RefreshCcw, Scale, ServerCog,
  ShieldCheck, Sun,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  MissionControl as MissionControlApi,
  type ControllerInsight,
  type ControllerRead,
  type MissionApprovalBottleneck,
  type MissionControlResponse,
  type MissionMode,
  type MissionMovement,
} from '@/lib/api/endpoints';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/enterprise';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { EvidenceChips } from '@/components/shared/EvidenceChips';
import { formatDateTime } from '@/lib/format';
import { Markdown } from '@/lib/markdown';
import useDocumentTitle from '@/hooks/useDocumentTitle';

// ─── Small shared helpers (presentation only — no computation of substance) ──

// "5m ago" style relative timestamp (same helper as Today.tsx).
const relativeTime = (iso: string | null | undefined): string => {
  if (!iso) return '—';
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return '—';
  const minutes = Math.floor((Date.now() - t) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return formatDateTime(t);
};

// SLA due phrasing — future deadlines read "due in …", breached ones "…"
// (the PAST SLA badge already shouts; the text stays factual).
const slaPhrase = (iso: string | null): string => {
  if (!iso) return 'no SLA recorded';
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return 'no SLA recorded';
  const mins = Math.round((t - Date.now()) / 60_000);
  const abs = Math.abs(mins);
  const span = abs < 60 ? `${abs}m` : abs < 60 * 24 ? `${Math.round(abs / 60)}h` : `${Math.round(abs / (60 * 24))}d`;
  return mins >= 0 ? `due in ${span}` : `due ${span} ago`;
};

// 'gone_quiet' → 'Gone quiet'; 'intent.send_follow_up_email' → 'Send follow up email'.
const humanizeCode = (code: string): string => {
  const words = code.replace(/^intent\./, '').replace(/[._]/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

// Signed compact figure for the movement deltas. The backend's weighted
// figures arrive without a currency tag, so we render the number honestly
// (no invented symbol) with the full value in the tooltip.
const signedCompact = (n: number): string => {
  const sign = n > 0 ? '+' : n < 0 ? '−' : '';
  const abs = Math.abs(n);
  const compact =
    abs >= 1_000_000 ? `${(abs / 1_000_000).toFixed(1)}M`
    : abs >= 1_000 ? `${(abs / 1_000).toFixed(0)}K`
    : abs.toLocaleString(undefined, { maximumFractionDigits: 0 });
  return `${sign}${compact}`;
};

const deltaTone = (n: number): string =>
  n > 0 ? 'text-success' : n < 0 ? 'text-destructive' : 'text-muted-foreground';

// Evidence chips — truncated with the full ref in a tooltip (Today's pattern).

// Block shell — one calm card per major block, icon + title + optional
// header extras, consistent across the whole surface.
const Block = ({
  icon: Icon,
  title,
  headerExtra,
  children,
  testId,
}: {
  icon: LucideIcon;
  title: string;
  headerExtra?: React.ReactNode;
  children: React.ReactNode;
  testId: string;
}) => (
  <section className="rounded-xl border border-border bg-card p-5 shadow-card" data-testid={testId}>
    <div className="mb-3 flex flex-wrap items-center gap-2">
      <Icon className="h-4 w-4 shrink-0 text-primary" />
      <h2 className="text-sm font-semibold">{title}</h2>
      {headerExtra}
    </div>
    {children}
  </section>
);

const MODE_LABELS: Record<MissionMode, string> = {
  executive: 'Executive',
  manager: 'Manager',
  revops: 'RevOps',
};

// ─── Block 1 — Movement since last snapshot ──────────────────────────────────

// Compact named rows for the movement attribution lists. `signed` renders
// the figure as a colored delta (resized deals carry a real signed delta);
// entered/left show the verbatim weighted figure, neutral — a deal can
// leave the open book by being WON, so we never editorialize its color.
const MovementNamedRows = ({
  heading,
  rows,
  signed = false,
}: {
  heading: string;
  rows: { id: string; name: string; figure: number }[];
  signed?: boolean;
}) => {
  if (rows.length === 0) return null;
  return (
    <div className="min-w-0">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{heading}</p>
      <ul className="mt-1.5 space-y-1">
        {rows.map((r) => (
          <li key={r.id} className="flex items-baseline justify-between gap-3">
            <Link
              to={`/deals/${r.id}`}
              className="min-w-0 truncate text-sm text-foreground underline-offset-2 hover:text-primary hover:underline"
            >
              {r.name}
            </Link>
            <span
              className={`shrink-0 font-mono text-xs tabular-nums ${signed ? deltaTone(r.figure) : 'text-muted-foreground'}`}
              title={r.figure.toLocaleString()}
            >
              {signed
                ? signedCompact(r.figure)
                : signedCompact(Math.abs(r.figure)).replace(/^[+−]/, '')}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
};

const MovementBlock = ({ movement }: { movement: MissionMovement }) => {
  if (!movement.baseline) {
    // Fewer than two snapshots — the honest note, never an empty chart.
    return (
      <Block icon={Activity} title="Movement since last snapshot" testId="mc-movement">
        <div className="flex items-start gap-3 rounded-lg border border-dashed border-border bg-muted/20 p-4">
          <Activity className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
          <p className="text-sm text-muted-foreground">
            {movement.note ?? 'Not enough snapshot history yet — the daily cadence is building it.'}
          </p>
        </div>
      </Block>
    );
  }

  const wonDelta = movement.won_delta ?? 0;
  const pipelineDelta = movement.pipeline_delta ?? 0;
  return (
    <Block
      icon={Activity}
      title="Movement since last snapshot"
      testId="mc-movement"
      headerExtra={
        movement.from && movement.to ? (
          <span className="text-xs text-muted-foreground" title={`${formatDateTime(movement.from)} → ${formatDateTime(movement.to)}`}>
            {relativeTime(movement.from)} → {relativeTime(movement.to)}
          </span>
        ) : undefined
      }
    >
      {/* The two headline deltas — large, signed, colored by sign. */}
      <div className="grid grid-cols-2 gap-4 sm:max-w-md">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Won</p>
          <p
            className={`mt-0.5 text-3xl font-bold tabular-nums tracking-tight ${deltaTone(wonDelta)}`}
            title={wonDelta.toLocaleString()}
            data-testid="mc-won-delta"
          >
            {signedCompact(wonDelta)}
          </p>
        </div>
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Weighted pipeline</p>
          <p
            className={`mt-0.5 text-3xl font-bold tabular-nums tracking-tight ${deltaTone(pipelineDelta)}`}
            title={pipelineDelta.toLocaleString()}
            data-testid="mc-pipeline-delta"
          >
            {signedCompact(pipelineDelta)}
          </p>
        </div>
      </div>

      {/* Attribution — who entered, who left, who resized. Compact named
          rows straight from the Controller's diff; each opens the deal. */}
      {((movement.entered_pipeline?.length ?? 0) > 0
        || (movement.left_pipeline?.length ?? 0) > 0
        || (movement.resized?.length ?? 0) > 0) && (
        <div className="mt-4 grid gap-4 border-t border-border/60 pt-4 sm:grid-cols-3">
          <MovementNamedRows
            heading="Entered pipeline"
            rows={(movement.entered_pipeline ?? []).map((d) => ({ id: d.id, name: d.name, figure: d.weighted }))}
          />
          <MovementNamedRows
            heading="Left pipeline"
            rows={(movement.left_pipeline ?? []).map((d) => ({ id: d.id, name: d.name, figure: d.weighted }))}
          />
          <MovementNamedRows
            heading="Resized"
            signed
            rows={(movement.resized ?? []).map((d) => ({ id: d.id, name: d.name, figure: d.delta }))}
          />
        </div>
      )}

      {(movement.evidence_refs?.length ?? 0) > 0 && (
        <div className="mt-3">
          <EvidenceChips refs={movement.evidence_refs ?? []} />
        </div>
      )}
    </Block>
  );
};

// ─── Block 2 — Revenue Controller read ───────────────────────────────────────

const severityBadge: Record<ControllerInsight['severity'], string> = {
  high: 'bg-destructive/10 text-destructive',
  medium: 'bg-warning/10 text-warning',
};

// Insight row — the DealCoachCard risk-row treatment: severity badge,
// humanized code, evidence lines with the figures, "Do: {action}", and a
// collapsed expander for impact + expected outcome.
const InsightRow = ({ insight }: { insight: ControllerInsight }) => {
  const [open, setOpen] = useState(false);
  return (
    <div
      className={`rounded-lg border p-3 ${
        insight.severity === 'high'
          ? 'border-destructive/30 bg-card dark:bg-destructive/5'
          : 'border-warning/30 bg-card dark:bg-warning/5'
      }`}
    >
      <div className="flex items-center gap-2">
        <span className={`shrink-0 rounded-full px-1.5 text-xs font-medium uppercase tracking-wide ${severityBadge[insight.severity]}`}>
          {insight.severity}
        </span>
        <p className="text-xs font-semibold leading-snug">{humanizeCode(insight.code)}</p>
      </div>
      {/* Evidence lines — these carry the actual figures, verbatim. */}
      {insight.evidence.length > 0 && (
        <ul className="mt-1.5 space-y-0.5">
          {insight.evidence.map((line, i) => (
            <li key={i} className="text-xs leading-relaxed text-muted-foreground">{line}</li>
          ))}
        </ul>
      )}
      <p className="mt-1.5 text-xs font-medium text-foreground/90">
        Do: <span className="font-normal">{insight.coaching.action}</span>
      </p>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="mt-1.5 inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
        aria-expanded={open}
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        {open ? 'Hide detail' : 'Why & what to expect'}
      </button>
      {open && (
        <div className="mt-1.5 space-y-1 border-t border-border/60 pt-2">
          <p className="text-xs leading-relaxed text-muted-foreground">
            <span className="font-medium text-foreground/80">Impact:</span> {insight.coaching.impact}
          </p>
          <p className="text-xs leading-relaxed text-muted-foreground">
            <span className="font-medium text-foreground/80">Expected outcome:</span> {insight.coaching.expected_outcome}
          </p>
        </div>
      )}
    </div>
  );
};

const ControllerReadBlock = ({ read }: { read: ControllerRead | null }) => (
  <Block
    icon={Scale}
    title="Revenue Controller read"
    testId="mc-controller-read"
    headerExtra={
      <>
        <span
          className="shrink-0 rounded-full bg-primary/10 px-1.5 text-xs font-medium uppercase tracking-wide text-primary"
          title={read ? `Signal source: real backend agent — review ${read.id} (FY${read.fiscal_year}, ${read.evidence_refs.length} evidence refs)` : 'Signal source: real backend agent'}
        >
          revenue controller
        </span>
        {read?.reviewed_at && (
          <span className="text-xs text-muted-foreground" title={formatDateTime(read.reviewed_at)}>
            reviewed {relativeTime(read.reviewed_at)}
          </span>
        )}
      </>
    }
  >
    {!read ? (
      <p className="text-sm text-muted-foreground">
        No portfolio review is on file yet — the Controller writes one on the daily snapshot cadence.
      </p>
    ) : (
      <div className="space-y-4">
        {/* The Controller's narrative — rendered via the same safe, subset
            Markdown component used by Book of Business's executive briefing
            and the Deal Coach's read (lib/markdown.tsx): no raw HTML path,
            just a small bold/italic/list syntax parsed into React elements.
            The backend prompt explicitly asks for a "read_markdown" field,
            and the deterministic fallback emits the same bold-marker syntax,
            so this renders correctly whether the LLM or the fallback
            produced it. */}
        {read.narrative && (
          <Markdown text={read.narrative} className="text-sm leading-relaxed text-foreground/90" />
        )}
        {read.insights.length === 0 ? (
          <div className="flex items-center gap-2 rounded-lg border border-success/30 bg-card dark:bg-success/5 p-3">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
            <p className="text-xs text-foreground/90">No structural findings in the current read.</p>
          </div>
        ) : (
          <div className="space-y-2">
            {read.insights.map((ins, i) => (
              <InsightRow key={`${ins.code}-${i}`} insight={ins} />
            ))}
          </div>
        )}
        <EvidenceChips refs={read.evidence_refs} />
      </div>
    )}
  </Block>
);

// ─── Block 3 — Top risks ─────────────────────────────────────────────────────
// Two labeled sub-lists rendered AS-IS: the Deal Coach's worry ranking and
// the Controller's portfolio insights each arrive in their source's own
// order, and we do NOT re-sort or merge them — the sources own their
// ranking (composition law). Portfolio insights are filtered to HIGH
// severity here only to avoid duplicating block 2, which already renders
// the full insight list with coaching detail.

const TopRisksBlock = ({
  worries,
  insights,
}: {
  worries: MissionControlResponse['blocks']['top_risks']['coach_worries'];
  insights: ControllerInsight[];
}) => {
  const highInsights = insights.filter((i) => i.severity === 'high'); // filter, never re-order
  return (
    <Block icon={AlertTriangle} title="Top risks" testId="mc-top-risks">
      <div className="grid gap-4 lg:grid-cols-2">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Deal Coach worries</p>
          {worries.length === 0 ? (
            <p className="mt-1.5 text-sm text-muted-foreground">
              Nothing on the Coach's worry list — assessments update as evidence arrives.
            </p>
          ) : (
            <ul className="mt-1.5 space-y-2">
              {worries.map((w) => (
                <li key={w.assessment_id} className="rounded-lg border border-border p-3">
                  <div className="flex items-baseline justify-between gap-3">
                    <Link
                      to={`/deals/${w.opportunity_id}`}
                      className="min-w-0 truncate text-sm font-medium underline-offset-2 hover:text-primary hover:underline"
                    >
                      {w.opportunity_name}
                    </Link>
                    <span className="shrink-0 text-xs text-muted-foreground">
                      risk score <span className="font-semibold tabular-nums text-foreground">{w.risk_score}</span>
                    </span>
                  </div>
                  {w.top_risks.length > 0 && (
                    <p className="mt-1 text-xs text-muted-foreground">
                      {(w.top_risk_labels ?? w.top_risks).join(' · ')}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Portfolio insights</p>
          {highInsights.length === 0 ? (
            <p className="mt-1.5 text-sm text-muted-foreground">
              No high-severity portfolio findings in the current read.
            </p>
          ) : (
            <ul className="mt-1.5 space-y-2">
              {highInsights.map((ins, i) => (
                <li key={`${ins.code}-${i}`} className="rounded-lg border border-destructive/30 p-3">
                  <div className="flex items-center gap-2">
                    <span className={`shrink-0 rounded-full px-1.5 text-xs font-medium uppercase tracking-wide ${severityBadge.high}`}>
                      high
                    </span>
                    <p className="text-xs font-semibold leading-snug">{humanizeCode(ins.code)}</p>
                  </div>
                  {ins.evidence.length > 0 && (
                    <ul className="mt-1 space-y-0.5">
                      {ins.evidence.map((line, j) => (
                        <li key={j} className="text-xs leading-relaxed text-muted-foreground">{line}</li>
                      ))}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Block>
  );
};

// ─── Approval bottlenecks — the strip (005 §7: a strip in all modes) ─────────

const ApprovalsStrip = ({ approvals }: { approvals: MissionApprovalBottleneck[] }) => (
  <Block
    icon={ShieldCheck}
    title="Approval bottlenecks"
    testId="mc-approvals"
    headerExtra={
      <Link
        to="/approvals"
        className="ml-auto inline-flex items-center gap-1 text-xs font-medium text-primary underline-offset-2 hover:underline"
      >
        Open approvals <ArrowRight className="h-3 w-3" />
      </Link>
    }
  >
    {approvals.length === 0 ? (
      <p className="text-sm text-muted-foreground">No pending approvals — nothing is waiting on judgment.</p>
    ) : (
      <ul className="space-y-2">
        {approvals.map((a) => (
          <li
            key={a.id}
            className={`rounded-lg border border-border p-3 ${
              a.past_sla ? 'border-l-2 border-l-amber-500/90 bg-amber-500/5' : ''
            }`}
          >
            <div className="flex flex-wrap items-center gap-2">
              {a.past_sla && (
                <span className="shrink-0 rounded-full bg-amber-500/15 px-1.5 text-xs font-semibold uppercase tracking-wide text-amber-600 dark:text-amber-400">
                  past SLA
                </span>
              )}
              <p className="text-sm font-medium">{humanizeCode(a.request_type)}</p>
              <span className="text-xs text-muted-foreground" title={a.sla_due_at ? formatDateTime(a.sla_due_at) : undefined}>
                {slaPhrase(a.sla_due_at)}
              </span>
              <Link
                to="/approvals"
                className="ml-auto shrink-0 text-xs font-medium text-primary underline-offset-2 hover:underline"
              >
                Review
              </Link>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{a.why_it_matters}</p>
          </li>
        ))}
      </ul>
    )}
  </Block>
);

// ─── Forecast call brief (+ the executive scenario-bands note) ───────────────

const ForecastBriefBlock = ({
  brief,
  scenarioBandsNote,
}: {
  brief: MissionControlResponse['blocks']['forecast_call_brief'];
  scenarioBandsNote?: string;
}) => (
  <Block
    icon={ClipboardList}
    title="Forecast call brief"
    testId="mc-forecast-brief"
    headerExtra={
      // Executive mode: the scenario-bands unavailable note lives in this
      // block's header area (005 §7 budget — it does not get its own block).
      scenarioBandsNote ? (
        <span className="basis-full text-xs text-muted-foreground sm:basis-auto">
          Scenario bands: {scenarioBandsNote}
        </span>
      ) : undefined
    }
  >
    {!brief.available ? (
      <p className="text-sm text-muted-foreground">The brief isn't available yet.</p>
    ) : (
      <div className="space-y-4">
        {brief.movement_note && (
          <p className="text-sm text-muted-foreground">{brief.movement_note}</p>
        )}

        {/* The agenda — the leader's pre-call one-pager, numbered. */}
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Agenda</p>
          <ol className="mt-1.5 list-decimal space-y-1 pl-5">
            {brief.agenda.map((line, i) => (
              <li key={i} className="text-sm leading-relaxed text-foreground/90">{line}</li>
            ))}
          </ol>
        </div>

        {brief.discuss.length > 0 && (
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Discuss</p>
            <ul className="mt-1.5 space-y-2">
              {brief.discuss.map((d, i) => (
                <li key={i} className="rounded-lg border border-border p-3">
                  <p className="text-sm font-medium">{d.label}</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">{d.detail}</p>
                  <div className="mt-1.5">
                    <EvidenceChips refs={d.evidence_refs} />
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}

        {brief.weak_assumptions.length > 0 && (
          <div>
            <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Weak assumptions</p>
            <ul className="mt-1.5 space-y-2">
              {brief.weak_assumptions.map((w, i) => (
                <li key={`${w.code}-${i}`} className="rounded-lg border border-warning/30 bg-card dark:bg-warning/5 p-3">
                  <p className="text-xs font-semibold">{humanizeCode(w.code)}</p>
                  {w.evidence.length > 0 && (
                    <ul className="mt-1 space-y-0.5">
                      {w.evidence.map((line, j) => (
                        <li key={j} className="text-xs leading-relaxed text-muted-foreground">{line}</li>
                      ))}
                    </ul>
                  )}
                  {w.action && (
                    <p className="mt-1.5 text-xs font-medium text-foreground/90">
                      Do: <span className="font-normal">{w.action}</span>
                    </p>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}

        <EvidenceChips refs={brief.evidence_refs} />
      </div>
    )}
  </Block>
);

// ─── Machine health (revops mode) — honesty as UI ────────────────────────────

const circuitTone: Record<string, string> = {
  closed: 'border-success/40 bg-success/10 text-success',        // flowing
  half_open: 'border-warning/40 bg-warning/10 text-warning',     // probing
  open: 'border-destructive/40 bg-destructive/10 text-destructive', // tripped
};

const MachineHealthBlock = ({
  health,
}: {
  health: NonNullable<MissionControlResponse['blocks']['machine_health']>;
}) => (
  <Block icon={ServerCog} title="Machine health" testId="mc-machine-health">
    <div className="space-y-3">
      <p className="text-sm text-foreground/90">
        Latest revenue snapshot:{' '}
        {health.latest_snapshot_at ? (
          <span title={formatDateTime(health.latest_snapshot_at)}>{relativeTime(health.latest_snapshot_at)}</span>
        ) : (
          <span className="text-muted-foreground">none yet — the daily cadence hasn't produced one</span>
        )}
      </p>

      {health.integrations.length === 0 ? (
        <p className="text-sm text-muted-foreground">No integrations registered for this org yet.</p>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {health.integrations.map((ih) => (
            <Tooltip key={ih.name}>
              <TooltipTrigger asChild>
                <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium ${circuitTone[ih.circuit_state] ?? 'border-border bg-muted/40 text-muted-foreground'}`}>
                  {ih.name} · {ih.circuit_state.replace(/_/g, ' ')}
                </span>
              </TooltipTrigger>
              <TooltipContent>
                <span className="text-xs">
                  {ih.last_failure_at
                    ? `Last failure: ${formatDateTime(ih.last_failure_at)}`
                    : 'No recorded failure'}
                </span>
              </TooltipContent>
            </Tooltip>
          ))}
        </div>
      )}

      {/* Feeds that do not exist yet, said plainly — honesty as UI. */}
      {health.absent_honestly.length > 0 && (
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Not yet wired:</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {health.absent_honestly.map((line, i) => (
              <li key={i} className="text-xs leading-relaxed text-muted-foreground">{line}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  </Block>
);

// ─── Ask StaffMind block ────────────────────────────────────────────────────────
// Prompts navigate to Ask StaffMind with the question pre-filled via router
// state (AIAssistant reuses its example-ask path: draft + focus — the user
// still reads and sends it themselves; nothing auto-sends).

const StaffMindBlock = ({ prompts }: { prompts: string[] }) => {
  const navigate = useNavigate();
  return (
    <Block icon={Bot} title="Ask StaffMind" testId="mc-staffmind">
      <p className="mb-2.5 text-xs text-muted-foreground">
        One tap to ask — answers come cited from your book.
      </p>
      <div className="grid gap-2 sm:grid-cols-2">
        {prompts.map((p) => (
          <button
            key={p}
            onClick={() => navigate('/ai-assistant', { state: { staffmindPrefill: p } })}
            className="rounded-xl border border-border bg-background p-3 text-left text-sm transition-all hover:border-primary/30 hover:bg-accent"
          >
            {p}
          </button>
        ))}
      </div>
    </Block>
  );
};

// ─── 403 — reps are pointed at their own surface, never a dead end ───────────

const LeadershipOnlyCard = ({ message }: { message?: string }) => (
  <div className="rounded-xl border border-amber-500/40 bg-amber-500/5 p-6" data-testid="mc-leadership-only">
    <div className="flex items-center gap-2">
      <Radar className="h-5 w-5 text-amber-600 dark:text-amber-400" />
      <h2 className="text-base font-semibold">Mission Control is the leadership surface</h2>
    </div>
    <p className="mt-2 text-sm text-muted-foreground">
      {message || 'Mission Control is the leadership surface — your day lives in Today.'}
    </p>
    <Link
      to="/today"
      className="mt-4 inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-3 py-1.5 text-sm font-medium transition-colors hover:bg-accent"
    >
      <Sun className="h-4 w-4" /> Go to Today
    </Link>
  </div>
);

// ─── The page ────────────────────────────────────────────────────────────────

const MissionControl = () => {
  useDocumentTitle('Mission Control');
  const state = useRemoteData<MissionControlResponse>(
    ['mission-control', 'briefing'],
    MissionControlApi.briefing,
    // The envelope always carries mode/as_of/blocks; block-level absence is
    // rendered honestly inside each block, never as a page-level empty.
    { isEmpty: () => false },
  );

  // Manual refresh + refetch on window focus (Today's pattern) — no polling.
  const retryRef = useRef(state.retry);
  retryRef.current = state.retry;
  useEffect(() => {
    const onFocus = () => retryRef.current();
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, []);

  const data = state.status === 'ok' || state.status === 'partial' ? state.data : null;

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      {/* Header — title, mode chip, as-of, quiet refresh */}
      <PageHeader
        title="Mission Control"
        icon={Radar}
        className="mb-0"
        meta={
          <span>
            The portfolio room — what moved, what the specialists concluded, what needs judgment.
            {data && <span title={formatDateTime(data.as_of)}> · as of {relativeTime(data.as_of)}</span>}
          </span>
        }
        actions={
          <>
            {data && (
              <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium uppercase tracking-wide text-primary" data-testid="mc-mode-chip">
                {MODE_LABELS[data.mode] ?? data.mode}
              </span>
            )}
            <Button
              size="sm"
              variant="ghost"
              onClick={state.retry}
              aria-label="Refresh briefing"
              className="text-muted-foreground"
            >
              <RefreshCcw className={`h-4 w-4 ${state.status === 'loading' ? 'animate-spin' : ''}`} />
            </Button>
          </>
        }
      />

      {state.status === 'forbidden' ? (
        <LeadershipOnlyCard message={state.error.message} />
      ) : (
        <RemoteBoundary state={state} loadingRows={6}>
          {(briefing) => (
            <motion.div
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25 }}
              className="space-y-4"
            >
              {/* Block 1 — always Movement (005 §7 layout law). */}
              <MovementBlock movement={briefing.blocks.movement} />
              <ControllerReadBlock read={briefing.blocks.controller_read} />
              <TopRisksBlock
                worries={briefing.blocks.top_risks.coach_worries}
                insights={briefing.blocks.top_risks.controller_insights}
              />
              <ApprovalsStrip approvals={briefing.blocks.approval_bottlenecks} />
              <ForecastBriefBlock
                brief={briefing.blocks.forecast_call_brief}
                scenarioBandsNote={briefing.blocks.scenario_bands?.note}
              />
              {briefing.blocks.machine_health && (
                <MachineHealthBlock health={briefing.blocks.machine_health} />
              )}
              <StaffMindBlock prompts={briefing.blocks.staffmind_prompts} />
            </motion.div>
          )}
        </RemoteBoundary>
      )}
    </div>
  );
};

export default MissionControl;
