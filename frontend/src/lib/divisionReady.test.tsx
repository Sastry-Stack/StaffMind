import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const useDivision = vi.fn();
vi.mock('@/lib/division', async (orig) => ({
  ...(await orig<typeof import('@/lib/division')>()),
  useDivision: () => useDivision(),
}));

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
    useDivision.mockReturnValue({ isStaffing: false, ready: true });
    renderFork();
    expect(screen.getByText('services page')).toBeTruthy();
    expect(screen.queryByText('staffing page')).toBeNull();
  });
});
