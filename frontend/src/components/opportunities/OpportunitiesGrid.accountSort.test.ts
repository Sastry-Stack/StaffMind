/**
 * The Account column sorts A-Z / Z-A — asserted against the SOURCE.
 *
 * UAT 2026-09-16: "Allow the Account column in the Opportunity list/grid to be
 * sorted A–Z / Z–A. This will allow users to group Opportunities by Account
 * more easily."
 *
 * Leads and Contacts already sorted by account name; Opportunities was the one
 * grid of the four whose Account column was inert, despite its cell being the
 * identical InlineEditCell + AccountPicker shape. This was a parity fix.
 *
 * Asserted at the source for the same reason the Closed Amount column is: the
 * failure mode here is not an exception, it is a table that reorders by the
 * WRONG THING and says nothing. A column is sortable purely by declaring
 * `sortKey` (DataTable.tsx), and an unrecognised key falls back to created_at
 * server-side rather than erroring — so a `sortKey` with no backing produces a
 * header that clicks, toggles its arrow, and quietly sorts by age. That exact
 * defect is why the Accounts grid had `sortKey` REMOVED from its Industry
 * column. The paired server test is
 * tests/integration/test_opportunity_grid_live.py::
 * test_sort_by_account_name_ascending_and_descending.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const GRID = readFileSync(resolve(__dirname, 'OpportunitiesGrid.tsx'), 'utf8');

/** The Account column's object literal, sliced out so an assertion cannot
 *  accidentally match another column's text elsewhere in a 900-line file. */
const columnBlock = (): string => {
  const start = GRID.indexOf("key: 'account'");
  expect(start, 'no Account column in OpportunitiesGrid').toBeGreaterThan(-1);
  const rest = GRID.slice(start + 1);
  const end = rest.indexOf("\n      key: '");
  return end === -1 ? rest : rest.slice(0, end);
};

describe('Opportunities grid — Account column sorting', () => {
  it('declares the sort key, so the header becomes an asc/desc toggle', () => {
    expect(columnBlock()).toContain("sortKey: 'account'");
  });

  it('sorts on the key the server resolves to a NAME, not on the raw FK', () => {
    // `account_id` would order deals by a random UUID while the cell displays
    // company names — the same disagreement that got Industry un-sorted on the
    // Accounts grid.
    const block = columnBlock();
    expect(block).not.toContain("sortKey: 'account_id'");
    expect(block).not.toContain("sortKey: 'account_name'");
  });

  it('uses the same key the Leads grid already sends, not a new dialect', () => {
    // One sort key for one concept across grids: the server resolves 'account'
    // to Account.name for leads, contacts and now opportunities.
    const leads = readFileSync(
      resolve(__dirname, '../leads/LeadsGrid.tsx'),
      'utf8',
    );
    expect(leads).toContain("sortKey: 'account'");
  });

  it('keeps the cell editable — the header button must not replace the picker', () => {
    // Sorting is a header affordance; the cell is still a click-to-edit
    // AccountPicker. A "fix" that swapped the cell for plain text to make
    // sorting simpler would pass the test above and lose a daily gesture.
    const block = columnBlock();
    expect(block).toContain('InlineEditCell');
    expect(block).toContain('AccountPicker');
  });
});
