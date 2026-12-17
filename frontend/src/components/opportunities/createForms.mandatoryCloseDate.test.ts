import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const read = (f: string) => {
  const src = fs.readFileSync(path.resolve(__dirname, f), 'utf8');
  return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
};

const QUICK = read('OpportunityQuickCreate.tsx');
const WIZARD = read('OpportunityCreateWizard.tsx');

const disabledExprs = (code: string): string[] =>
  [...code.matchAll(/disabled=\{([^}]*)\}/g)].map((m) => m[1].trim());

const FORM_VALUES = [
  'canCreate', 'isStepValid', 'expectedClose', 'name', 'accountId',
  'offeringId', 'serviceOfferingId', 'regionId', 'value',
];

describe.each([
  ['OpportunityQuickCreate', QUICK],
  ['OpportunityCreateWizard', WIZARD],
])('%s — mandatory without a silent refusal', (label, code) => {
  it('never disables a button on a form value', () => {
    const offenders = disabledExprs(code).filter((e) =>
      FORM_VALUES.some((v) => new RegExp(`\\b${v}\\b`).test(e)),
    );
    expect(offenders, `${label}: disabled on a form value — refuses silently`).toEqual([]);
  });

  it('still guards against double-submit', () => {
    expect(disabledExprs(code).some((e) => /saving|submitting/.test(e))).toBe(true);
  });

  it('uses the shared DateField, not a browser-drawn input', () => {
    expect(code).toContain("from '@/components/shared/DateField'");
    expect(code).not.toMatch(/type="date"/);
  });

  it('does not hand-roll a Popover calendar beside the shared one', () => {
    expect(code).not.toMatch(/<PopoverTrigger/);
  });
});

describe('each form answers a missing close date BY NAME', () => {
  it('Quick Create blocks the field directly', () => {
    expect(QUICK).toMatch(/guard\.block\(\s*'expectedClose'/);
  });

  it('the wizard routes it through firstProblem, which returns the field key', () => {
    expect(WIZARD).toMatch(/return \[\s*'expectedClose'/);
    expect(WIZARD).toMatch(/guard\.block\(problem\[0\], problem\[1\]\)/);
  });
});

describe('OpportunityQuickCreate — no pre-filled guess', () => {
  it('opens with an EMPTY close date', () => {
    expect(QUICK).not.toMatch(/defaultClose/);
    expect(QUICK).toMatch(/useState\(''\)/);
  });
});

describe('OpportunityCreateWizard — one source of truth for step requirements', () => {
  it('has no second validation map beside firstProblem', () => {
    expect(WIZARD).not.toMatch(/isStepValid/);
    expect(WIZARD).toMatch(/const firstProblem/);
  });

  it('lands the user on the incomplete STEP before highlighting the field', () => {
    expect(WIZARD).toMatch(/setStep\(firstBad\)/);
    expect(WIZARD).toMatch(/requestAnimationFrame\(\(\) => guard\.block/);
  });
});
