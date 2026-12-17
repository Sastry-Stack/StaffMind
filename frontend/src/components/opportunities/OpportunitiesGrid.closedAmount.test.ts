import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const GRID = readFileSync(
  resolve(__dirname, 'OpportunitiesGrid.tsx'),
  'utf8',
);

const columnBlock = (): string => {
  const start = GRID.indexOf("key: 'booked'");
  expect(start, 'no Closed Amount column in OpportunitiesGrid').toBeGreaterThan(-1);
  const rest = GRID.slice(start + 1);
  const end = rest.indexOf("\n      key: '");
  return end === -1 ? rest : rest.slice(0, end);
};

describe('Opportunities grid — Closed Amount column', () => {
  it('exists and is visible without opening the column picker', () => {
    const block = columnBlock();
    expect(block).toContain("header: 'Closed Amount'");
    expect(block).not.toContain('defaultHidden');
  });

  it('sorts on the COALESCE, not on the raw captured column', () => {
    const block = columnBlock();
    expect(block).toContain("sortKey: 'booked'");
    expect(block).not.toContain("sortKey: 'won_amount'");
  });

  it('exports the amount, its currency AND its provenance', () => {
    const block = columnBlock();
    expect(block).toMatch(/exportField:\s*\[[^\]]*'won_amount'/);
    expect(block).toMatch(/exportField:\s*\[[^\]]*'won_currency'/);
    expect(block).toMatch(/exportField:\s*\[[^\]]*'won_amount_source'/);
  });

  it('tests wonAmount for undefined, never for truthiness', () => {
    const block = columnBlock();
    expect(block).toContain('o.wonAmount !== undefined');
    expect(block).not.toMatch(/!o\.wonAmount\b/);
  });

  it('renders nothing closed for an OPEN deal', () => {
    const block = columnBlock();
    expect(block).toContain('isOpen(o)');
    expect(block).toContain("o.stage === 'closed_lost'");
  });

  it('marks an uncaptured win as an estimate rather than leaving it blank', () => {
    const block = columnBlock();
    expect(block).toContain('est.');
    expect(block).toContain('text-muted-foreground');
    expect(block).toMatch(/title="No closed amount was captured/);
  });

  it('leaves Expected TCV showing the pursuit estimate', () => {
    const tcvStart = GRID.indexOf("key: 'tcv'");
    expect(tcvStart).toBeGreaterThan(-1);
    const tcvBlock = GRID.slice(tcvStart, tcvStart + 900);
    expect(tcvBlock).toContain("header: 'Expected TCV'");
    expect(tcvBlock).toContain('o.value');
    expect(tcvBlock).not.toContain('wonAmount');
  });
});

describe('the adapter feeds the column honestly', () => {
  const ADAPTERS = readFileSync(
    resolve(__dirname, '..', '..', 'lib', 'api', 'adapters.ts'),
    'utf8',
  );

  it('maps a missing won_amount to undefined, not 0', () => {
    expect(ADAPTERS).toContain('r.won_amount === null || r.won_amount === undefined');
    expect(ADAPTERS).toMatch(/wonAmount\s*=/);
  });

  it('does not invent a currency for an uncaptured amount', () => {
    expect(ADAPTERS).toContain('wonCurrency: wonAmount === undefined ? undefined');
  });
});
