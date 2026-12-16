/**
 * Which divisions an organisation has, on the platform org panel (migration 0112).
 *
 * Pinned: both switches show the org's state; turning one ON saves straight
 * away; turning one OFF asks first and only then saves; the last StaffMind on cannot
 * be turned off at all (an org with no StaffMind is a lockout, not a setting).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  PlatformOrgs: {
    list: vi.fn(), members: vi.fn(), domains: vi.fn(), update: vi.fn(),
    claimDomain: vi.fn(), releaseDomain: vi.fn(),
    suspend: vi.fn(), reinstate: vi.fn(), archive: vi.fn(), create: vi.fn(),
  },
}));

import { OrgDivisionsControl } from './PlatformOrgsPanel';
import { PlatformOrgs, type PlatformOrgSummary } from '@/lib/api/endpoints';

const api = PlatformOrgs as unknown as Record<string, ReturnType<typeof vi.fn>>;

const org = (enabled: string[]): PlatformOrgSummary => ({
  id: 'org-1', name: 'Acme', slug: 'acme', domain: null,
  status: 'active', status_reason: null, status_changed_at: null,
  is_platform: false, sso_enforced: false, subscription_plan: 'standard',
  ai_budget_usd: 0, ai_spent_usd: 0, created_at: '2026-01-01T00:00:00Z',
  counts: { users: 3, accounts: 2, contacts: 1, leads: 0, opportunities: 0 },
  enabled_divisions: enabled,
});

beforeEach(() => {
  vi.clearAllMocks();
  api.update.mockResolvedValue({});
});

describe('org divisions', () => {
  it('shows each StaffMind as on or off', () => {
    render(<OrgDivisionsControl org={org(['staffing'])} onChanged={() => {}} />);
    expect(screen.getByTestId('org-staffmind-services')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('org-staffmind-staffing')).toHaveAttribute('aria-checked', 'true');
  });

  it('never lets the last StaffMind be turned off', () => {
    render(<OrgDivisionsControl org={org(['staffing'])} onChanged={() => {}} />);
    expect(screen.getByTestId('org-staffmind-staffing')).toBeDisabled();
  });

  it('turns a StaffMind on straight away', async () => {
    const changed = vi.fn();
    render(<OrgDivisionsControl org={org(['staffing'])} onChanged={changed} />);
    fireEvent.click(screen.getByTestId('org-staffmind-services'));
    await waitFor(() => expect(api.update).toHaveBeenCalledWith('org-1', { enabled_divisions: ['staffing', 'services'] }));
    expect(changed).toHaveBeenCalled();
  });

  it('asks before turning a StaffMind off, and saves only after the answer', async () => {
    render(<OrgDivisionsControl org={org(['services', 'staffing'])} onChanged={() => {}} />);
    fireEvent.click(screen.getByTestId('org-staffmind-services'));
    expect(api.update).not.toHaveBeenCalled();
    expect(await screen.findByText(/Turn off Services for Acme\?/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Turn off' }));
    await waitFor(() => expect(api.update).toHaveBeenCalledWith('org-1', { enabled_divisions: ['staffing'] }));
  });
});
