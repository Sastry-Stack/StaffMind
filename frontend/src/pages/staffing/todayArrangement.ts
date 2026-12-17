
import type { TodaySpan } from '@/lib/api/endpoints';

export type ArrangedBlock = { key: string; span: TodaySpan };

type Widget = { key: string; visible: boolean; span: TodaySpan };

export const SPAN_COLS: Record<TodaySpan, string> = {
  third: 'lg:col-span-1',
  two_thirds: 'lg:col-span-2',
  full: 'lg:col-span-3',
};

export const arrangeBoard = (
  widgets: Widget[],
  fallback: readonly ArrangedBlock[],
  available: ReadonlySet<string>,
): ArrangedBlock[] => {
  const source: ArrangedBlock[] = widgets.length
    ? widgets.filter((w) => w.visible).map((w) => ({ key: w.key, span: w.span }))
    : [...fallback];

  return source.filter((b) => available.has(b.key));
};
