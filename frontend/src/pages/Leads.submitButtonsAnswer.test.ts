/**
 * Every submit button on the Leads page ANSWERS. None of them goes grey.
 *
 * Requested by the org on 2026-08-25 about the Create-lead button, and true of
 * the whole page for the same reason.
 *
 * A button that disables itself on an empty required field is refusing
 * SILENTLY. It says "no" without saying which of six fields is the problem,
 * and on a form tall enough to scroll the offender is usually off screen — so
 * the user hunts. The click is the exact moment they ask "what's missing?"; the
 * fix is to let it land and answer, not to make it unclickable.
 *
 * It was also making working code unreachable. This page declares twelve
 * `useFieldGuard`s and calls `.block()` twenty-odd times — and six submit
 * buttons were disabled on the very conditions those calls exist to explain,
 * so the calls could not run. Two of them (the reassign guard — since moved to
 * the shared ReassignOwnerModal — and the offering /
 * account branches of `convertGuard`) even had their `<FieldError>` rendered in
 * the DOM, permanently empty. `guard.block` marks the field `aria-invalid`,
 * prints the sentence beneath it and SCROLLS TO IT (rule 12) — everything the
 * grey button could not do.
 *
 * The distinction that matters, and the one this file polices:
 *
 *   * DISABLE for work in flight — `loggingActivity`, `sqlApproving`,
 *     `deletingLead`. That prevents a double submit, and the button says
 *     "Approving…" while it does. Nothing for the user to fix.
 *   * DISABLE for a permission or a state the user cannot change from here —
 *     `!editable`, `terminal`. Also legitimate.
 *   * NEVER disable because a field they can see is empty. Refuse at the field.
 *
 * Asserted against source rather than the DOM: rendering all six dialogs means
 * mocking the lead list, offerings, owners, regions and every picker, and the
 * property under test is a property of the code, not of a mock.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

/**
 * The six submit buttons, their handler, and the in-flight flag each is still
 * allowed to disable on (null = must not be disabled at all).
 */
const SUBMITS = [
  { label: 'Create lead',  handler: 'handleCreateLead',      inFlight: null },
  { label: 'Promote',      handler: 'handleConvertLead',     inFlight: null },
  { label: 'Close Lead',   handler: 'handleConfirmClose',    inFlight: null },
  // 'Reassign' left this page on 2026-08-25: the dialog was extracted to the
  // shared components/shared/ReassignOwnerModal (the Deal Workspace needed the
  // same capability). The same two rules are asserted there instead — see
  // ReassignOwnerModal.test.tsx. Removed here rather than left failing, because
  // a test that pins a deleted handler protects nothing.
  { label: 'Log activity', handler: 'handleLogActivity',     inFlight: 'loggingActivity' },
  { label: 'Approve SQL',  handler: 'submitSqlApprove',      inFlight: 'sqlApproving' },
] as const;

/** The opening tag of the button wired to `handler`. */
function openingTag(handler: string): string {
  const click = SOURCE.lastIndexOf(`onClick={${handler}}`);
  expect(click, `no button wired to ${handler}`).toBeGreaterThan(-1);
  const start = SOURCE.lastIndexOf('<button', click);
  // The tag ends at the first '>' that closes it. Attribute values here contain
  // no '>' of their own, so the naive scan is exact for these six.
  const end = SOURCE.indexOf('>', click);
  expect(end).toBeGreaterThan(start);
  return SOURCE.slice(start, end + 1);
}

describe.each(SUBMITS)('$label', ({ handler, inFlight }) => {
  it(inFlight
    ? `is disabled only while ${inFlight} is true`
    : 'is never disabled', () => {
    const tag = openingTag(handler);
    const disabled = /disabled=\{([^}]*)\}/.exec(tag);
    if (!inFlight) {
      expect(disabled, `still gated: ${disabled?.[1]}`).toBeNull();
      return;
    }
    expect(disabled).not.toBeNull();
    // Exactly the in-flight flag — not it OR a field check bolted on beside it,
    // which is how the required-field gate survived on two of these.
    expect(disabled![1].trim()).toBe(inFlight);
  });

  it('does not carry disabled-only styling it can never reach', () => {
    const tag = openingTag(handler);
    if (!inFlight) expect(tag).not.toContain('disabled:');
  });
});

describe('no submit is gated on a field the user can see', () => {
  // The page's form state. A `disabled` expression naming any of these is the
  // defect, wherever it appears — including in code written after this test.
  const FORM_VALUES = [
    'newLead.', 'convertServiceOfferingId', 'convertAccountId', 'convertNotes',
    'closeReason', 'reassignTo', 'sqlApproveRationale', 'activitySubject',
    'activityCustomAt',
  ];

  it.each(FORM_VALUES)('no disabled={…} mentions %s', (value) => {
    const offenders = [...SOURCE.matchAll(/disabled=\{([^}]*)\}/g)]
      .map((m) => m[1])
      .filter((expr) => expr.includes(value));
    expect(offenders).toEqual([]);
  });
});

describe('the guards the buttons now defer to', () => {
  it('blocks every required field of the create form', () => {
    // Six fields, six blocks. This is the code the disabled button made dead.
    for (const field of ['subject', 'dupAck', 'company', 'account', 'region', 'description']) {
      expect(SOURCE).toContain(`createGuard.block('${field}'`);
    }
  });

  it('blocks the convert dialog’s offering and account', () => {
    expect(SOURCE).toContain("convertGuard.block('offering'");
    expect(SOURCE).toContain("convertGuard.block('account'");
  });

  it('blocks the close reason and the activity subject', () => {
    expect(SOURCE).toContain("closeGuard.block('reason'");
    expect(SOURCE).toContain("activityGuard.block('subject'");
    // The new-owner refusal moved with its dialog — asserted in
    // ReassignOwnerModal.test.tsx.
  });

  it('blocks the SQL override reason — a guard that did not exist before', () => {
    // This dialog was the worst case of the pattern: the reason is required
    // only when BANT items are unconfirmed, so the button silently changed its
    // own rules between two leads and never said why.
    expect(SOURCE).toContain("useFieldGuard<'rationale'>()");
    expect(SOURCE).toContain("sqlGuard.block('rationale'");
    expect(SOURCE).toContain("sqlGuard.mark('rationale')");
    expect(SOURCE).toContain('<FieldError guard={sqlGuard} field="rationale" />');
  });

  it('only asks for the SQL reason when the qualification is short', () => {
    // Never on a clean approval — that would be a new demand, not a repair.
    expect(SOURCE).toContain(
      'if (bantMissing.length > 0 && !sqlApproveRationale.trim()) {',
    );
  });

  it('renders a FieldError for every guard a submit defers to', () => {
    for (const guard of ['createGuard', 'convertGuard', 'closeGuard',
                         'activityGuard', 'sqlGuard']) {
      expect(SOURCE, `no <FieldError> for ${guard}`)
        .toContain(`guard={${guard}}`);
    }
  });
});
