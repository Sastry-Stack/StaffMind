/**
 * The Staffing Today board's arrangement rules.
 *
 * Each of these is a rule that would fail SILENTLY if someone undid it while
 * editing the page — the board would render, just not what it should. That is
 * precisely the kind of rule worth pinning away from the JSX.
 */

import { describe, expect, it } from 'vitest';

import { SPAN_COLS, arrangeBoard, type ArrangedBlock } from './todayArrangement';
import type { TodaySpan } from '@/lib/api/endpoints';

const FALLBACK: ArrangedBlock[] = [
  { key: 'my_work', span: 'full' },
  { key: 'pipeline_counts', span: 'full' },
  { key: 'positions_donut', span: 'third' },
];
const AVAILABLE = new Set(['my_work', 'pipeline_counts', 'money', 'positions_donut']);

const w = (key: string, visible = true, span: TodaySpan = 'full') => ({ key, visible, span });

describe('arrangeBoard', () => {
  it('renders the saved order, not the built-in one', () => {
    const got = arrangeBoard(
      [w('positions_donut', true, 'third'), w('my_work')],
      FALLBACK,
      AVAILABLE,
    );
    expect(got.map((b) => b.key)).toEqual(['positions_donut', 'my_work']);
  });

  it('carries each block’s saved width through', () => {
    const got = arrangeBoard([w('positions_donut', true, 'two_thirds')], FALLBACK, AVAILABLE);
    expect(got[0].span).toBe('two_thirds');
  });

  it('drops hidden blocks', () => {
    const got = arrangeBoard([w('my_work'), w('pipeline_counts', false)], FALLBACK, AVAILABLE);
    expect(got.map((b) => b.key)).toEqual(['my_work']);
  });

  it('falls back to the built-in order when the layout did not load', () => {
    // THE RULE THAT MATTERS MOST. A board that blanked because a preference
    // could not be read would be a cosmetic feature taking the page down with
    // it. The arrangement is lost for that load; the numbers are not.
    expect(arrangeBoard([], FALLBACK, AVAILABLE)).toEqual(FALLBACK);
  });

  it('distinguishes "did not load" from "the user hid everything"', () => {
    // Both end up showing nothing, and they are NOT the same event: one is a
    // failure the page must not present as a choice, the other is a choice the
    // page must not present as a failure. The page says so; this is the input
    // that lets it tell them apart.
    const hidden = arrangeBoard([w('my_work', false), w('pipeline_counts', false)], FALLBACK, AVAILABLE);
    expect(hidden).toEqual([]);
    expect(arrangeBoard([], FALLBACK, AVAILABLE)).not.toEqual([]);
  });

  it('skips a key this build cannot draw', () => {
    // The catalog is server-owned and the two sides ship separately, so an
    // entry can arrive before the component that answers it. Skipped, not
    // rendered as a hole.
    const got = arrangeBoard([w('my_work'), w('a_widget_from_next_release')], FALLBACK, AVAILABLE);
    expect(got.map((b) => b.key)).toEqual(['my_work']);
  });

  it('skips an undrawable key in the FALLBACK too', () => {
    // The fallback is code, so this looks impossible — until a block is
    // deleted from the page and someone forgets this list, which is exactly
    // when the layout endpoint being down is least convenient.
    expect(arrangeBoard([], [{ key: 'gone', span: 'full' }], AVAILABLE)).toEqual([]);
  });

  it('never mutates the fallback it was handed', () => {
    const fallback = [...FALLBACK];
    arrangeBoard([], fallback, AVAILABLE);
    expect(fallback).toEqual(FALLBACK);
  });
});

describe('SPAN_COLS', () => {
  it('maps every width the server can send', () => {
    // A missing entry renders as `undefined` in a className — no column span,
    // so the block silently collapses to one column whatever it asked for.
    for (const span of ['third', 'two_thirds', 'full'] as const) {
      expect(SPAN_COLS[span]).toMatch(/^lg:col-span-[123]$/);
    }
  });

  it('is ordered narrow to wide, so a wider setting is never a narrower column', () => {
    const cols = (s: TodaySpan) => Number(SPAN_COLS[s].replace('lg:col-span-', ''));
    expect(cols('third')).toBeLessThan(cols('two_thirds'));
    expect(cols('two_thirds')).toBeLessThan(cols('full'));
  });
});
