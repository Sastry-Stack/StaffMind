/**
 * Every grid must FORWARD the Account facet to its query.
 *
 * Reported during the build, 2026-11-18: four accounts ticked, the toolbar
 * said "4 accounts", and the list still showed all 23 deals. The filter was
 * built, rendered, counted and summarised correctly — and the value never
 * reached `fetchPage`, because `account_id` in the params was the deep-link
 * PROP and nothing read `facets.account_id`.
 *
 * That failure is invisible to a component test: the picker worked, the facet
 * worked, the server worked. Only the one line joining them was missing, and
 * only on three of the four grids (Contacts happened to already read both).
 *
 * So this is a source-level guard, in the same spirit as
 * `amountFacetWiring.test.ts`: a facet whose key no grid forwards is a filter
 * that cannot filter, and that is worth failing a build over rather than
 * discovering in UAT a second time.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const read = (p: string) => readFileSync(join(process.cwd(), 'src', p), 'utf8');

/** Comments are stripped first: a line ABOUT `facets.account_id` must not
 *  satisfy a check for the wiring itself. */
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

      // It declares the facet…
      expect(src).toContain(`key: '${facetKey}'`);
      // …and the params object actually READS it. Without this the filter
      // ticks, counts and summarises while changing nothing.
      expect(src).toMatch(
        new RegExp(`${param}:[^,\\n]*facets\\.${facetKey}`),
      );
    });
  });

  it('AccountsGrid forwards the Industry facet too', () => {
    // Industry had no filter at all before 2026-11-18 — a sort arrow and
    // nothing else. Same wiring, same way to get it wrong.
    const src = code(read('components/accounts/AccountsGrid.tsx'));
    expect(src).toContain("key: 'industry_type_id'");
    expect(src).toMatch(/industry_type_id:[^,\n]*facets\.industry_type_id/);
  });

  it('every grid offering saved views names an entity the server accepts', () => {
    // `SAVED_VIEW_ENTITIES` server-side is {opportunities, leads, accounts,
    // contacts}. Accounts and Contacts had the backend support all along and
    // simply never passed the prop, which is why neither page had a Save view
    // control.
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
