/**
 * The order of the primary navigation sections.
 *
 * SALES BEFORE CUSTOMERS, requested by the org on 2026-08-24: the nav follows
 * the working day rather than the data model. A seller opens this app to move
 * deals and reaches Accounts/Contacts in service of that, so
 * Sales -> Customers -> Revenue reads top-to-bottom as the funnel it is.
 *
 * Pinned because nothing else would notice a flip. Section order is pure
 * presentation — no route, role gate or test depended on it, which is exactly
 * why a future edit could quietly restore the old order and no suite would
 * complain. It is also asserted against the SOURCE rather than a render, so it
 * cannot be defeated by a mock, and it needs no DOM.
 *
 * CLAUDE.md rule 10 names the same order; if this test changes, that line has
 * to change with it, or the law contradicts the code.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'AppLayout.tsx'), 'utf-8');

/** The PRIMARY_NAV declaration only — never the rest of the file. Bounded with
 *  a line-ending-agnostic pattern: the original cut at the literal '\nconst ',
 *  which stops matching the moment this file is checked out with CRLF endings. */
function navBlock(): string {
  const start = SOURCE.indexOf('const PRIMARY_NAV');
  expect(start).toBeGreaterThan(-1);
  // Stop at the next top-level const so a later nav-shaped array cannot leak in.
  const rest = SOURCE.slice(start);
  const end = rest.search(/\r?\nconst /);
  return end === -1 ? rest : rest.slice(0, end);
}

/** Items declared under one heading: from that heading to the NEXT heading. */
function itemsUnder(heading: string): string {
  const block = navBlock();
  const from = block.indexOf(`heading: '${heading}'`);
  expect(from, `no such nav heading: ${heading}`).toBeGreaterThan(-1);
  const rest = block.slice(from + heading.length);
  const next = rest.search(/heading:\s*'/);
  return next === -1 ? rest : rest.slice(0, next);
}

/** Section headings in the order PRIMARY_NAV declares them. */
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
    // Revenue after the two record sections, then Work. Named in full so a
    // reorder of ANY section fails here rather than only the swapped pair.
    expect(headings()).toEqual(['Sales', 'Customers', 'Revenue', 'Work']);
  });

  it('still groups the same four entities under the same two headings', () => {
    // The regression that matters more than order: a swap done by hand could
    // move a LINK as well as a heading, and Leads under Customers would be
    // wrong in a way nobody notices until a user complains.
    // Each group is bounded by the NEXT heading. The original bounded it with
    // the literal '},\n  {', which silently stopped matching when the file was
    // checked out CRLF: indexOf returned -1, slice(0, -1) swallowed the rest of
    // the file, and "Sales" appeared to contain /accounts. A brittle boundary
    // in a guard test reads as a product regression, which is worse than no
    // guard — the nav itself had not changed at all.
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
    // Rule 10: Today is the front door and is ungrouped at the top. A section
    // heading appearing before it would bury it.
    const start = SOURCE.indexOf('const PRIMARY_NAV');
    const block = SOURCE.slice(start);
    expect(block.indexOf("'/today'")).toBeLessThan(block.indexOf('heading:'));
  });

  it('is described in the same order by the product tour', () => {
    // The tour narrates the sections aloud; leaving it on the old order makes
    // the app contradict its own walkthrough.
    const tour = readFileSync(
      join(__dirname, '..', 'tour', 'tourSteps.ts'), 'utf-8',
    );
    expect(tour).toContain('Sales, Customers, Revenue and Work');
    expect(tour).not.toContain('Customers, Sales, Revenue and Work');
  });
});
