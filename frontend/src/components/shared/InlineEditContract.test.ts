/**
 * Every grid that inline-edits must let a refusal reach the cell.
 *
 * `InlineEditCell` keeps the editor open, red and retryable when `onSave`
 * REJECTS. That only works if the caller's save helper rethrows: a `catch` that
 * toasts and swallows resolves the promise, so the cell treats the refusal as a
 * success — it closes and reverts, leaving a toast pointing at a cell no longer
 * showing the rejected input.
 *
 * Leads had exactly that bug; Accounts, Contacts and Opportunities all shipped
 * with the same one, because each grid wrote its own catch block. A behavioural
 * test can't reach across four pages, so this is a source guard in the shape of
 * tests/test_email_architecture.py: it reads the files and checks the contract
 * they must honour.
 *
 * A new grid that inline-edits gets added to GRIDS. If a grid legitimately
 * stops inline-editing, remove it here — do not weaken the assertion.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

// Proves the guard is not vacuous: a swallowed catch must FAIL it.

const GRIDS = [
  'leads/LeadsGrid.tsx',
  'accounts/AccountsGrid.tsx',
  'contacts/ContactsGrid.tsx',
  'opportunities/OpportunitiesGrid.tsx',
];

const read = (rel: string) =>
  readFileSync(join(__dirname, '..', rel), 'utf8');

/** The `catch (…) { … }` bodies in a file, crudely but sufficiently. */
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
    // If this fails, someone hand-rolled a cell editor — the thing rule 12
    // exists to prevent, and the reason this whole contract holds.
    expect(read(grid)).toContain('InlineEditCell');
  });

  it.each(GRIDS)('%s rethrows a failed inline save', (grid) => {
    const src = read(grid);
    // The save helpers are the catch blocks that report an update failure.
    const saveCatches = catchBodies(src).filter((b) => /Update failed|Reassign failed|Status change failed/.test(b));
    expect(saveCatches.length).toBeGreaterThan(0);
    for (const body of saveCatches) {
      expect(body).toMatch(/throw\s/);
    }
  });
});
