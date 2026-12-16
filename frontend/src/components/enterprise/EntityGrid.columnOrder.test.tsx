/**
 * Every column is movable; the identity column is mandatory.
 *
 * UAT 2026-09-16: "Currently, Opportunity is fixed/greyed out as the first
 * column. Change the column configuration so that Account can be moved ahead of
 * Opportunity and set as the first column."
 *
 * Drag-to-reorder already existed — the identity column (the clickable name)
 * was simply fenced out of it, and rendered above the list as a greyed,
 * undraggable row. Unpinning it means keeping two properties apart that used to
 * travel together:
 *
 *   MOVABLE   — now true of every column, the identity one included.
 *   MANDATORY — still true of the identity column alone. It can go anywhere,
 *               but it can never be unticked, because a row with no clickable
 *               name has no way into the record.
 *
 * These pin the second property, because it is the half a future "the anchor is
 * just a column now, simplify this" pass would happily delete. The ORDERING
 * half is pure and unit-tested in `gridPrefs.test.ts` (`orderedColumnKeys`),
 * including the migration for orders saved while the column was still pinned.
 *
 * Asserted against the SOURCE rather than a render, for the same reason
 * `AppLayout.logoHome.test.tsx` is: EntityGrid pulls in the router, react-query,
 * saved views, export, facets and a dozen menus, so mounting it here would test
 * the harness more than the contract. What is at risk is structural.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const SRC = readFileSync(join(process.cwd(), 'src/components/enterprise/EntityGrid.tsx'), 'utf8');

/** The column chooser's popover body. */
const chooser = (): string =>
  SRC.slice(SRC.indexOf('Choose columns'), SRC.indexOf('exportDataset &&'));

describe('every column is movable', () => {
  it('drives the picker list from the full ordered set, not a non-anchor subset', () => {
    expect(chooser()).toMatch(/\{orderedColumns\.map\(/);
    // The old shape: the anchor was excluded from the orderable columns.
    expect(SRC).not.toContain('orderedNonAnchor');
    expect(SRC).not.toContain('nonAnchor');
  });

  it('never re-pins the declared first column to the front of the order', () => {
    // `[columns[0], ...rest]` is exactly what the UAT asked to remove.
    expect(SRC).not.toMatch(/\[columns\[0\],\s*\.\.\./);
  });

  it('renders no second, undraggable row template above the list', () => {
    // The anchor used to render outside the loop with a decorative grip at 30%
    // opacity and no drag handlers at all.
    const list = chooser();
    expect(list).not.toContain('text-muted-foreground/30');
    expect(list).not.toMatch(/\{columns\[0\] && \(/);
    // One row template, and it is draggable.
    // A word boundary, so the word "undraggable" in the explanatory comment above that row
    // does not count as a second template.
    expect(list.match(/\bdraggable\b/g) ?? []).toHaveLength(1);
  });

  it('keeps the whole row dragging, including the mandatory one', () => {
    const list = chooser();
    expect(list).toMatch(/onDrop=\{[^}]*reorderColumn\(dragKey, c\.key\)/);
    // The mandatory row is not dimmed: dimming said "inert" about the entire
    // row when only its checkbox is.
    expect(list).not.toContain('opacity-60');
  });
});

describe('the identity column is mandatory', () => {
  it('stays visible however the user has ordered or hidden columns', () => {
    // The rule the enhancement must NOT relax. `anchorKey` is the column the
    // grid DECLARES first, so this holds wherever the user drags it.
    expect(SRC).toMatch(
      /visibleColumns = orderedColumns\.filter\(\(c\) => c\.key === anchorKey \|\| !hiddenCols\.has\(c\.key\)\)/,
    );
    expect(SRC).toMatch(/const anchorKey = columns\[0\]\?\.key/);
  });

  it('offers no tick to turn it off', () => {
    const list = chooser();
    expect(list).toMatch(/const mandatory = c\.key === anchorKey/);
    expect(list).toMatch(/checked=\{mandatory \|\| !hiddenCols\.has\(c\.key\)\}/);
    expect(list).toMatch(/disabled=\{mandatory\}/);
    // No onChange on the mandatory row — nothing to fire, and nothing that a
    // future refactor could re-enable by dropping `disabled` alone.
    expect(list).toMatch(/onChange=\{mandatory \? undefined :/);
  });

  it('says it is both always shown AND movable, so the disabled tick reads right', () => {
    // A disabled checkbox with no explanation reads as a bug. The label is the
    // only thing that tells a screen-reader user the row still drags.
    expect(chooser()).toMatch(/always shown — drag to reorder/);
  });
});

describe('the export follows the screen', () => {
  it('builds its fields from the ordered visible columns', () => {
    // So a user who drags Account first gets Account first in the CSV. The
    // server honours the order it is asked for (`export_rules.select_columns`),
    // which is why nothing else had to change for this.
    expect(SRC).toMatch(/const exportFields = visibleColumns\.flatMap\(/);
  });
});
