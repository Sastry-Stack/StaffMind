/**
 * There is exactly ONE way to advance a deal's stage.
 *
 * The Deal Workspace used to offer two: "Advance Stage" in the record header and
 * "Advance to <next>" in the Current-stage panel. Both called the same
 * `handleAdvanceStage`, so it was one operation rendered twice — and the header
 * version was the weaker of the pair, naming neither the target stage nor the
 * entry criteria the panel spells out. Removed at the org's request
 * (2026-08-24); CLAUDE.md rule 12 wants one canonical affordance per capability.
 *
 * Asserted against the SOURCE for two reasons: the duplicate had no
 * `data-testid` to hang a render test on, and the property worth protecting is
 * structural — "how many controls invoke this handler" — not visual.
 *
 * The second test is the one that matters more. Deleting the duplicate is easy
 * to get wrong in the other direction: remove the PANEL instead and the deal can
 * never be advanced from the UI at all, in any state, with nothing failing.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'DealDetail.tsx'), 'utf-8');

describe('advancing a deal stage', () => {
  // `handleAdvanceStage` is no longer bound to a button directly: since
  // 2026-08-31 the control asks for confirmation first when the stage's
  // requirements are unmet, so the click handler is an inline branch and the
  // handler itself is reached either from it or from the dialog's onConfirm.
  //
  // The property being protected has NOT changed — one control, in the panel.
  // These now assert that property instead of one literal identifier, which is
  // what the original was using as a proxy for it.
  // Comments are stripped first: one of them NAMES the handler while
  // explaining the 2026-08-24 de-duplication, and a guard that counts its own
  // explanation teaches the next reader to delete the explanation.
  const CODE = SOURCE
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/^\s*\/\/.*$/gm, '');
  const ADVANCE_CALLS = [...CODE.matchAll(/handleAdvanceStage(?!\s*=)/g)];

  it('has exactly one control that advances the stage', () => {
    // Two references, one control: the button's own handler, and the
    // confirmation dialog that the same click opens. A THIRD would mean a
    // second affordance somewhere on the page — the regression this file
    // exists for.
    expect(ADVANCE_CALLS).toHaveLength(2);
    expect([...SOURCE.matchAll(/onConfirm=\{handleAdvanceStage\}/g)]).toHaveLength(1);
  });

  it('keeps that control in the Current-stage panel, not the header', () => {
    // The panel is identified by its own heading text, which sits above the
    // button. If the surviving control ever moves back into the header block,
    // this ordering breaks.
    const panel = SOURCE.indexOf('Current stage ·');
    const control = SOURCE.indexOf('void handleAdvanceStage()');
    expect(panel).toBeGreaterThan(-1);
    expect(control).toBeGreaterThan(panel);
  });

  it('confirms before advancing past unmet requirements, and never blocks', () => {
    // The org asked for a confirmation rather than a refusal (2026-08-31): the
    // readiness strip is guidance, the stage rules still refuse a genuinely
    // invalid move server-side, and a rep who knows the proposal went out by
    // other means must have a way through.
    expect(SOURCE).toContain('setConfirmAdvance({');
    expect(SOURCE).toMatch(/guidance, not a lock/);
    // The advance control must never disable itself on readiness.
    expect(SOURCE).not.toMatch(/disabled=\{[^}]*blockingAction/);
  });

  it('still names the destination stage on the surviving control', () => {
    // The reason the panel version was the one kept. A button reading merely
    // "Advance Stage" makes the user guess where the deal is going.
    expect(SOURCE).toContain('Advance to {nextLabel}');
  });

  it('no longer renders a bare "Advance Stage" button', () => {
    // Guards the specific regression: someone re-adding the header shortcut.
    expect(SOURCE).not.toMatch(/>\s*Advance Stage\s*</);
  });

  it('leaves the other header actions alone', () => {
    // The removal touched one sibling in a shared branch, so the neighbours are
    // pinned by their test ids -- losing Mark Won or Edit here would be a far
    // worse regression than the duplicate it replaced.
    for (const id of ['open-edit-deal', 'open-mark-won', 'open-mark-lost',
                      'reopen-closed-lost']) {
      expect(SOURCE).toContain(`data-testid="${id}"`);
    }
  });
});
