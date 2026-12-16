/**
 * Converting a lead requires notes — but only ASKS when the lead has none.
 *
 * Requested by the org on 2026-08-25, as the other half of making Notes
 * mandatory on the New-lead form. The two halves are deliberately different:
 *
 *   * the FORM requires notes, because there is a human standing there;
 *   * `leads.description` stays NULLABLE server-side, because leads also arrive
 *     by import, D365 migration, webhook and email capture, where there is
 *     nobody to prompt and refusing the row would drop real inbound demand;
 *   * CONVERSION is where the optionality ends. An opportunity is pipeline: it
 *     gets worked by someone who was not on the first call, and "what is the
 *     ask" has no other home on the record.
 *
 * So this dialog is the repair surface for leads that came in without context.
 * It renders the field ONLY for those — a lead captured through the form always
 * has notes, so a rep who fills the form in never sees this box and is never
 * nagged for something they already did.
 *
 * The real gate is `OpportunityService.convert_lead` (tombstone:
 * tests/integration/test_convert_requires_notes_live.py), because Ask StaffMind
 * and the API convert too. This test pins the CLIENT half: that the user gets a
 * fixable field instead of a 422, and that `lead_notes` is only sent when there
 * is something to send — the server ignores it for a lead that already has
 * notes, and what the rep wrote at capture must win.
 *
 * Asserted by source position and shape rather than by rendering: proving
 * "this field appears only for a lead with no description" through the DOM
 * means mocking the lead list, the offerings, the pickers and the dialog, and
 * would still be testing the mock. The conditions ARE the property here.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

/** The convert dialog's own source region — several labels repeat elsewhere. */
const DIALOG = (() => {
  const start = SOURCE.indexOf('{showConvertModal && selected && (');
  expect(start).toBeGreaterThan(-1);
  const end = SOURCE.indexOf('handleConvertLead}', start);
  expect(end).toBeGreaterThan(start);
  return SOURCE.slice(start, end);
})();

/** `handleConvertLead`, from its declaration to the request body. */
const HANDLER = (() => {
  const start = SOURCE.indexOf('const handleConvertLead = async () => {');
  expect(start).toBeGreaterThan(-1);
  return SOURCE.slice(start, SOURCE.indexOf('LeadsApi.convert', start));
})();

describe('convert dialog — notes', () => {
  it('refuses to convert a lead with no notes and nothing typed', () => {
    // The condition, exactly: EITHER the lead already has them OR the user
    // typed some. Anything looser lets a contextless deal into the pipeline.
    expect(HANDLER).toContain(
      "if (!(selected.description || '').trim() && !convertNotes.trim()) {",
    );
  });

  it('refuses through the field guard, so the message lands ON the field', () => {
    // rule 12: a bare toast says WHAT without WHERE. `guard.block` marks the
    // textarea aria-invalid, prints the sentence under it, and focuses it.
    expect(HANDLER).toMatch(/convertGuard\.block\('notes',/);
    expect(HANDLER).not.toMatch(/toast\.error\([^)]*notes/i);
    // Declared on the guard's field union — an unlisted key is a type error,
    // but this pins it as intentional rather than incidental.
    expect(SOURCE).toContain(
      "useFieldGuard<'offering' | 'account' | 'notes'>()",
    );
  });

  it('asks AFTER the account, so the refusals follow the visual field order', () => {
    // `guard.block` scrolls to the field it names. A lead missing both an
    // account and notes must be sent to the account picker first — it is the
    // field above, and the structural one: no opportunity exists without it.
    const account = HANDLER.indexOf("convertGuard.block('account'");
    const notes = HANDLER.indexOf("convertGuard.block('notes'");
    expect(account).toBeGreaterThan(-1);
    expect(notes).toBeGreaterThan(account);
    // Same ordering the server keeps, deliberately (the gate sits after
    // account resolution in `convert_lead`), so both surfaces name the same
    // field first for the same lead.
  });

  it('renders the field ONLY for a lead that has no notes', () => {
    // The whole reason a form-filled lead never sees this box.
    expect(DIALOG).toContain("{!(selected.description || '').trim() && (");
    const guardPos = DIALOG.indexOf("{!(selected.description || '').trim() && (");
    const fieldPos = DIALOG.indexOf('value={convertNotes}');
    expect(fieldPos).toBeGreaterThan(guardPos);
  });

  it('marks the field required and says why it is being asked', () => {
    expect(DIALOG).toContain('Notes / the ask *');
    // Not a bare required-star: a rep seeing a mandatory field they have never
    // seen before needs to know it is the lead's history, not a new policy.
    expect(DIALOG).toMatch(/This lead has no notes/);
    expect(DIALOG).toContain('{...convertGuard.mark(\'notes\')}');
    expect(DIALOG).toContain('<FieldError guard={convertGuard} field="notes" />');
  });

  it('sends lead_notes only when something was typed', () => {
    // Never an empty string: the server treats a present-but-blank value as
    // supplied, and a lead that already has notes must not receive a key at
    // all — the convert dialog does not get to overwrite capture.
    expect(HANDLER).toContain(
      "...(convertNotes.trim() ? { lead_notes: convertNotes.trim() } : {}),",
    );
  });

  it('starts empty every time the dialog opens', () => {
    // Otherwise the second lead converted in a session inherits the first
    // lead's ask — and the gate would pass on text about a different customer.
    const open = SOURCE.slice(
      SOURCE.indexOf('const openConvertModal'),
      SOURCE.indexOf('setShowConvertModal(true);') + 30,
    );
    expect(open).toContain("setConvertNotes('');");
  });
});

describe('the two halves stay different on purpose', () => {
  it('keeps the create form requiring notes in its own right', () => {
    // The convert gate is a SAFETY NET for leads that bypassed the form, not a
    // replacement for asking at capture — where the person with the answer is.
    expect(SOURCE).toContain("createGuard.block('description',");
    expect(SOURCE).toContain('>Notes / the ask *<');
  });

  it('never sends description as a required field on create', () => {
    // Server-side it stays nullable so imports/webhooks/email capture keep
    // working; the create form omits it entirely rather than sending ''.
    expect(SOURCE).toContain(
      "if (newLead.description.trim()) body.description = newLead.description.trim();",
    );
  });
});
