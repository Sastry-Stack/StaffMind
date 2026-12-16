/**
 * Agent Ops reads as an operations screen, not a product launch page.
 *
 * UAT 2026-08-26. The Overview used to open with a gradient hero: an eyebrow
 * reading "THE AI-NATIVE STAFFMIND", a headline counting "N AI agents on a
 * governed runtime, backed by M specialized capabilities", and a paragraph
 * ending "Every number below is live" — directly above two agent cards that
 * both read "0 runs". The audience here is an admin checking what ran.
 *
 * These are source-level assertions because the property being protected is the
 * ABSENCE of copy, which no amount of rendering can demonstrate. The backend
 * half — the registry's own names and descriptions, which the cards render
 * verbatim — is guarded by tests/test_agent_ops_wording.py.
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const FILES = ['Overview.tsx', 'Activity.tsx', 'AgentsDirectory.tsx', 'AutonomousOps.tsx', 'shared.tsx', 'UsageChartCard.tsx', 'ActivityFilters.tsx'];

/** Source with comments stripped. This matters more than usual here: these
 *  files DOCUMENT the phrases under test (the Overview docstring quotes the
 *  deleted hero verbatim), so an unstripped match would pass or fail on a
 *  sentence of prose rather than on anything a user sees. */
const read = (f: string) =>
  fs.readFileSync(path.resolve(__dirname, f), 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

const SOURCES = FILES.map((f) => [f, read(f)] as const);

/** The vendor register, plus internal vocabulary that means nothing to a user. */
const BANNED = [
  'AI workforce',
  'AI-native',
  'AI organization',
  'AI team',
  'governed runtime',
  'specialized capabilit',
  'Specialized capabilit',
  'building blocks',
  'Agentic',
  'AI Sales Strategist',
  'AI Revenue Executive',
  'AI Research Specialist',
];
// NOT in the list above: "HITL". It is this codebase's real vocabulary — the API
// field is literally `hitl_status` and CLAUDE.md uses the term throughout — so
// banning the substring across whole source files only flags the `HITL_META`
// identifier, which no user reads. What matters is that its LABELS are plain,
// which is asserted directly below.

describe('Agent Ops — no marketing copy', () => {
  it.each(SOURCES)('%s carries none of the banned phrases', (_f, src) => {
    const hits = BANNED.filter((b) => src.includes(b));
    expect(hits).toEqual([]);
  });

  it('no internal identifier is rendered', () => {
    // A dotted skill id ("deal_coach.assess", "quote.draft_narrative") is never
    // shown anywhere in the product — the telemetry service resolves it to the
    // agent's name first. Printing one in a tooltip explained a mapping the
    // reader has only half of, and leaked the vocabulary this pass removed.
    for (const [f, src] of SOURCES) {
      const literals = [...src.matchAll(/'([^']*)'|"([^"]*)"|>([^<>{}]*)</g)]
        .map((m) => m[1] ?? m[2] ?? m[3] ?? '');
      const hits = literals.filter((t) =>
        /(deal_coach|revenue_controller|quote|ask_staffmind)\.[a-z_]+/.test(t));
      expect(hits, `${f} prints an internal skill id`).toEqual([]);
    }
  });

  it('no internal reference code is rendered', () => {
    // MISSION-004 / ADR-009 / RD §G.3 / L0 belong in comments, not on a card.
    for (const [f, src] of SOURCES) {
      const hits = [/\bMISSION-\d+/, /\bADR-\d+/, /\bRD §/, /\bMVP-\d+/]
        .filter((re) => re.test(src));
      expect(hits, `${f} renders an internal reference code`).toEqual([]);
    }
  });
});

describe('approval chips are labelled in plain words', () => {
  // The one place jargon would actually reach a user: these labels are rendered
  // as the status chip on every row of the Activity feed. `not_required` is
  // deliberately "No approval" rather than "Autonomous", so it cannot imply the
  // agent executed a governed action on its own.
  const src = read('shared.tsx');
  const labels = [...src.matchAll(/label: '([^']+)'/g)].map((m) => m[1]);

  it('has a label for every status', () => {
    expect(labels.length).toBeGreaterThanOrEqual(5);
  });

  it.each([
    'HITL', 'L0', 'L1', 'autonomous', 'Autonomous', 'gate', 'mutation',
  ])('no label contains %s', (jargon) => {
    expect(labels.filter((l) => l.includes(jargon))).toEqual([]);
  });
});

describe('no internal identifier is rendered as display text', () => {
  it('the activity feed shows the agent NAME, not its raw id', () => {
    // For most rows `agent_id` is a dotted skill namespace
    // ("deal_coach.assess") that the user sees nowhere else. The telemetry
    // service resolves it to a name for exactly this reason.
    const act = read('Activity.tsx');
    expect(act).not.toMatch(/>\{it\.agent_id\}</);
    expect(act).toMatch(/it\.agent_name/);
  });
});

describe('one label per status, across the whole section', () => {
  // The filter tabs used to carry their own copy of these labels and had
  // already drifted from HITL_META: the tab said "Autonomous", the chip on the
  // rows it filtered said "No approval". Derived now, so they cannot. The
  // choices moved to ActivityFilters when the filters became a card.
  const act = read('ActivityFilters.tsx');

  it('the approval options derive their labels from HITL_META', () => {
    expect(act).toMatch(/label:\s*HITL_META\[k\]\.label/);
  });

  it('hardcodes no approval label', () => {
    // Only the period labels ("1d"…"Custom") and the column labels
    // ("Duration"/"Cost") are literal — those are this card's own vocabulary,
    // not a restatement of a status the table also renders.
    const literals = [...act.matchAll(/label:\s*'([^']+)'/g)].map((m) => m[1]);
    const statusWords = ['Needs review', 'No approval', 'Approved', 'Overridden', 'Rejected'];
    expect(literals.filter((l) => statusWords.includes(l))).toEqual([]);
  });

  it('nothing calls a no-approval run "Autonomous"', () => {
    // It implies the agent executed a governed action on its own.
    for (const [f, src] of SOURCES) {
      expect(src.includes('Autonomous'), `${f} says Autonomous`).toBe(
        f === 'AutonomousOps.tsx',  // the page's own name, a different concept
      );
    }
  });
});

describe('Overview — data first, no hero', () => {
  const src = read('Overview.tsx');

  it('has no gradient hero banner', () => {
    // The hero was a bordered gradient section with a blurred accent orb.
    expect(src).not.toMatch(/bg-gradient-to-br/);
    expect(src).not.toMatch(/blur-3xl/);
  });

  it('has no uppercase tracking eyebrow', () => {
    expect(src).not.toMatch(/uppercase tracking-\[/);
  });

  it('opens on the metric cards', () => {
    // The first thing rendered inside the data boundary is the number row.
    const body = src.slice(src.indexOf('const Inner'));
    const cards = body.indexOf('<MetricCard');
    const firstSection = body.indexOf('<section');
    expect(cards).toBeGreaterThan(-1);
    expect(cards, 'a section is rendered before the numbers').toBeLessThan(firstSection);
  });

  it('states an absence in words rather than an em-dash', () => {
    // "0 runs — median" put a dash where a number belongs, which reads as a
    // broken stat rather than "this has never run".
    expect(src).toMatch(/No runs in the/);
    expect(src).toMatch(/Not run yet/);
  });

  it('counts read "1 run", not "1 runs"', () => {
    // The count was interpolated straight into a hardcoded plural, so a single
    // run rendered "1 runs" on the card.
    expect(src).toMatch(/invocations === 1 \? 'run' : 'runs'/);
  });

  it('claims nothing about governance on a KPI card', () => {
    // "governed + audited" was a virtue claim, and only partly true —
    // requires_hitl_by_default varies per agent.
    expect(src).not.toMatch(/governed \+ audited/);
  });

  it('keeps no Runs or cost card beside the charts that plot them', () => {
    // Those two cards were duplicates of the charts; their totals and their
    // InfoHints moved onto the charts (see UsageTrend.test.tsx).
    expect(src).not.toMatch(/label=\{`Runs · /);
    expect(src).not.toMatch(/label=\{`Model cost · /);
    // The totals moved onto the cards (see UsageChartCard.test.tsx).
    expect(src).toMatch(/title="Model cost"/);
  });
});
