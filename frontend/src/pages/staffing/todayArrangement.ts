/**
 * What the Staffing Today board renders, in what order, at what width.
 *
 * Three inputs, one answer:
 *   - `widgets`   what the server says this person arranged (order, visibility, width)
 *   - `fallback`  the board's built-in order, for when that request failed
 *   - `available` the blocks this build actually knows how to draw
 *
 * It is a function rather than four lines inside the page because each of the
 * rules below is one someone could reasonably undo while editing JSX, and none
 * of them would fail loudly if they did: the board would just quietly show the
 * wrong thing.
 */

import type { TodaySpan } from '@/lib/api/endpoints';

export type ArrangedBlock = { key: string; span: TodaySpan };

type Widget = { key: string; visible: boolean; span: TodaySpan };

/**
 * A width, as a column count on the 3-up grid the board lives in.
 *
 * ONE grid rather than a sequence of rows: with three possible widths,
 * grouping blocks into rows by hand would mean deciding what to do with the
 * gap when a wide block and a narrow one do not add up to three — and CSS grid
 * already answers that by flowing the next block into it. A "row" is therefore
 * not a thing this code knows about, which is also why reordering and hiding
 * need no special cases.
 */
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
  // No layout means the request failed, NOT that the board is empty. A board
  // that blanked because a preference could not be read would be a cosmetic
  // feature taking the page down with it — the arrangement is lost for that
  // load, the numbers are not. (A deliberately empty board is a list of
  // widgets that are all `visible: false`, which is a different input and
  // falls through to the filter below.)
  const source: ArrangedBlock[] = widgets.length
    ? widgets.filter((w) => w.visible).map((w) => ({ key: w.key, span: w.span }))
    : [...fallback];

  // A key the server offers that this build cannot draw is skipped rather
  // than rendered as a hole. The two sides ship separately; a catalog entry
  // can arrive before the component that answers it.
  return source.filter((b) => available.has(b.key));
};
