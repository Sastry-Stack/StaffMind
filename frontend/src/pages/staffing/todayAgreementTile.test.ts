import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

const today = readFileSync(resolve(__dirname, 'StaffingToday.tsx'), 'utf8');

describe('Today agreement card', () => {
  it('opens the agreement view, not the raw status filter', () => {
    expect(today).toMatch(/tile\('\/accounts\?drill=agreement'\)/);
    expect(today).not.toMatch(/agreement=msa_active/);
  });
});
