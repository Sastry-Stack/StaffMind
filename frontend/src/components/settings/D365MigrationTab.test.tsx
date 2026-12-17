import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

const status = vi.fn();
const recordCounts = vi.fn();
const regionsList = vi.fn();

vi.mock('@/lib/api/endpoints', () => ({
  MigrationApi: {
    status: () => status(),
    recordCounts: () => recordCounts(),
    pullAccounts: vi.fn(), pullContacts: vi.fn(),
    pullLeads: vi.fn(), pullOpportunities: vi.fn(),
    csvAccounts: vi.fn(), csvContacts: vi.fn(),
    csvLeads: vi.fn(), csvOpportunities: vi.fn(),
  },
  Regions: { list: () => regionsList() },
}));

import { D365MigrationTab } from './D365MigrationTab';

const REGIONS = [
  { id: 'r-us', code: 'US', name: 'United States', default_currency: 'USD', is_active: true },
  { id: 'r-au', code: 'AU', name: 'Australia', default_currency: 'AUD', is_active: true },
];

beforeEach(() => {
  vi.clearAllMocks();
  regionsList.mockResolvedValue(REGIONS);
  recordCounts.mockResolvedValue({ counts: {} });
});

describe('D365MigrationTab', () => {
  it('says WHY a pull is blocked, in visible text, when the connector is unconfigured', async () => {
    status.mockResolvedValue({ configured: false, mock: true, base_url: null, runs: [] });
    render(<D365MigrationTab />);

    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeDisabled());
    expect(screen.getByText(/Live pull unavailable/i)).toBeInTheDocument();
    expect(screen.getByText(/Picking a region does not unblock it/i)).toBeInTheDocument();
    expect(screen.getByText(/No Azure access\?/i)).toBeInTheDocument();
    expect(screen.getAllByText('Connector not configured').length).toBeGreaterThan(0);
  });

  it('enables the pull once the connector is configured and a region is chosen', async () => {
    status.mockResolvedValue({
      configured: true, mock: false, base_url: 'https://x.crm.dynamics.com', runs: [],
    });
    render(<D365MigrationTab />);

    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeDisabled());
    expect(screen.getByText(/pick one to enable the pulls/i)).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('migration-region-select'), { target: { value: 'r-us' } });

    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeEnabled());
    expect(screen.getByTestId('pull-contacts')).toBeEnabled();
  });

  it('still offers the pull after a completed run — it is repeatable now', async () => {
    status.mockResolvedValue({
      configured: true, mock: false, base_url: 'https://x.crm.dynamics.com',
      repeatable: true,
      runs: [{
        entity: 'accounts', completed_at: '2026-08-04T11:30:00Z',
        rows_total: 807, rows_created: 790, rows_skipped: 17, error_count: 0,
        running: false, run_count: 2,
      }],
    });
    render(<D365MigrationTab />);

    await waitFor(() => expect(screen.getByText(/790 created/)).toBeInTheDocument());
    expect(screen.queryByText('Slot used')).toBeNull();
    const btn = screen.getByTestId('pull-accounts');
    expect(btn).toHaveTextContent(/Pull again/i);
    expect(btn).toBeDisabled();
    fireEvent.change(screen.getByTestId('migration-region-select'), {
      target: { value: 'r-us' },
    });
    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeEnabled());
    expect(screen.getByText(/2 runs/)).toBeInTheDocument();
    expect(screen.getByTestId('pull-contacts')).toBeInTheDocument();
  });

  it('hides the pull only while one is IN FLIGHT, because that would 409', async () => {
    status.mockResolvedValue({
      configured: true, mock: false, base_url: 'https://x.crm.dynamics.com',
      repeatable: true,
      runs: [{
        entity: 'accounts', completed_at: null,
        rows_total: 0, rows_created: 0, rows_skipped: 0, error_count: 0,
        running: true, run_count: 1,
      }],
    });
    render(<D365MigrationTab />);

    await waitFor(() =>
      expect(screen.getByText(/Pull in progress/i)).toBeInTheDocument());
    expect(screen.queryByTestId('pull-accounts')).not.toBeInTheDocument();
    expect(screen.getByTestId('pull-contacts')).toBeEnabled();
  });

  it('warns that mock mode would import fixture rows, not the tenant', async () => {
    status.mockResolvedValue({
      configured: true, mock: true, base_url: 'https://x.crm.dynamics.com', runs: [],
    });
    render(<D365MigrationTab />);
    await waitFor(() =>
      expect(screen.getByText(/Mock mode is on/i)).toBeInTheDocument());
  });

  it('offers the browser-session extract when there are no credentials, prefilled from the known org URL', async () => {
    status.mockResolvedValue({
      configured: false, mock: true,
      base_url: 'https://pinaccaprod.crm.dynamics.com', runs: [],
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    render(<D365MigrationTab />);

    const input = await waitFor(() =>
      screen.getByTestId('extract-url-input') as HTMLInputElement);
    await waitFor(() => expect(input.value).toBe('https://pinaccaprod.crm.dynamics.com'));

    fireEvent.click(screen.getByTestId('copy-extract-script'));

    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    const script = writeText.mock.calls[0][0] as string;
    expect(script).toContain('pinaccaprod.crm.dynamics.com');
    expect(script).toContain('$filter=statecode eq 0');
    expect(script).toContain('d365-opportunities.csv');
  });

  it('keeps CSV import available with no credentials at all', async () => {
    status.mockResolvedValue({ configured: false, mock: true, base_url: null, runs: [] });
    render(<D365MigrationTab />);

    await waitFor(() => expect(screen.getByTestId('csv-entity-select')).toBeInTheDocument());
    expect(screen.getByTestId('csv-file-input')).toBeInTheDocument();
    fireEvent.change(screen.getByTestId('csv-entity-select'), { target: { value: 'opportunities' } });
    expect(screen.getByText(/name, account \(required\)/i)).toBeInTheDocument();
  });
});
