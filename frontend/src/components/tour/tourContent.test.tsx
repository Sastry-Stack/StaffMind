import { describe, it, expect } from 'vitest';

import {
  APP_TOUR, FULL_APP_TOUR, ROUTE_TOURS, DYNAMIC_TOURS,
  resolveSteps, tourForPath,
} from './tourSteps';

const ALL = [APP_TOUR, FULL_APP_TOUR, ...Object.values(ROUTE_TOURS), ...Object.values(DYNAMIC_TOURS)];

describe('authored tour content', () => {
  it('covers the working screens a seller actually lives in', () => {
    for (const path of [
      '/today', '/leads', '/opportunities',
      '/revenue-attainment', '/forecasting', '/approvals', '/activities',
    ]) {
      expect(tourForPath(path), `no tour for ${path}`).not.toBeNull();
    }
  });

  it('resolves a DYNAMIC route by prefix (the Deal Workspace)', () => {
    const t = tourForPath('/opportunities/4f2a8c31-0000-4a00-8000-000000000000');
    expect(t?.id).toBe('deal');
    expect(tourForPath('/opportunities')?.id).toBe('opportunities');
  });

  it('still returns null for a screen with nothing authored', () => {
    expect(tourForPath('/knowledge-base')).toBeNull();
    expect(tourForPath('/settings')).toBeNull();
  });

  it('every step everywhere has a target, a title and a real body', () => {
    for (const tour of ALL) {
      expect(tour.steps.length, `${tour.id} is empty`).toBeGreaterThan(0);
      for (const s of tour.steps) {
        expect(s.target, `${tour.id}: step without target`).toBeTruthy();
        expect(s.title, `${tour.id}: step without title`).toBeTruthy();
        expect(s.body.length, `${tour.id}/${s.title}: body too short`).toBeGreaterThan(30);
      }
    }
  });

  it('tour ids are unique — they are the localStorage "seen" keys', () => {
    const ids = ALL.map((t) => t.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});

describe('the complete app tour', () => {
  it('names a route on every step, so the engine can drive navigation', () => {
    for (const s of FULL_APP_TOUR.steps) {
      expect(s.route, `"${s.title}" has no route`).toBeTruthy();
    }
  });

  it('visits several distinct destinations — it is a walkthrough, not one page', () => {
    const routes = new Set(FULL_APP_TOUR.steps.map((s) => s.route));
    expect(routes.size).toBeGreaterThanOrEqual(6);
  });

  it('survives resolution when NONE of its targets are on screen yet', () => {
    const kept = resolveSteps(FULL_APP_TOUR.steps, () => false);
    expect(kept.length).toBe(FULL_APP_TOUR.steps.length);
  });

  it('still drops a same-page step whose target is missing', () => {
    const mixed = [
      { target: 'here', title: 'On this page', body: 'x'.repeat(40) },
      { route: '/leads', target: 'elsewhere', title: 'Another page', body: 'y'.repeat(40) },
    ];
    const kept = resolveSteps(mixed, () => false);
    expect(kept.map((s) => s.target)).toEqual(['elsewhere']);
  });
});
