import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';

describe('POPOVER_FIT', () => {
  it('opens downward rather than letting Radix choose', () => {
    expect(POPOVER_FIT.side).toBe('bottom');
  });

  it('keeps a margin from the viewport edge', () => {
    expect(POPOVER_FIT.collisionPadding).toBeGreaterThan(0);
  });
});

describe('popoverMaxHeight', () => {
  it('takes the smaller of the preferred height and the space available', () => {
    const { maxHeight } = popoverMaxHeight();
    expect(maxHeight).toMatch(/^min\(/);
    expect(maxHeight).toContain('--radix-popover-content-available-height');
  });

  it('falls back to the preferred height when the variable is absent', () => {
    expect(popoverMaxHeight(30).maxHeight).toBe(
      'min(30rem, var(--radix-popover-content-available-height, 30rem))',
    );
  });
});

describe('every popover in this folder uses it', () => {
  it('leaves none placed by default', () => {
    const dir = __dirname;
    const offenders: string[] = [];

    for (const file of readdirSync(dir)) {
      if (!file.endsWith('.tsx') || file.includes('.test.')) continue;
      const src = readFileSync(join(dir, file), 'utf8');
      let from = src.indexOf('<PopoverContent');
      while (from !== -1) {
        const end = src.indexOf('>', from);
        const tag = src.slice(from, end === -1 ? from + 400 : end);
        if (!tag.includes('POPOVER_FIT')) offenders.push(`${file}: ${tag.slice(0, 60).trim()}…`);
        from = src.indexOf('<PopoverContent', from + 1);
      }
    }

    expect(offenders,
      'A <PopoverContent> without {...POPOVER_FIT} is placed by Radix’s own ' +
      'choice and has no height cap, so on a short viewport it opens upward ' +
      'and runs off the top of the screen. Spread POPOVER_FIT and set ' +
      'style={popoverMaxHeight()}.',
    ).toEqual([]);
  });
});
