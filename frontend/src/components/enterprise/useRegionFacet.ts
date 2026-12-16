/**
 * The ONE Region filter facet (rule 12).
 *
 * Four grids now offer a Region header funnel — Accounts, Contacts, Leads and
 * Opportunities. Before this hook the fetch-and-shape block was copy-pasted
 * verbatim in two of them, and adding the other two would have made four
 * copies of the same six lines: four places to fix when the catalog call,
 * the `region_id` param name or the "inactive regions" question changes.
 *
 * It returns BOTH halves because every call site needs both and they must
 * agree:
 *   - `facet`   — the `FacetConfig` for the grid's `facets={[...]}` array,
 *                 keyed `region_id`, which is the API query param on all four
 *                 list routes. Multi-select, because `FacetConfig.multi`
 *                 defaults to true and only a multi facet gets a header funnel
 *                 (see `EntityGrid`'s facet fan-out).
 *   - `regions` — the raw rows, for the Region column's inline-edit <select>.
 *                 Accounts and Opportunities already reused one fetch for
 *                 both purposes; this keeps that property rather than adding
 *                 a second round trip per grid.
 *
 * A failed catalog call leaves the options EMPTY rather than throwing: a grid
 * whose Region funnel offers nothing is honest about having no catalog, while
 * a crashed grid would take the whole list down over a filter.
 */
import { useEffect, useState } from 'react';

import { Regions as RegionsApi } from '@/lib/api/endpoints';

export interface RegionFacetRow {
  id: string;
  name: string;
}

export function useRegionFacet() {
  const [regions, setRegions] = useState<RegionFacetRow[]>([]);

  useEffect(() => {
    RegionsApi.list()
      .then((rs) => setRegions(rs.map((r) => ({ id: r.id, name: r.name }))))
      .catch(() => {
        /* stays empty — see the note above */
      });
  }, []);

  const facet = {
    key: 'region_id',
    label: 'Region',
    options: regions.map((r) => ({ value: r.id, label: r.name })),
  };

  return { regions, facet };
}
