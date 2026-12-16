/**
 * Agent Ops — shared building blocks for the AI control-tower section.
 *
 * The whole section is honest-data-only: it renders our real agent
 * registry and live AgentDecision telemetry. It NEVER displays confidence
 * (H-3 / F-15 — the score is 3 uncalibrated constants). Every page carries
 * the same header: title + a rolling TimeRangePicker + an "as of" stamp
 * (the date/time selection the section was missing).
 */
import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Sparkles, Mail, ScanSearch, ShieldCheck, ClipboardList, Route as RouteIcon,
  Search, TrendingDown, MessageSquare, FileSignature, Smile, Target,
  BarChart3, BookMarked, Compass, LineChart, Bot,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { PageHeader } from '@/components/enterprise';
import { TimeRangePicker, asOfLabel } from '@/components/shared/TimeRangePicker';
import { getUserTimeZone } from '@/lib/format';

// ── Rolling window, sticky across the whole section ──────────────────────────
// Must accept every value the picker can produce, or a stored/shared window
// silently falls back to the default.
const VALID = [1, 7, 15, 30, 90, 365];
const STORAGE_KEY = 'agent-ops:window';

/** Section-wide rolling window (window_days). Persists in the URL (shareable)
 *  and localStorage (sticky when you move between Agent Ops pages via the
 *  sidebar, which carries no query string). */
export function useAgentOpsWindow(): [number, (d: number) => void] {
  const [params, setParams] = useSearchParams();
  const fromUrl = Number(params.get('window'));
  let stored = 30;
  try {
    const s = Number(localStorage.getItem(STORAGE_KEY));
    if (VALID.includes(s)) stored = s;
  } catch { /* SSR / private mode — fall back to default */ }
  const windowDays = VALID.includes(fromUrl) ? fromUrl : stored;

  const set = useCallback((d: number) => {
    try { localStorage.setItem(STORAGE_KEY, String(d)); } catch { /* ignore */ }
    const next = new URLSearchParams(params);
    next.set('window', String(d));
    setParams(next, { replace: true });
  }, [params, setParams]);

  return [windowDays, set];
}

/** A per-CARD rolling window, independent of the section-wide one.
 *
 *  The Overview's two usage cards each own their period, so they need their own
 *  state — sharing `useAgentOpsWindow` would make one card's filter move the
 *  other. Kept in the URL under a distinct key so a link reproduces what the
 *  sender was looking at; NOT in localStorage, because a per-card glance is not
 *  a preference worth remembering across visits (the section window still is).
 */
export function useCardWindow(
  key: string,
  fallback = 30,
): [number, (d: number) => void] {
  const [params, setParams] = useSearchParams();
  const fromUrl = Number(params.get(key));
  const windowDays = VALID.includes(fromUrl) ? fromUrl : fallback;

  const set = useCallback((d: number) => {
    const next = new URLSearchParams(params);
    next.set(key, String(d));
    setParams(next, { replace: true });
  }, [key, params, setParams]);

  return [windowDays, set];
}

/** The window as a human phrase, e.g. "last 7 days". ONE copy: this existed
 *  twice, inline, and both said "last 1 days" the moment the picker started
 *  offering a one-day window — the classic cost of a duplicated helper. */
export function windowLabelFor(windowDays: number): string {
  if (windowDays >= 365) return 'last 12 months';
  if (windowDays === 1) return 'last 24 hours';
  return `last ${windowDays} days`;
}

// ── Per-agent visual identity (iconography only — not data) ──────────────────
// A stable icon + accent per agent so the same agent reads the same way on
// every surface (Overview cards, Network nodes, Activity rows). Colors cycle
// a fixed palette keyed off the agent id so it's deterministic.
const AGENT_ICONS: Record<string, LucideIcon> = {
  'AGT-01': ScanSearch,
  'AGT-02': MessageSquare,
  'AGT-03': Target,
  'AGT-04': ClipboardList,
  'AGT-05': FileSignature,
  'AGT-06': RouteIcon,
  'AGT-07': Compass,
  'AGT-08': Search,
  'AGT-10': Bot,
  'AGT-11': FileSignature,
  'AGT-13': Smile,
  'AGT-14': TrendingDown,
  'AGT-15': BookMarked,
  'AGT-16': BookMarked,
  'AGT-COACH': LineChart,
  'AGT-RC': BarChart3,
  'AGT-ANALYST': Search,
  'AGT-QUOTE': FileSignature,
};

// Six-tone accent palette (Tailwind tokens that exist in the app theme).
const ACCENTS = [
  { text: 'text-primary', bg: 'bg-primary/10', dot: 'bg-primary', ring: 'ring-primary/30' },
  { text: 'text-success', bg: 'bg-success/10', dot: 'bg-success', ring: 'ring-success/30' },
  { text: 'text-warning', bg: 'bg-warning/10', dot: 'bg-warning', ring: 'ring-warning/30' },
  { text: 'text-info', bg: 'bg-info/10', dot: 'bg-info', ring: 'ring-info/30' },
  { text: 'text-destructive', bg: 'bg-destructive/10', dot: 'bg-destructive', ring: 'ring-destructive/30' },
  { text: 'text-accent-foreground', bg: 'bg-accent', dot: 'bg-muted-foreground', ring: 'ring-border' },
];

export type AgentVisual = {
  icon: LucideIcon;
  text: string;
  bg: string;
  dot: string;
  ring: string;
};

export function agentVisual(agentId: string): AgentVisual {
  const icon = AGENT_ICONS[agentId] ?? Sparkles;
  // Deterministic palette pick from the numeric/hash of the id.
  const n = agentId.split('').reduce((a, c) => a + c.charCodeAt(0), 0);
  const accent = ACCENTS[n % ACCENTS.length];
  return { icon, ...accent };
}

// ── Flagship personas — the named "AI employees" leadership knows by name ────
// These are the marquee agents from the transformation missions (the Scribe,
// the Deal Coach, the Controller, Ask StaffMind). The persona name + tagline are
// display copy for the human identity; every NUMBER shown against them is real
// telemetry from their AGT id. `home` deep-links to where the agent works.
export type Flagship = {
  agent_id: string;
  persona: string;
  tagline: string;
  home: string;
};

export const FLAGSHIP: Flagship[] = [
  {
    agent_id: 'AGT-05',
    persona: 'The Scribe',
    tagline: 'Turns every meeting into a summary, commitments, and drafted follow-ups.',
    home: '/activities',
  },
  {
    agent_id: 'AGT-COACH',
    persona: 'The Deal Coach',
    tagline: 'Reads every open deal for risk and the next best action.',
    home: '/opportunities',
  },
  {
    agent_id: 'AGT-RC',
    persona: 'The Revenue Controller',
    tagline: 'Watches the whole book and explains what moved the number.',
    home: '/mission-control',
  },
  {
    agent_id: 'AGT-10',
    persona: 'Ask StaffMind',
    tagline: 'Answers anything about the pipeline — and acts on it, governed.',
    home: '/ai-assistant',
  },
];

export const FLAGSHIP_BY_ID: Record<string, Flagship> =
  Object.fromEntries(FLAGSHIP.map((f) => [f.agent_id, f]));

// ── Phase metadata (the stage of work each agent belongs to) ─────────────────
// Reworded 2026-08-26: these are group labels a user reads, so they say what the
// group DOES in ordinary words. "Turn raw signal into structured records",
// "Continuous portfolio & deal reasoning — insight, never mutation" and
// "Autonomous Specialists" described the architecture to someone who already
// knew it.
export const PHASE_META: Record<string, { label: string; blurb: string }> = {
  '2a': { label: 'Capture', blurb: 'Turns incoming information into StaffMind records.' },
  '2b': { label: 'Meetings', blurb: 'Turns conversations into summaries, commitments and notes.' },
  '3': { label: 'Scoring & analysis', blurb: 'Scores records, finds patterns, and explains what the numbers show.' },
  '2a→3': { label: 'Questions & requests', blurb: 'Answers questions about the pipeline and acts on requests.' },
  '5': { label: 'Continuous review', blurb: 'Reviews deals and the book continuously. Read-only — it never changes a record.' },
};

export function phaseLabel(phase: string): string {
  return PHASE_META[phase]?.label ?? phase;
}

// ── Shared page header (title + time picker + as-of stamp) ────────────────────
export function AgentOpsHeader({
  title,
  description,
  windowDays,
  onWindowChange,
  actions,
  showPicker = true,
}: {
  title: string;
  description: string;
  windowDays?: number;
  onWindowChange?: (d: number) => void;
  actions?: React.ReactNode;
  /** Hide the rolling-window control on pages whose data is time-independent
   *  (Network = static registry, Autonomous Ops = the single latest review).
   *  The "as of" stamp still shows — date/time is present on every page. */
  showPicker?: boolean;
}) {
  return (
    <PageHeader
      title={title}
      description={description}
      actions={
        <div className="flex flex-wrap items-center gap-3">
          {actions}
          {showPicker && windowDays !== undefined && onWindowChange && (
            <TimeRangePicker value={windowDays} onChange={onWindowChange} />
          )}
          <span className="hidden text-xs text-muted-foreground sm:inline">{asOfLabel()}</span>
        </div>
      }
    />
  );
}

/** "as of <that moment>" from a backend ISO timestamp (honest when absent). */
export function asOfStamp(iso: string | null | undefined): string {
  if (!iso) return 'timestamp unavailable';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'timestamp unavailable';
  return `as of ${d.toLocaleString(undefined, {
    timeZone: getUserTimeZone(),
    month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit',
  })}`;
}

// ── Small formatters ─────────────────────────────────────────────────────────
export const fmtInt = (n: number | null | undefined): string =>
  n == null ? '—' : n.toLocaleString();

export const fmtMs = (ms: number | null | undefined): string => {
  if (ms == null) return '—';
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
};

export const fmtPct = (rate: number | null | undefined): string =>
  rate == null ? '—' : `${Math.round(rate * 100)}%`;

export const fmtUsd = (s: string | null | undefined): string => {
  if (s == null) return '—';
  const n = Number(s);
  if (!Number.isFinite(n)) return '—';
  if (n === 0) return '$0.00';
  if (n < 1) return `$${n.toFixed(3)}`;
  return `$${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};

// HITL status → display chip tone. `not_required` = the run needed no human
// gate (read-only / L0 output) — labelled "No approval", not "Autonomous",
// so it doesn't imply the agent executed a governed action on its own.
export const HITL_META: Record<string, { label: string; cls: string }> = {
  not_required: { label: 'No approval', cls: 'bg-success/10 text-success' },
  pending: { label: 'Needs review', cls: 'bg-warning/10 text-warning' },
  approved: { label: 'Approved', cls: 'bg-info/10 text-info' },
  overridden: { label: 'Overridden', cls: 'bg-primary/10 text-primary' },
  rejected: { label: 'Rejected', cls: 'bg-destructive/10 text-destructive' },
};
