/**
 * The two "new opportunity" forms — the close date is mandatory, and the
 * refusal is a REFUSAL rather than a grey button.
 *
 * UAT 2026-08-26 asked for the close date to be mandatory on both create paths.
 * It already was, in the sense that neither form would submit without it — but
 * both refused SILENTLY, by disabling their own submit button:
 *
 *   * OpportunityQuickCreate  `disabled={saving || !canCreate}`
 *   * OpportunityCreateWizard `disabled={!isStepValid[step]}` (and on Create,
 *     every step's validity)
 *
 * A grey button never says WHICH of five fields is empty, and in the Quick
 * Create it made four already-written `guard.block` calls unreachable — the
 * exact pathology CLAUDE.md rule 12 outlaws. So these are source-level
 * assertions: the property being protected is the ABSENCE of a value-driven
 * `disabled`, which no amount of rendering can demonstrate.
 *
 * Behavioural coverage of the refusal itself lives in DateField.test.tsx (the
 * guard wiring) and useFieldGuard.test.tsx (the mechanism). What cannot be
 * asserted here is caught by the backend instead: `expected_close_date` is
 * required on `OpportunityCreate` (tests/test_opportunity_create_close_date.py),
 * so a dateless create is refused even by a client that ignores these forms.
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const read = (f: string) => {
  const src = fs.readFileSync(path.resolve(__dirname, f), 'utf8');
  // Strip comments FIRST. These files explain the very patterns under test, so
  // a prose mention of `disabled` or `type="date"` would pass or fail the
  // assertion on the strength of a sentence. (Made this mistake three times in
  // one session before writing it down.)
  return src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
};

const QUICK = read('OpportunityQuickCreate.tsx');
const WIZARD = read('OpportunityCreateWizard.tsx');

/** Every `disabled={...}` expression in a file. */
const disabledExprs = (code: string): string[] =>
  [...code.matchAll(/disabled=\{([^}]*)\}/g)].map((m) => m[1].trim());

/** Names that are form VALUES — a button must never gate on one of these. */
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
    // `disabled` is not banned outright — work IN FLIGHT is exactly what it is
    // for. Losing this would trade a silent refusal for a duplicate deal.
    expect(disabledExprs(code).some((e) => /saving|submitting/.test(e))).toBe(true);
  });

  it('uses the shared DateField, not a browser-drawn input', () => {
    expect(code).toContain("from '@/components/shared/DateField'");
    expect(code).not.toMatch(/type="date"/);
  });

  it('does not hand-roll a Popover calendar beside the shared one', () => {
    // Two pickers in one product is how the off-screen bug reached two forms
    // at once (rule 12).
    expect(code).not.toMatch(/<PopoverTrigger/);
  });
});

describe('each form answers a missing close date BY NAME', () => {
  // The two do it differently, so assert each shape rather than a lowest
  // common denominator that would pass on a form that named nothing.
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
    // It used to default to +90 days, which made the field mandatory in name
    // only: the rep never chose the date, so a machine guess went straight into
    // a real forecast period.
    expect(QUICK).not.toMatch(/defaultClose/);
    expect(QUICK).toMatch(/useState\(''\)/);
  });
});

describe('OpportunityCreateWizard — one source of truth for step requirements', () => {
  it('has no second validation map beside firstProblem', () => {
    // `isStepValid` and `firstProblem` both answered "is this step complete?".
    // Two lists drift, and the drift shows up as a button that refuses for a
    // reason the message does not mention.
    expect(WIZARD).not.toMatch(/isStepValid/);
    expect(WIZARD).toMatch(/const firstProblem/);
  });

  it('lands the user on the incomplete STEP before highlighting the field', () => {
    // A highlight cannot land on a field that is not rendered, so the block is
    // deferred a frame past setStep.
    expect(WIZARD).toMatch(/setStep\(firstBad\)/);
    expect(WIZARD).toMatch(/requestAnimationFrame\(\(\) => guard\.block/);
  });
});
