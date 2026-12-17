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
    expect(within(row).getByText(new RegExp(`${tour.steps.length} stops`))).toBeInTheDocument();
    expect(within(row).getByText(new RegExp(tour.steps[0].title))).toBeInTheDocument();

    fireEvent.click(label);
    expect(start).toHaveBeenCalledWith(tour);
  });

  it('renders an absence as a hint, NOT a disabled menu row', async () => {
    await openMenu('/accounts');
    expect(screen.getByText(/No tour for this screen yet/)).toBeInTheDocument();
    const items = screen.getAllByRole('menuitem');
    expect(items.every((el) => el.getAttribute('aria-disabled') !== 'true')).toBe(true);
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
    fireEvent.click(screen.getByText(APP_TOUR.label));
    expect(start).toHaveBeenCalledWith(APP_TOUR);
  });
});
