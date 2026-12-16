/**
 * Sign-in domains, on the platform org panel.
 *
 * The screen exists because of a real failure: a user on a `@pinacca.in`
 * address could not sign in, their account was perfect, and the domain was
 * simply not claimed. Nothing in the product could add it — the only `domain`
 * field reachable by an operator wrote a column no login path reads.
 *
 * Three properties are worth pinning:
 *
 *   * an org with NO domains says so in the strongest terms available, because
 *     that state means nobody can sign in at all and it must not render as a
 *     tidy "nothing here yet";
 *   * a refusal from the server lands ON the field, not in a floating toast —
 *     "that domain belongs to someone else" is about the thing they typed;
 *   * the Add button is never disabled for an empty value. A grey button
 *     refuses silently (CLAUDE.md rule 12); let the click land and answer it.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  PlatformOrgs: {
    list: vi.fn(), members: vi.fn(), domains: vi.fn(),
    claimDomain: vi.fn(), releaseDomain: vi.fn(),
    suspend: vi.fn(), reinstate: vi.fn(), archive: vi.fn(), create: vi.fn(),
  },
}));

import { PlatformOrgsPanel } from './PlatformOrgsPanel';
import { PlatformOrgs } from '@/lib/api/endpoints';

const api = PlatformOrgs as unknown as Record<string, ReturnType<typeof vi.fn>>;

const ORG = {
  id: 'org-1', name: 'Pinacca', slug: 'pinacca', domain: 'pinacca.com',
  status: 'active', status_reason: null, status_changed_at: null,
  is_platform: false, sso_enforced: false, subscription_plan: 'standard',
  ai_budget_usd: 0, ai_spent_usd: 0, created_at: '2026-01-01T00:00:00Z',
  counts: { users: 3, accounts: 2, contacts: 1, leads: 0, opportunities: 0 },
};

const domain = (id: string, name: string, primary = false) => ({
  id, domain: name, is_primary: primary, is_verified: false,
  created_at: '2026-01-01T00:00:00Z',
});

/** Render, then open the org's details so the domains section mounts. */
const openDetails = async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PlatformOrgsPanel />
    </QueryClientProvider>,
  );
  const toggle = await screen.findByRole('button', { name: /Domains & users/i });
  fireEvent.click(toggle);
};

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue({ items: [ORG], total: 1, limit: 25, offset: 0 });
  api.members.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  api.domains.mockResolvedValue({ items: [domain('d1', 'pinacca.com', true)] });
  api.claimDomain.mockResolvedValue(domain('d2', 'pinacca.in'));
});

describe('PlatformOrgsPanel — sign-in domains', () => {
  it('lists the domains that actually reach sign-in', async () => {
    await openDetails();
    expect(await screen.findByText('pinacca.com')).toBeInTheDocument();
    expect(api.domains).toHaveBeenCalledWith('org-1');
  }, 30_000);

  it('claims a new domain', async () => {
    await openDetails();
    const input = await screen.findByLabelText(/Add a sign-in domain/i);
    fireEvent.change(input, { target: { value: 'pinacca.in' } });
    fireEvent.click(screen.getByRole('button', { name: /Add domain/i }));

    await waitFor(() => expect(api.claimDomain).toHaveBeenCalledWith('org-1', 'pinacca.in'));
  }, 30_000);

  it('puts a server refusal ON the field, not just in a toast', async () => {
    // A 409 is about the value they typed. Floating it above the form is how
    // someone retypes the same domain three times.
    api.claimDomain.mockRejectedValue(
      new Error("'pinacca.in' is already claimed by another organization."),
    );
    await openDetails();
    const input = await screen.findByLabelText(/Add a sign-in domain/i);
    fireEvent.change(input, { target: { value: 'pinacca.in' } });
    fireEvent.click(screen.getByRole('button', { name: /Add domain/i }));

    await waitFor(() => expect(input).toHaveAttribute('aria-invalid', 'true'));
  }, 30_000);

  it('does not disable Add on an empty value — it answers the click', async () => {
    await openDetails();
    const button = await screen.findByRole('button', { name: /Add domain/i });
    expect(button).not.toBeDisabled();

    fireEvent.click(button);
    const input = screen.getByLabelText(/Add a sign-in domain/i);
    await waitFor(() => expect(input).toHaveAttribute('aria-invalid', 'true'));
    expect(api.claimDomain).not.toHaveBeenCalled();
  }, 30_000);

  it('states plainly that an org with no domains cannot be signed into', async () => {
    // NOT a neutral empty state. This one means nobody can get in.
    api.domains.mockResolvedValue({ items: [] });
    await openDetails();
    expect(await screen.findByText(/nobody can sign in/i)).toBeInTheDocument();
  }, 30_000);
});
