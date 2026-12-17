import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const FILES = ['Overview.tsx', 'Activity.tsx', 'AgentsDirectory.tsx', 'AutonomousOps.tsx', 'shared.tsx', 'UsageChartCard.tsx', 'ActivityFilters.tsx'];

const read = (f: string) =>
  fs.readFileSync(path.resolve(__dirname, f), 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

const SOURCES = FILES.map((f) => [f, read(f)] as const);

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

describe('Agent Ops — no marketing copy', () => {
  it.each(SOURCES)('%s carries none of the banned phrases', (_f, src) => {
    const hits = BANNED.filter((b) => src.includes(b));
    expect(hits).toEqual([]);
  });

  it('no internal identifier is rendered', () => {
    for (const [f, src] of SOURCES) {
      const literals = [...src.matchAll(/'([^']*)'|"([^"]*)"|>([^<>{}]*)</g)]
        .map((m) => m[1] ?? m[2] ?? m[3] ?? '');
      const hits = literals.filter((t) =>
        /(deal_coach|revenue_controller|quote|ask_staffmind)\.[a-z_]+/.test(t));
      expect(hits, `${f} prints an internal skill id`).toEqual([]);
    }
  });

  it('no internal reference code is rendered', () => {
    for (const [f, src] of SOURCES) {
      const hits = [/\bMISSION-\d+/, /\bADR-\d+/, /\bRD §/, /\bMVP-\d+/]
        .filter((re) => re.test(src));
      expect(hits, `${f} renders an internal reference code`).toEqual([]);
    }
  });
});

describe('approval chips are labelled in plain words', () => {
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
    const act = read('Activity.tsx');
    expect(act).not.toMatch(/>\{it\.agent_id\}</);
    expect(act).toMatch(/it\.agent_name/);
  });
});

describe('one label per status, across the whole section', () => {
  const act = read('ActivityFilters.tsx');

  it('the approval options derive their labels from HITL_META', () => {
    expect(act).toMatch(/label:\s*HITL_META\[k\]\.label/);
  });

  it('hardcodes no approval label', () => {
    const literals = [...act.matchAll(/label:\s*'([^']+)'/g)].map((m) => m[1]);
    const statusWords = ['Needs review', 'No approval', 'Approved', 'Overridden', 'Rejected'];
    expect(literals.filter((l) => statusWords.includes(l))).toEqual([]);
  });

  it('nothing calls a no-approval run "Autonomous"', () => {
    for (const [f, src] of SOURCES) {
      expect(src.includes('Autonomous'), `${f} says Autonomous`).toBe(
        f === 'AutonomousOps.tsx',
      );
    }
  });
});

describe('Overview — data first, no hero', () => {
  const src = read('Overview.tsx');

  it('has no gradient hero banner', () => {
    expect(src).not.toMatch(/bg-gradient-to-br/);
    expect(src).not.toMatch(/blur-3xl/);
  });

  it('has no uppercase tracking eyebrow', () => {
    expect(src).not.toMatch(/uppercase tracking-\[/);
  });

  it('opens on the metric cards', () => {
    const body = src.slice(src.indexOf('const Inner'));
    const cards = body.indexOf('<MetricCard');
    const firstSection = body.indexOf('<section');
    expect(cards).toBeGreaterThan(-1);
    expect(cards, 'a section is rendered before the numbers').toBeLessThan(firstSection);
  });

  it('states an absence in words rather than an em-dash', () => {
    expect(src).toMatch(/No runs in the/);
    expect(src).toMatch(/Not run yet/);
  });

  it('counts read "1 run", not "1 runs"', () => {
    expect(src).toMatch(/invocations === 1 \? 'run' : 'runs'/);
  });

  it('claims nothing about governance on a KPI card', () => {
    expect(src).not.toMatch(/governed \+ audited/);
  });

  it('keeps no Runs or cost card beside the charts that plot them', () => {
    expect(src).not.toMatch(/label=\{`Runs · /);
    expect(src).not.toMatch(/label=\{`Model cost · /);
    expect(src).toMatch(/title="Model cost"/);
  });
});
