import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'AppLayout.tsx'), 'utf-8');

function navBlock(): string {
  const start = SOURCE.indexOf('const PRIMARY_NAV');
  expect(start).toBeGreaterThan(-1);
  const rest = SOURCE.slice(start);
  const end = rest.search(/\r?\nconst /);
  return end === -1 ? rest : rest.slice(0, end);
}

function itemsUnder(heading: string): string {
  const block = navBlock();
  const from = block.indexOf(`heading: '${heading}'`);
  expect(from, `no such nav heading: ${heading}`).toBeGreaterThan(-1);
  const rest = block.slice(from + heading.length);
  const next = rest.search(/heading:\s*'/);
  return next === -1 ? rest : rest.slice(0, next);
}

function headings(): string[] {
  return [...navBlock().matchAll(/heading:\s*'([^']+)'/g)].map((m) => m[1]);
}

describe('primary navigation order', () => {
  it('puts Sales before Customers', () => {
    const h = headings();
    const sales = h.indexOf('Sales');
    const customers = h.indexOf('Customers');
    expect(sales).toBeGreaterThan(-1);
    expect(customers).toBeGreaterThan(-1);
    expect(sales).toBeLessThan(customers);
  });

  it('keeps the full section order the product documents', () => {
    expect(headings()).toEqual(['Sales', 'Customers', 'Revenue', 'Work']);
  });

  it('still groups the same four entities under the same two headings', () => {
    const salesItems = itemsUnder('Sales');
    expect(salesItems).toContain("'/leads'");
    expect(salesItems).toContain("'/opportunities'");
    expect(salesItems).not.toContain("'/accounts'");
    expect(salesItems).not.toContain("'/contacts'");

    const custItems = itemsUnder('Customers');
    expect(custItems).toContain("'/accounts'");
    expect(custItems).toContain("'/contacts'");
    expect(custItems).not.toContain("'/leads'");
    expect(custItems).not.toContain("'/opportunities'");
  });

  it('keeps Today pinned above every section', () => {
    const start = SOURCE.indexOf('const PRIMARY_NAV');
    const block = SOURCE.slice(start);
    expect(block.indexOf("'/today'")).toBeLessThan(block.indexOf('heading:'));
  });

  it('is described in the same order by the product tour', () => {
    const tour = readFileSync(
      join(__dirname, '..', 'tour', 'tourSteps.ts'), 'utf-8',
    );
    expect(tour).toContain('Sales, Customers, Revenue and Work');
    expect(tour).not.toContain('Customers, Sales, Revenue and Work');
  });
});
