import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const GRID = readFileSync(resolve(__dirname, 'OpportunitiesGrid.tsx'), 'utf8');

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
    const block = columnBlock();
    expect(block).not.toContain("sortKey: 'account_id'");
    expect(block).not.toContain("sortKey: 'account_name'");
  });

  it('uses the same key the Leads grid already sends, not a new dialect', () => {
    const leads = readFileSync(
      resolve(__dirname, '../leads/LeadsGrid.tsx'),
      'utf8',
    );
    expect(leads).toContain("sortKey: 'account'");
  });

  it('keeps the cell editable — the header button must not replace the picker', () => {
    const block = columnBlock();
    expect(block).toContain('InlineEditCell');
    expect(block).toContain('AccountPicker');
  });
});
