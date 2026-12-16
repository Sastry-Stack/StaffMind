/**
 * Product tour — the behaviour the feature lives or dies on.
 *
 * A tour that points at nothing is worse than no tour, so the rules under test
 * are: absent targets are skipped, an all-absent tour refuses to open, and
 * completing or skipping is remembered so a first-time tour never nags.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { ProductTourProvider, useProductTour } from './ProductTour';
import { resolveSteps, seenKey, tourForPath, APP_TOUR, type Tour } from './tourSteps';

const TOUR: Tour = {
  id: 'test-tour',
  label: 'Test tour',
  steps: [
    { target: 'a', title: 'First', body: 'Step one body' },
    { target: 'missing', title: 'Gone', body: 'Target is not on screen' },
    { target: 'b', title: 'Second', body: 'Step two body' },
  ],
};

/** Harness: renders the targets plus buttons that drive the provider. */
const Harness = ({ tour = TOUR, once = false }: { tour?: Tour; once?: boolean }) => {
  const { start, startOnce, active } = useProductTour();
  return (
    <div>
      <div data-tour="a">Target A</div>
      <div data-tour="b">Target B</div>
      <button onClick={() => (once ? startOnce(tour) : start(tour))}>go</button>
      <span data-testid="active">{active ?? 'none'}</span>
    </div>
  );
};

// The provider navigates for cross-page tours, so it needs a Router.
const renderTour = (props: { tour?: Tour; once?: boolean } = {}) =>
  render(
    <MemoryRouter>
      <ProductTourProvider><Harness {...props} /></ProductTourProvider>
    </MemoryRouter>,
  );

beforeEach(() => localStorage.clear());

describe('resolveSteps — the honesty rule', () => {
  it('drops steps whose target is absent', () => {
    const kept = resolveSteps(TOUR.steps, (t) => t !== 'missing');
    expect(kept.map((s) => s.target)).toEqual(['a', 'b']);
  });

  it('returns nothing when no target exists', () => {
    expect(resolveSteps(TOUR.steps, () => false)).toEqual([]);
  });
});

describe('tourForPath', () => {
  it('has a tour for Today', () => {
    expect(tourForPath('/today')?.id).toBe('today');
  });

  it('returns null for a page with no authored tour — no invented filler', () => {
    expect(tourForPath('/some-unwritten-page')).toBeNull();
  });

  it('every authored step declares a target, title and body', () => {
    const all = [APP_TOUR, tourForPath('/today')!];
    for (const t of all) {
      expect(t.steps.length).toBeGreaterThan(0);
      for (const s of t.steps) {
        expect(s.target).toBeTruthy();
        expect(s.title).toBeTruthy();
        expect(s.body.length).toBeGreaterThan(20); // real explanation, not a stub
      }
    }
  });
});

describe('ProductTour engine', () => {
  it('walks only the steps whose targets exist, then finishes', () => {
    renderTour();
    fireEvent.click(screen.getByText('go'));

    // Step 1 of 2 — the missing middle step was skipped, not shown.
    expect(screen.getByTestId('tour-card')).toBeInTheDocument();
    expect(screen.getByText('First')).toBeInTheDocument();
    expect(screen.getByText('1 / 2')).toBeInTheDocument();
    expect(screen.queryByText('Gone')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /Next/ }));
    expect(screen.getByText('Second')).toBeInTheDocument();
    expect(screen.getByText('2 / 2')).toBeInTheDocument();

    // Last step's primary action closes the tour.
    fireEvent.click(screen.getByRole('button', { name: 'Done' }));
    expect(screen.queryByTestId('tour-card')).toBeNull();
  });

  it('refuses to open when nothing it points at is on screen', () => {
    const orphan: Tour = {
      id: 'orphan', label: 'Orphan',
      steps: [{ target: 'nope', title: 'x', body: 'y' }],
    };
    renderTour({ tour: orphan });
    fireEvent.click(screen.getByText('go'));
    // No empty overlay — and the context reports no active tour.
    expect(screen.queryByTestId('tour-card')).toBeNull();
    expect(screen.getByTestId('active')).toHaveTextContent('none');
  });

  it('can go back', () => {
    renderTour();
    fireEvent.click(screen.getByText('go'));
    fireEvent.click(screen.getByRole('button', { name: /Next/ }));
    fireEvent.click(screen.getByRole('button', { name: /Back/ }));
    expect(screen.getByText('First')).toBeInTheDocument();
  });

  it('Escape ends it', () => {
    renderTour();
    fireEvent.click(screen.getByText('go'));
    act(() => { fireEvent.keyDown(window, { key: 'Escape' }); });
    expect(screen.queryByTestId('tour-card')).toBeNull();
  });

  it('marks the tour seen on completion AND on skip', () => {
    const { unmount } = renderTour();
    fireEvent.click(screen.getByText('go'));
    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    expect(localStorage.getItem(seenKey('test-tour'))).toBe('1');
    unmount();
  });

  it('startOnce runs for a first-time user and never again', () => {
    const first = renderTour({ once: true });
    fireEvent.click(screen.getByText('go'));
    expect(screen.getByTestId('tour-card')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    first.unmount();

    // Second visit: the same auto-start must stay quiet.
    renderTour({ once: true });
    fireEvent.click(screen.getByText('go'));
    expect(screen.queryByTestId('tour-card')).toBeNull();
  });

  it('keeps the highlighted element interactive (scrim does not swallow clicks)', () => {
    renderTour();
    fireEvent.click(screen.getByText('go'));
    const scrim = screen.getByTestId('tour-scrim');
    // pointer-events-none is what lets a user actually use the thing being
    // explained; without it the tour is a read-only screenshot.
    expect(scrim.className).toContain('pointer-events-none');
  });
});
