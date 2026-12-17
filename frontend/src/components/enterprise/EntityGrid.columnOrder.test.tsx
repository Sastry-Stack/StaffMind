import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const SRC = readFileSync(join(process.cwd(), 'src/components/enterprise/EntityGrid.tsx'), 'utf8');

const chooser = (): string =>
  SRC.slice(SRC.indexOf('Choose columns'), SRC.indexOf('exportDataset &&'));

describe('every column is movable', () => {
  it('drives the picker list from the full ordered set, not a non-anchor subset', () => {
    expect(chooser()).toMatch(/\{orderedColumns\.map\(/);
    expect(SRC).not.toContain('orderedNonAnchor');
    expect(SRC).not.toContain('nonAnchor');
  });

  it('never re-pins the declared first column to the front of the order', () => {
    expect(SRC).not.toMatch(/\[columns\[0\],\s*\.\.\./);
  });

  it('renders no second, undraggable row template above the list', () => {
    const list = chooser();
    expect(list).not.toContain('text-muted-foreground/30');
    expect(list).not.toMatch(/\{columns\[0\] && \(/);
    expect(list.match(/\bdraggable\b/g) ?? []).toHaveLength(1);
  });

  it('keeps the whole row dragging, including the mandatory one', () => {
    const list = chooser();
    expect(list).toMatch(/onDrop=\{[^}]*reorderColumn\(dragKey, c\.key\)/);
    expect(list).not.toContain('opacity-60');
  });
});

describe('the identity column is mandatory', () => {
  it('stays visible however the user has ordered or hidden columns', () => {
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
    expect(list).toMatch(/onChange=\{mandatory \? undefined :/);
  });

  it('says it is both always shown AND movable, so the disabled tick reads right', () => {
    expect(chooser()).toMatch(/always shown — drag to reorder/);
  });
});

describe('the export follows the screen', () => {
  it('builds its fields from the ordered visible columns', () => {
    expect(SRC).toMatch(/const exportFields = visibleColumns\.flatMap\(/);
  });
});
