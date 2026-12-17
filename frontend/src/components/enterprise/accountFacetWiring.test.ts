import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const read = (p: string) => readFileSync(join(process.cwd(), 'src', p), 'utf8');

const code = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

const GRIDS: Array<{ file: string; facetKey: string; param: string }> = [
  { file: 'components/opportunities/OpportunitiesGrid.tsx', facetKey: 'account_id', param: 'account_id' },
  { file: 'components/leads/LeadsGrid.tsx', facetKey: 'account_id', param: 'account_id' },
  { file: 'components/contacts/ContactsGrid.tsx', facetKey: 'account_id', param: 'account_id' },
  { file: 'components/accounts/AccountsGrid.tsx', facetKey: 'id', param: 'id' },
];

describe('the Account filter reaches the query', () => {
  GRIDS.forEach(({ file, facetKey, param }) => {
    it(`${file.split('/').pop()} forwards facets.${facetKey}`, () => {
      const src = code(read(file));

      expect(src).toContain(`key: '${facetKey}'`);
      expect(src).toMatch(
        new RegExp(`${param}:[^,\\n]*facets\\.${facetKey}`),
      );
    });
  });

  it('AccountsGrid forwards the Industry facet too', () => {
    const src = code(read('components/accounts/AccountsGrid.tsx'));
    expect(src).toContain("key: 'industry_type_id'");
    expect(src).toMatch(/industry_type_id:[^,\n]*facets\.industry_type_id/);
  });

  it('every grid offering saved views names an entity the server accepts', () => {
    const allowed = new Set(['opportunities', 'leads', 'accounts', 'contacts']);
    const found = GRIDS.map(({ file }) => {
      const m = code(read(file)).match(/savedViewsEntity="([a-z]+)"/);
      return [file, m?.[1]] as const;
    });
    found.forEach(([file, entity]) => {
      expect(entity, `${file} offers no saved views`).toBeTruthy();
      expect(allowed.has(entity as string), `${entity} is not a server entity`).toBe(true);
    });
  });
});
