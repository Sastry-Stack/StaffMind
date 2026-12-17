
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
    expect(arrangeBoard([], FALLBACK, AVAILABLE)).toEqual(FALLBACK);
  });

  it('distinguishes "did not load" from "the user hid everything"', () => {
    const hidden = arrangeBoard([w('my_work', false), w('pipeline_counts', false)], FALLBACK, AVAILABLE);
    expect(hidden).toEqual([]);
    expect(arrangeBoard([], FALLBACK, AVAILABLE)).not.toEqual([]);
  });

  it('skips a key this build cannot draw', () => {
    const got = arrangeBoard([w('my_work'), w('a_widget_from_next_release')], FALLBACK, AVAILABLE);
    expect(got.map((b) => b.key)).toEqual(['my_work']);
  });

  it('skips an undrawable key in the FALLBACK too', () => {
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
