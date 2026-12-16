/**
 * TourMenu — the empty state is the main case, so it gets the most tests.
 *
 * Only /today has an authored tour, so on nearly every screen this menu is an
 * absence. It used to render that absence as a DISABLED menu row ("No tour for
 * this page yet"), which reads as a broken button and dead-ends the user. It is
 * now a hint that points at the tour that does exist.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const start = vi.fn();
vi.mock('../tour/ProductTour', () => ({ useProductTour: () => ({ start }) }));

import { TourButton } from './TourMenu';
import { APP_TOUR, ROUTE_TOURS, seenKey } from '../tour/tourSteps';

const openMenu = async (path: string) => {
  render(
    <MemoryRouter initialEntries={[path]}>
      <TourButton />
    </MemoryRouter>,
  );
  // jsdom has no PointerEvent, so Radix's pointerdown path never fires here —
  // open with the keyboard, which is a real user path either way.
  fireEvent.keyDown(screen.getByRole('button', { name: 'Take a tour' }), { key: 'Enter' });
  await screen.findByText('Show me around');
};

beforeEach(() => {
  start.mockReset();
  window.localStorage.clear();
});

describe('TourMenu', () => {
  it('offers the page tour with its real length and first stop', async () => {
    await openMenu('/today');
    const tour = ROUTE_TOURS['/today'];
    const label = screen.getByText(tour.label);
    const row = label.closest('[role="menuitem"]') as HTMLElement;
    // Metadata comes from the tour data — never a hand-written duplicate.
    // Scoped to THIS row: the basics tour happens to be the same length.
    expect(within(row).getByText(new RegExp(`${tour.steps.length} stops`))).toBeInTheDocument();
    expect(within(row).getByText(new RegExp(tour.steps[0].title))).toBeInTheDocument();

    fireEvent.click(label);
    expect(start).toHaveBeenCalledWith(tour);
  });

  it('renders an absence as a hint, NOT a disabled menu row', async () => {
    await openMenu('/accounts');
    expect(screen.getByText(/No tour for this screen yet/)).toBeInTheDocument();
    // The old dead row was a menuitem; the hint must not be one, and nothing in
    // the menu may be disabled — a greyed row reads as broken.
    const items = screen.getAllByRole('menuitem');
    expect(items.every((el) => el.getAttribute('aria-disabled') !== 'true')).toBe(true);
    // ...and it points at the tour that DOES exist rather than dead-ending.
    expect(screen.getByText(APP_TOUR.label)).toBeInTheDocument();
  });

  it('always offers the basics tour and can start it', async () => {
    await openMenu('/accounts');
    fireEvent.click(screen.getByText(APP_TOUR.label));
    expect(start).toHaveBeenCalledWith(APP_TOUR);
  });

  it('marks a tour already opened as Seen — not "completed", since skip counts', async () => {
    window.localStorage.setItem(seenKey(APP_TOUR.id), '1');
    await openMenu('/accounts');
    await waitFor(() => expect(screen.getByText('Seen')).toBeInTheDocument());
    // Still startable — that is the replay path.
    fireEvent.click(screen.getByText(APP_TOUR.label));
    expect(start).toHaveBeenCalledWith(APP_TOUR);
  });
});
