
export const rowLabel = (
  r: { name: string | null; salesperson_user_id: string | null },
): string =>
  r.name ?? (r.salesperson_user_id ? 'Unknown user' : 'Company plan');

export const ROLLUP_CHART_LIMIT = 15;

export const ROLLUP_LENSES = [
  { key: 'gap', label: 'Gap to target' },
  { key: 'target', label: 'Target' },
  { key: 'achieved', label: 'Won (firm)' },
  { key: 'pipeline', label: 'In pipeline' },
] as const;
export type RollupLens = (typeof ROLLUP_LENSES)[number]['key'];

export type RollupRow = {
  name: string;
  salespersonUserId: string | null;
  target: number; achieved: number;
  provisional: number; pipeline: number; gap: number;
};

export const splitRollup = (rows: RollupRow[]): {
  people: RollupRow[]; companyPlan: RollupRow | null;
} => ({
  people: rows.filter((r) => r.salespersonUserId !== null),
  companyPlan: rows.find((r) => r.salespersonUserId === null) ?? null,
});

export const topRollupRows = (
  rows: RollupRow[], lens: RollupLens, limit = ROLLUP_CHART_LIMIT,
): RollupRow[] =>
  [...rows]
    .sort((a, b) => (b[lens] - a[lens]) || a.name.localeCompare(b.name))
    .slice(0, limit);

export const filterRollupRows = (
  rows: RollupRow[], query: string, sort: RollupLens | 'name', desc: boolean,
): RollupRow[] => {
  const q = query.trim().toLowerCase();
  const matched = q ? rows.filter((r) => r.name.toLowerCase().includes(q)) : rows;
  return [...matched].sort((a, b) => {
    const d = sort === 'name'
      ? a.name.localeCompare(b.name)
      : (a[sort] - b[sort]) || a.name.localeCompare(b.name);
    return desc ? -d : d;
  });
};


export const availableLenses = (
  rows: RollupRow[],
): readonly (typeof ROLLUP_LENSES)[number][] =>
  ROLLUP_LENSES.filter((l) => rows.some((r) => r[l.key] !== 0));

export const resolveLens = (
  rows: RollupRow[], wanted: RollupLens,
): RollupLens | null => {
  const open = availableLenses(rows);
  if (open.some((l) => l.key === wanted)) return wanted;
  return open[0]?.key ?? null;
};
