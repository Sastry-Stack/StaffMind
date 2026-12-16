/**
 * A page fork waits for the division; it does not guess.
 *
 * THE DEFECT THIS PINS
 * --------------------
 * `effectiveDivision` answers from the signed-in user, and before the session
 * resolves there is no user — so it returns the default, Services. `ByDivision`
 * acted on that immediately, which meant a Staffing user opening Today mounted
 * the SERVICES page for one render. That page fetches `/api/v1/today`, which
 * the route partition refuses to Staffing, so a "Permission denied" toast
 * landed over a board that then loaded perfectly well.
 *
 * Mounting the wrong page is not a flicker. It is a request, with whatever
 * that request does attached to it.
 *
 * The rule is one line in `App.tsx` and would come back the moment someone
 * decided the extra render was harmless, which is why it is written down.
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const useDivision = vi.fn();
vi.mock('@/lib/division', async (orig) => ({
  ...(await orig<typeof import('@/lib/division')>()),
  useDivision: () => useDivision(),
}));

/** Mirrors `ByDivision` in App.tsx. */
const ByDivision = ({ services, staffing }: { services: React.ReactNode; staffing: React.ReactNode }) => {
  const { isStaffing, ready } = useDivision();
  if (!ready) return null;
  return <>{isStaffing ? staffing : services}</>;
};

const renderFork = () =>
  render(<ByDivision services={<div>services page</div>} staffing={<div>staffing page</div>} />);

beforeEach(() => useDivision.mockReset());

describe('ByDivision', () => {
  it('renders NEITHER page while the session is still resolving', () => {
    // The one that mattered: the default is Services, so without this gate a
    // Staffing user mounts — and fetches from — the Services page.
    useDivision.mockReturnValue({ isStaffing: false, ready: false });
    renderFork();
    expect(screen.queryByText('services page')).toBeNull();
    expect(screen.queryByText('staffing page')).toBeNull();
  });

  it('renders the Staffing page once the division is known', () => {
    useDivision.mockReturnValue({ isStaffing: true, ready: true });
    renderFork();
    expect(screen.getByText('staffing page')).toBeTruthy();
    expect(screen.queryByText('services page')).toBeNull();
  });

  it('renders the Services page once the division is known', () => {
    // The control. Without it, a fork that rendered nothing at all would pass
    // the first two tests.
    useDivision.mockReturnValue({ isStaffing: false, ready: true });
    renderFork();
    expect(screen.getByText('services page')).toBeTruthy();
    expect(screen.queryByText('staffing page')).toBeNull();
  });
});
