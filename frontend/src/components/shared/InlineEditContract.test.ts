import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';


const GRIDS = [
  'leads/LeadsGrid.tsx',
  'accounts/AccountsGrid.tsx',
  'contacts/ContactsGrid.tsx',
  'opportunities/OpportunitiesGrid.tsx',
];

const read = (rel: string) =>
  readFileSync(join(__dirname, '..', rel), 'utf8');

const catchBodies = (src: string): string[] =>
  [...src.matchAll(/catch\s*\([^)]*\)\s*\{([\s\S]*?)\n\s{0,6}\}/g)].map((m) => m[1]);

describe('inline-edit contract', () => {
  it('fails when a save helper swallows the error', () => {
    const swallowed = `
      } catch (err) {
        toast.error(formatApiError(err, 'Update failed'));
      }
    `;
    const bodies = catchBodies(swallowed)
      .filter((b) => /Update failed/.test(b));
    expect(bodies.length).toBe(1);
    expect(bodies[0]).not.toMatch(/throw\s/);
  });

  it.each(GRIDS)('%s still uses the shared InlineEditCell', (grid) => {
    expect(read(grid)).toContain('InlineEditCell');
  });

  it.each(GRIDS)('%s rethrows a failed inline save', (grid) => {
    const src = read(grid);
    const saveCatches = catchBodies(src).filter((b) => /Update failed|Reassign failed|Status change failed/.test(b));
    expect(saveCatches.length).toBeGreaterThan(0);
    for (const body of saveCatches) {
      expect(body).toMatch(/throw\s/);
    }
  });
});
