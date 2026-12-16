import { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import {
  ShieldCheck,
  Gauge, Building2, FileText, Compass, Clock, Activity, LineChart, Trophy,
  type LucideIcon,
} from 'lucide-react';
import { BRAND_NAME } from '@/lib/brand';

/**
 * AuthShowcasePanel — the left half of the split-screen auth experience.
 *
 * An AI-native "meet the team" visual: a ring of the platform's REAL agents
 * orbiting a core, with an animated spotlight that cycles through each one —
 * showing its name, what it actually does, and which pipeline stage it works.
 * A beam sweeps from the core to whichever agent is active, and the
 * Lead→MQL→SQL→Opportunity→Close flow highlights that agent's stage in sync,
 * so a first-time viewer understands "what agent does what".
 *
 * Every agent + every stat is real (drawn from the agent roster in
 * src/agents/registry.py and seed data) — nothing about customer data is
 * fabricated, in keeping with the honest-metrics rule used across the app.
 *
 * Hidden below lg: the auth card stands alone on small screens.
 */

const STAGES = ['Lead', 'MQL', 'SQL', 'Opportunity', 'Revenue'] as const;
type Stage = typeof STAGES[number];

type Agent = {
  id: string;
  chip: string;          // short orbit label
  title: string;         // real agent name
  does: string;          // plain-English "what it does"
  icon: LucideIcon;
  stage: Stage;          // where in the pipeline it works
};

// Real agents from the platform roster (src/agents/registry.py). Descriptions
// are the capability in plain English — never a fabricated live result.
const AGENTS: Agent[] = [
  { id: 'AGT-01',    chip: 'Enrich',    title: 'Account & Contact Enrichment', does: 'Fills in missing company & contact details on new records automatically.', icon: Building2, stage: 'Lead' },
  { id: 'AGT-03',    chip: 'Score',     title: 'Agentic MQL Scoring',          does: 'Scores every inbound lead so the hottest ones surface first.',            icon: Gauge,     stage: 'MQL' },
  { id: 'AGT-05',    chip: 'Scribe',    title: 'Meeting Scribe',               does: 'Turns meeting notes into a summary, tasks & a follow-up draft.',           icon: FileText,  stage: 'SQL' },
  { id: 'AGT-COACH', chip: 'Coach',     title: 'Deal Coach',                   does: 'Reads each deal’s signals and calls the next best move.',                 icon: Compass,   stage: 'Opportunity' },
  { id: 'AGT-07',    chip: 'Unstick',   title: 'Stage-Stuck Detection',        does: 'Flags stalled deals and writes the rationale for why they’re stuck.',     icon: Clock,     stage: 'Opportunity' },
  { id: 'AGT-13',    chip: 'Sentiment', title: 'Sentiment Analysis',           does: 'Gauges buyer sentiment from meetings and email replies.',                 icon: Activity,  stage: 'Opportunity' },
  { id: 'AGT-RC',    chip: 'Revenue',   title: 'Revenue Controller',           does: 'Watches the whole book and briefs you on movement & risk.',               icon: LineChart, stage: 'Revenue' },
  { id: 'AGT-08',    chip: 'Win/Loss',  title: 'Win/Loss Pattern Mining',      does: 'Learns why you win and lose to sharpen the playbook.',                    icon: Trophy,    stage: 'Revenue' },
];

// Ring geometry (px) — kept compact so the whole panel (incl. the stat row +
// footer) fits without clipping on shorter viewports.
const SIZE = 208;
const CENTER = SIZE / 2;
const RADIUS = 80;
const nodePos = (i: number) => {
  const angle = (-90 + (360 / AGENTS.length) * i) * (Math.PI / 180);
  return { x: CENTER + RADIUS * Math.cos(angle), y: CENTER + RADIUS * Math.sin(angle) };
};

export const AuthShowcasePanel = () => {
  // Spotlight cursor — cycles through the agents so the viewer reads each one.
  const [active, setActive] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setActive((a) => (a + 1) % AGENTS.length), 3000);
    return () => clearInterval(t);
  }, []);
  const A = AGENTS[active];
  const ActiveIcon = A.icon;
  const beam = nodePos(active);

  return (
    <div className="relative hidden lg:flex flex-col justify-between overflow-hidden p-6 xl:p-8">
      {/* Layered gradient backdrop */}
      <div
        aria-hidden
        className="absolute inset-0"
        style={{ background: 'linear-gradient(135deg, hsl(221 83% 38%) 0%, hsl(213 90% 42%) 55%, hsl(222 60% 26%) 100%)' }}
      />
      <div aria-hidden className="absolute -left-16 -top-16 h-64 w-64 rounded-full bg-white/10 blur-3xl" />
      <div aria-hidden className="absolute -bottom-20 -right-10 h-72 w-72 rounded-full bg-fuchsia-400/20 blur-3xl" />
      <div
        aria-hidden
        className="absolute inset-0 opacity-[0.07]"
        style={{
          backgroundImage: 'linear-gradient(white 1px, transparent 1px), linear-gradient(90deg, white 1px, transparent 1px)',
          backgroundSize: '40px 40px',
        }}
      />

      {/* Brand */}
      <div className="relative z-10 flex items-center gap-2.5">
        <div>
          {/* On this deep-gradient panel the wordmark sits on white, so it is
              boxed rather than floated -- the green/blue marks would otherwise
              fight the background. */}
          <span className="inline-flex rounded-md bg-white/95 px-2 py-1">
            <span className="text-sm font-bold tracking-tight text-slate-900">{BRAND_NAME}</span>
          </span>
          <p className="text-xs text-white/60 mt-1">AI-native sales platform</p>
        </div>
      </div>

      {/* The agent constellation — a ring of real agents around the core, with a
          beam sweeping to whichever agent is currently in the spotlight. */}
      <div className="relative z-10 my-3 flex items-center justify-center">
        <div className="relative" style={{ height: SIZE, width: SIZE }}>
          {/* Ambient rotating rings */}
          {[0, 1, 2].map((i) => (
            <motion.div
              key={i}
              aria-hidden
              className="absolute inset-0 rounded-full border border-white/15"
              style={{ margin: `${i * 20}px` }}
              animate={{ rotate: i % 2 === 0 ? 360 : -360 }}
              transition={{ duration: 26 + i * 8, repeat: Infinity, ease: 'linear' }}
            />
          ))}

          {/* Beam from core → active agent */}
          <svg aria-hidden className="absolute inset-0" width={SIZE} height={SIZE}>
            <motion.line
              x1={CENTER}
              y1={CENTER}
              animate={{ x2: beam.x, y2: beam.y }}
              transition={{ type: 'spring', stiffness: 120, damping: 18 }}
              stroke="rgba(255,255,255,0.7)"
              strokeWidth={2}
              strokeLinecap="round"
            />
          </svg>

          {/* Pulsing core — shows the active agent's icon (crossfades on change) */}
          <div className="absolute inset-0 flex items-center justify-center">
            <motion.div
              className="relative flex h-16 w-16 items-center justify-center rounded-2xl bg-white/15 backdrop-blur-xl"
              animate={{ boxShadow: [
                '0 0 0px 0px rgba(255,255,255,0.0)',
                '0 0 34px 5px rgba(255,255,255,0.30)',
                '0 0 0px 0px rgba(255,255,255,0.0)',
              ] }}
              transition={{ duration: 2.6, repeat: Infinity, ease: 'easeInOut' }}
            >
              <AnimatePresence mode="wait">
                <motion.div
                  key={A.id}
                  initial={{ opacity: 0, scale: 0.5, rotate: -20 }}
                  animate={{ opacity: 1, scale: 1, rotate: 0 }}
                  exit={{ opacity: 0, scale: 0.5, rotate: 20 }}
                  transition={{ duration: 0.35 }}
                >
                  <ActiveIcon className="h-8 w-8 text-white" />
                </motion.div>
              </AnimatePresence>
            </motion.div>
          </div>

          {/* Agent nodes — fixed positions; the active one lights up. */}
          {AGENTS.map((a, i) => {
            const p = nodePos(i);
            const on = i === active;
            const NodeIcon = a.icon;
            return (
              <button
                key={a.id}
                type="button"
                onClick={() => setActive(i)}
                title={`${a.title} — ${a.does}`}
                aria-label={a.title}
                className="absolute flex -translate-x-1/2 -translate-y-1/2 flex-col items-center gap-1"
                style={{ left: p.x, top: p.y }}
              >
                <motion.span
                  animate={{ scale: on ? 1.12 : 1 }}
                  transition={{ type: 'spring', stiffness: 200, damping: 15 }}
                  className={`flex h-9 w-9 items-center justify-center rounded-xl border backdrop-blur transition-colors ${
                    on
                      ? 'border-white/70 bg-white text-primary shadow-[0_0_20px_2px_rgba(255,255,255,0.45)]'
                      : 'border-white/20 bg-white/10 text-white/80'
                  }`}
                >
                  <NodeIcon className="h-4 w-4" />
                </motion.span>
                <span className={`whitespace-nowrap rounded-full px-1.5 text-[10px] font-medium transition-colors ${on ? 'text-white' : 'text-white/55'}`}>
                  {a.chip}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Spotlight + workflow + facts */}
      <div className="relative z-10 space-y-3">
        <h2 className="text-xl font-bold leading-tight text-white">
          Meet the agents running your pipeline.
        </h2>

        {/* Active-agent spotlight card — the "what does what", cycling. The card
            is a FIXED-height static container; only the inner text crossfades
            (opacity, no movement) so the panel never shifts as agents change. */}
        <div className="h-[86px] overflow-hidden rounded-xl border border-white/15 bg-white/10 p-2.5 backdrop-blur">
          <AnimatePresence mode="wait">
            <motion.div
              key={A.id}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.25 }}
            >
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/15">
                  <ActiveIcon className="h-4 w-4 text-white" />
                </div>
                <p className="truncate text-sm font-bold text-white">{A.title}</p>
                <span className="ml-auto shrink-0 rounded-full bg-white/15 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-white/80">
                  {A.stage}
                </span>
              </div>
              <p className="mt-2 line-clamp-2 text-xs leading-relaxed text-white/75">{A.does}</p>
            </motion.div>
          </AnimatePresence>
        </div>

        {/* Lead → MQL → SQL → Opportunity → Close — the active agent's stage lights up. */}
        <div className="flex flex-wrap items-center gap-1.5 text-xs font-medium">
          {STAGES.map((step, i, arr) => (
            <div key={step} className="flex items-center gap-1.5">
              <motion.span
                animate={{ scale: A.stage === step ? 1.06 : 1 }}
                transition={{ type: 'spring', stiffness: 200, damping: 15 }}
                className={`rounded-full px-2 py-0.5 backdrop-blur transition-colors ${
                  A.stage === step ? 'bg-white font-semibold text-primary' : 'bg-white/10 text-white/70'
                }`}
              >
                {step}
              </motion.span>
              {i < arr.length - 1 && <span className="text-white/40">→</span>}
            </div>
          ))}
        </div>

        <div className="flex items-center gap-1.5 border-t border-white/15 pt-3 text-xs text-white/55">
          <ShieldCheck className="h-3.5 w-3.5" />
          Secure sign-in · your organization's directory
        </div>
      </div>
    </div>
  );
};

export default AuthShowcasePanel;
