/**
 * The New-lead form: field order, and Notes being required.
 *
 * Both requested by the org on 2026-08-25.
 *
 * REGION MOVED UP, directly under the account. It is now largely auto-filled
 * from the selected account, so it belongs beside the thing that fills it —
 * three fields further down, a value that had changed itself was easy to miss.
 *
 * NOTES MOVED LAST AND MADE REQUIRED. Last because it is the only free-text box
 * on the form: sitting between the account and Source Channel it pushed every
 * short structured field below the fold. Required because a lead with no stated
 * ask gives whoever picks it up nothing to act on, and it is what the Deal Coach
 * and the follow-up draft read first.
 *
 * Order is asserted by source position because that IS the property — a render
 * test would have to mock a dozen endpoints to prove which label sits above
 * which. The requirement is asserted in all three places it has to hold, since
 * any one of them alone is a bug: the label (so the user knows), the validation
 * (so submitting says WHERE), and the button (so it cannot be submitted at all).
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

/** Position of a marker inside the create modal only. */
function at(marker: string): number {
  // The create modal is bounded by its Subject field and its Create button;
  // the detail panel reuses several of the same labels.
  const start = SOURCE.indexOf('>Subject *<');
  const end = SOURCE.indexOf('Create lead', start);
  expect(start).toBeGreaterThan(-1);
  expect(end).toBeGreaterThan(start);
  const found = SOURCE.indexOf(marker, start);
  expect(found, `not found in the create modal: ${marker}`).toBeGreaterThan(-1);
  expect(found, `found outside the create modal: ${marker}`).toBeLessThan(end);
  return found;
}

describe('new-lead form field order', () => {
  it('puts Region directly after the account, not below Source Channel', () => {
    // `value={newLead.accountId}` is the create modal's account field; the
    // label text "Account *" also appears on the detail panel.
    expect(at('value={newLead.accountId}')).toBeLessThan(at('>Region *<'));
    expect(at('>Region *<')).toBeLessThan(at('>Source Channel *<'));
  });

  it('puts Notes last — after qualification, just before the buttons', () => {
    const notes = at('>Notes / the ask *<');
    expect(at('>Source Channel *<')).toBeLessThan(notes);
    expect(at('Est. Value (optional)')).toBeLessThan(notes);
    expect(at('Qualification (optional)')).toBeLessThan(notes);
  });

  it('keeps the whole order in one chain', () => {
    // Named end to end so a reorder of ANY pair fails, not only the two moved.
    const order = ['>Subject *<', 'Who is this lead for? *',
                   'value={newLead.accountId}', '>Region *<',
                   '>Source Channel *<', 'Est. Value (optional)',
                   'Qualification (optional)', '>Notes / the ask *<'];
    const positions = order.map(at);
    expect(positions).toEqual([...positions].sort((a, b) => a - b));
  });
});

describe('Notes / the ask is required', () => {
  it('is labelled required', () => {
    expect(SOURCE).toContain('>Notes / the ask *<');
    expect(SOURCE).not.toContain('Notes / the ask (optional)');
  });

  it('blocks submit at the FIELD, not with a bare toast', () => {
    // useFieldGuard marks the textarea, prints the sentence under it and
    // focuses it. A toast would say WHAT without saying WHERE.
    expect(SOURCE).toMatch(/createGuard\.block\('description',/);
    expect(SOURCE).toContain("createGuard.mark('description')");
    expect(SOURCE).toContain('field="description"');
  });

  it('does NOT disable the Create button while it is empty', () => {
    // REVERSED on 2026-08-25, at the org's request. This test used to assert
    // the opposite, on the reasoning that "validation alone leaves an enabled
    // button that refuses on click" — which is precisely what is wanted. A
    // greyed-out button refuses too, it just refuses SILENTLY: it never says
    // which of six fields is missing, and on a form this tall the offender is
    // usually scrolled out of view. Worse, it made the six `createGuard.block`
    // calls dead code, so the mechanism built to point at the field could
    // never run. See Leads.submitButtonsAnswer.test.ts for the page-wide rule.
    expect(SOURCE).not.toMatch(/disabled=\{[\s\S]{0,240}newLead\.description/);
  });

  it('is in the guard’s field union, or the block call is a type error', () => {
    expect(SOURCE).toMatch(/useFieldGuard<[^>]*'description'[^>]*>\(\)/);
  });
});

describe('validation order follows the visible order', () => {
  it('checks the account before the region, and notes last', () => {
    // The guard FOCUSES the field it names. Validating out of order sends the
    // user backwards up the form, which reads as the form losing their place.
    const body = SOURCE.slice(SOURCE.indexOf('const handleCreateLead'));
    const account = body.indexOf("createGuard.block('account'");
    const region = body.indexOf("createGuard.block('region'");
    const description = body.indexOf("createGuard.block('description'");
    expect(account).toBeGreaterThan(-1);
    expect(region).toBeGreaterThan(account);
    expect(description).toBeGreaterThan(region);
  });
});

describe('the requirement is FORM-level only', () => {
  it('does not claim the server requires it', () => {
    // `description` is nullable in the model and optional in LeadCreate, and it
    // must stay that way: leads also arrive by import, webhook and email
    // capture, where there is nobody to prompt. Refusing those would drop real
    // inbound demand. The comment in the form says so; this pins the reasoning
    // next to the code that depends on it.
    expect(SOURCE).toContain('FORM-LEVEL ONLY');
  });
});
