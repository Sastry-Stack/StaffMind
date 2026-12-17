import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'DealDetail.tsx'), 'utf-8');

describe('advancing a deal stage', () => {
  const CODE = SOURCE
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/^\s*\/\/.*$/gm, '');
  const ADVANCE_CALLS = [...CODE.matchAll(/handleAdvanceStage(?!\s*=)/g)];

  it('has exactly one control that advances the stage', () => {
    expect(ADVANCE_CALLS).toHaveLength(2);
    expect([...SOURCE.matchAll(/onConfirm=\{handleAdvanceStage\}/g)]).toHaveLength(1);
  });

  it('keeps that control in the Current-stage panel, not the header', () => {
    const panel = SOURCE.indexOf('Current stage ·');
    const control = SOURCE.indexOf('void handleAdvanceStage()');
    expect(panel).toBeGreaterThan(-1);
    expect(control).toBeGreaterThan(panel);
  });

  it('confirms before advancing past unmet requirements, and never blocks', () => {
    expect(SOURCE).toContain('setConfirmAdvance({');
    expect(SOURCE).toMatch(/guidance, not a lock/);
    expect(SOURCE).not.toMatch(/disabled=\{[^}]*blockingAction/);
  });

  it('still names the destination stage on the surviving control', () => {
    expect(SOURCE).toContain('Advance to {nextLabel}');
  });

  it('no longer renders a bare "Advance Stage" button', () => {
    expect(SOURCE).not.toMatch(/>\s*Advance Stage\s*</);
  });

  it('leaves the other header actions alone', () => {
    for (const id of ['open-edit-deal', 'open-mark-won', 'open-mark-lost',
                      'reopen-closed-lost']) {
      expect(SOURCE).toContain(`data-testid="${id}"`);
    }
  });
});
