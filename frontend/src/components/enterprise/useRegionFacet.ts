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
      });
  }, []);

  const facet = {
    key: 'region_id',
    label: 'Region',
    options: regions.map((r) => ({ value: r.id, label: r.name })),
  };

  return { regions, facet };
}
