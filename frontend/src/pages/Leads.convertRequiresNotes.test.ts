import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

const DIALOG = (() => {
  const start = SOURCE.indexOf('{showConvertModal && selected && (');
  expect(start).toBeGreaterThan(-1);
  const end = SOURCE.indexOf('handleConvertLead}', start);
  expect(end).toBeGreaterThan(start);
  return SOURCE.slice(start, end);
})();

const HANDLER = (() => {
  const start = SOURCE.indexOf('const handleConvertLead = async () => {');
  expect(start).toBeGreaterThan(-1);
  return SOURCE.slice(start, SOURCE.indexOf('LeadsApi.convert', start));
})();

describe('convert dialog — notes', () => {
  it('refuses to convert a lead with no notes and nothing typed', () => {
    expect(HANDLER).toContain(
      "if (!(selected.description || '').trim() && !convertNotes.trim()) {",
    );
  });

  it('refuses through the field guard, so the message lands ON the field', () => {
    expect(HANDLER).toMatch(/convertGuard\.block\('notes',/);
    expect(HANDLER).not.toMatch(/toast\.error\([^)]*notes/i);
    expect(SOURCE).toContain(
      "useFieldGuard<'offering' | 'account' | 'notes'>()",
    );
  });

  it('asks AFTER the account, so the refusals follow the visual field order', () => {
    const account = HANDLER.indexOf("convertGuard.block('account'");
    const notes = HANDLER.indexOf("convertGuard.block('notes'");
    expect(account).toBeGreaterThan(-1);
    expect(notes).toBeGreaterThan(account);
  });

  it('renders the field ONLY for a lead that has no notes', () => {
    expect(DIALOG).toContain("{!(selected.description || '').trim() && (");
    const guardPos = DIALOG.indexOf("{!(selected.description || '').trim() && (");
    const fieldPos = DIALOG.indexOf('value={convertNotes}');
    expect(fieldPos).toBeGreaterThan(guardPos);
  });

  it('marks the field required and says why it is being asked', () => {
    expect(DIALOG).toContain('Notes / the ask *');
    expect(DIALOG).toMatch(/This lead has no notes/);
    expect(DIALOG).toContain('{...convertGuard.mark(\'notes\')}');
    expect(DIALOG).toContain('<FieldError guard={convertGuard} field="notes" />');
  });

  it('sends lead_notes only when something was typed', () => {
    expect(HANDLER).toContain(
      "...(convertNotes.trim() ? { lead_notes: convertNotes.trim() } : {}),",
    );
  });

  it('starts empty every time the dialog opens', () => {
    const open = SOURCE.slice(
      SOURCE.indexOf('const openConvertModal'),
      SOURCE.indexOf('setShowConvertModal(true);') + 30,
    );
    expect(open).toContain("setConvertNotes('');");
  });
});

describe('the two halves stay different on purpose', () => {
  it('keeps the create form requiring notes in its own right', () => {
    expect(SOURCE).toContain("createGuard.block('description',");
    expect(SOURCE).toContain('>Notes / the ask *<');
  });

  it('never sends description as a required field on create', () => {
    expect(SOURCE).toContain(
      "if (newLead.description.trim()) body.description = newLead.description.trim();",
    );
  });
});
