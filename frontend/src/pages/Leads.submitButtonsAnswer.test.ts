import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

const SUBMITS = [
  { label: 'Create lead',  handler: 'handleCreateLead',      inFlight: null },
  { label: 'Promote',      handler: 'handleConvertLead',     inFlight: null },
  { label: 'Close Lead',   handler: 'handleConfirmClose',    inFlight: null },
  { label: 'Log activity', handler: 'handleLogActivity',     inFlight: 'loggingActivity' },
  { label: 'Approve SQL',  handler: 'submitSqlApprove',      inFlight: 'sqlApproving' },
] as const;

function openingTag(handler: string): string {
  const click = SOURCE.lastIndexOf(`onClick={${handler}}`);
  expect(click, `no button wired to ${handler}`).toBeGreaterThan(-1);
  const start = SOURCE.lastIndexOf('<button', click);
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
    expect(disabled![1].trim()).toBe(inFlight);
  });

  it('does not carry disabled-only styling it can never reach', () => {
    const tag = openingTag(handler);
    if (!inFlight) expect(tag).not.toContain('disabled:');
  });
});

describe('no submit is gated on a field the user can see', () => {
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
  });

  it('blocks the SQL override reason — a guard that did not exist before', () => {
    expect(SOURCE).toContain("useFieldGuard<'rationale'>()");
    expect(SOURCE).toContain("sqlGuard.block('rationale'");
    expect(SOURCE).toContain("sqlGuard.mark('rationale')");
    expect(SOURCE).toContain('<FieldError guard={sqlGuard} field="rationale" />');
  });

  it('only asks for the SQL reason when the qualification is short', () => {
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
