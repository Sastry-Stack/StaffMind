/**
 * D365MigrationTab — the Settings surface for the Dynamics first sync.
 *
 * These tests hold the contract that made the panel worth building: a
 * disabled action must SAY WHY, on screen, where the user is clicking.
 *
 *   • connector not configured ⇒ every Run pull is disabled AND the reason is
 *     visible text (not a title tooltip), including the "picking a region
 *     does not unblock it" sentence a real user needed on 2026-08-05;
 *   • configured + a landing region ⇒ the pull is actually enabled (the gate
 *     is the connector and the region, nothing else);
 *   • a COMPLETED run renders as history AND keeps its button — pulls are
 *     repeatable since 2026-08-20, so hiding it is the bug now;
 *   • an IN-FLIGHT run is the one state that hides it, because a concurrent
 *     pull of the same entity is refused at the database;
 *   • CSV import stays available with no credentials — it is the path for
 *     anyone without Azure access.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

const status = vi.fn();
// Renamed from `reconciliation`: this endpoint is an org-wide HEADCOUNT,
// not a reconciliation. The real report lives at `reconciliation(source)`.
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
    // The reason is rendered, not hidden in a tooltip.
    expect(screen.getByText(/Live pull unavailable/i)).toBeInTheDocument();
    expect(screen.getByText(/Picking a region does not unblock it/i)).toBeInTheDocument();
    // And it points at the path that DOES work without credentials.
    expect(screen.getByText(/No Azure access\?/i)).toBeInTheDocument();
    // Per-row reason sits next to the button the user is clicking.
    expect(screen.getAllByText('Connector not configured').length).toBeGreaterThan(0);
  });

  it('enables the pull once the connector is configured and a region is chosen', async () => {
    status.mockResolvedValue({
      configured: true, mock: false, base_url: 'https://x.crm.dynamics.com', runs: [],
    });
    render(<D365MigrationTab />);

    // Region is the only remaining gate — and it says so.
    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeDisabled());
    expect(screen.getByText(/pick one to enable the pulls/i)).toBeInTheDocument();

    fireEvent.change(screen.getByTestId('migration-region-select'), { target: { value: 'r-us' } });

    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeEnabled());
    // Contacts needs no region (it resolves accounts by name) — also enabled.
    expect(screen.getByTestId('pull-contacts')).toBeEnabled();
  });

  it('still offers the pull after a completed run — it is repeatable now', async () => {
    // AMENDED 2026-08-20. This test asserted the opposite: a completed pull
    // rendered a "Slot used" chip and the button was GONE, which was honest
    // while the server refused a second pull. The org asked for repeatable
    // pulls ("whenever they want they can pull using Run pull"), so hiding the
    // button is now the bug. History is still shown — the counts are useful —
    // but it is history beside a live button, not a closed door.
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
    // Offered, and labelled so the user knows it is not the first time.
    const btn = screen.getByTestId('pull-accounts');
    expect(btn).toHaveTextContent(/Pull again/i);
    // The region gate is INDEPENDENT of the repeat rule and still applies —
    // the two compose rather than one overriding the other.
    expect(btn).toBeDisabled();
    fireEvent.change(screen.getByTestId('migration-region-select'), {
      target: { value: 'r-us' },
    });
    await waitFor(() => expect(screen.getByTestId('pull-accounts')).toBeEnabled());
    expect(screen.getByText(/2 runs/)).toBeInTheDocument();
    expect(screen.getByTestId('pull-contacts')).toBeInTheDocument();
  });

  it('hides the pull only while one is IN FLIGHT, because that would 409', async () => {
    // The single case the server still refuses: a concurrent pull of the same
    // entity. An unfinished run (`completed_at: null`) is exactly that state.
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
    // Other entities are unaffected — the fence is per entity.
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

    // The org URL the server already knows is prefilled — no retyping.
    const input = await waitFor(() =>
      screen.getByTestId('extract-url-input') as HTMLInputElement);
    await waitFor(() => expect(input.value).toBe('https://pinaccaprod.crm.dynamics.com'));

    fireEvent.click(screen.getByTestId('copy-extract-script'));

    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    const script = writeText.mock.calls[0][0] as string;
    // What lands on the clipboard is the real extractor for THIS org.
    expect(script).toContain('pinaccaprod.crm.dynamics.com');
    expect(script).toContain('$filter=statecode eq 0');
    expect(script).toContain('d365-opportunities.csv');
  });

  it('keeps CSV import available with no credentials at all', async () => {
    status.mockResolvedValue({ configured: false, mock: true, base_url: null, runs: [] });
    render(<D365MigrationTab />);

    await waitFor(() => expect(screen.getByTestId('csv-entity-select')).toBeInTheDocument());
    expect(screen.getByTestId('csv-file-input')).toBeInTheDocument();
    // Column hints follow the chosen entity so the file shape is never a guess.
    fireEvent.change(screen.getByTestId('csv-entity-select'), { target: { value: 'opportunities' } });
    expect(screen.getByText(/name, account \(required\)/i)).toBeInTheDocument();
  });
});
