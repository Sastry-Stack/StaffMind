import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

const reconciliation = vi.fn();
const signReconciliation = vi.fn();
const toastError = vi.fn();

vi.mock('@/lib/api/endpoints', () => ({
  MigrationApi: {
    reconciliation: (s: string) => reconciliation(s),
    signReconciliation: (s: string, n: string) => signReconciliation(s, n),
  },
}));
vi.mock('sonner', () => ({
  toast: { error: (m: string) => toastError(m), success: vi.fn() },
}));

import { MigrationReconciliationPanel } from './MigrationReconciliationPanel';

const line = (entity: string, over: Record<string, unknown> = {}) => ({
  entity,
  source_rows: 120,
  imported: 120,
  already_held: 0,
  refused: 0,
  in_flight: 0,
  unknown: 0,
  live_records: 120,
  unaccounted: 0,
  live_gap: 0,
  verdict: 'clean',
  refusals: [],
  refusals_truncated: false,
  ...over,
});

const REPORT = (over: Record<string, unknown> = {}) => ({
  source_system: 'dynamics',
  verdict: 'clean',
  may_sign: true,
  blocked_because: null,
  scope: ['accounts', 'contacts', 'leads', 'opportunities'],
  not_covered: ['activities'],
  entities: [line('account'), line('contact')],
  signed: null,
  ...over,
});

beforeEach(() => {
  vi.clearAllMocks();
  reconciliation.mockResolvedValue(REPORT());
});

describe('MigrationReconciliationPanel', () => {
  it('loads the report on mount, without waiting for a button', async () => {
    render(<MigrationReconciliationPanel />);
    await waitFor(() => expect(reconciliation).toHaveBeenCalledWith('dynamics'));
    expect(await screen.findByText('Clean')).toBeInTheDocument();
  });

  it("renders the SERVER's verdict rather than deriving one from the counts", async () => {
    reconciliation.mockResolvedValue(
      REPORT({ verdict: 'in_progress', may_sign: false, blocked_because: 'Leads have not been imported yet.' }),
    );
    render(<MigrationReconciliationPanel />);

    expect(await screen.findByText('In progress')).toBeInTheDocument();
    expect(screen.queryByText('Clean')).toBeNull();
    expect(screen.queryByTestId('reconciliation-sign')).toBeNull();
  });

  it('names WHY a sign-off is blocked, in the server\'s own words', async () => {
    reconciliation.mockResolvedValue(REPORT({
      verdict: 'discrepancy',
      may_sign: false,
      blocked_because: '3 rows are unaccounted for on contact.',
      entities: [line('contact', { unaccounted: 3, verdict: 'discrepancy' })],
    }));
    render(<MigrationReconciliationPanel />);

    expect(await screen.findByText('3 rows are unaccounted for on contact.')).toBeInTheDocument();
    expect(screen.queryByTestId('reconciliation-sign')).toBeNull();
  });

  it('shows a zero gap as an em-dash and a real gap as a number', async () => {
    reconciliation.mockResolvedValue(REPORT({
      verdict: 'discrepancy',
      may_sign: false,
      blocked_because: 'The live records disagree with the ledger.',
      entities: [line('lead', { live_records: 138, live_gap: 2, verdict: 'discrepancy' })],
    }));
    render(<MigrationReconciliationPanel />);

    await waitFor(() => expect(screen.getByText('2')).toBeInTheDocument());
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
  });

  it('enumerates the refused rows with their reasons, on demand', async () => {
    reconciliation.mockResolvedValue(REPORT({
      verdict: 'reconciled_with_refusals',
      entities: [line('opportunity', {
        source_rows: 180, imported: 176, refused: 4, live_records: 176,
        verdict: 'reconciled_with_refusals',
        refusals: [{
          file_name: 'D365 Opportunities.xlsx',
          row: 45,
          identity: 'Retrofit phase two 45',
          reason: "Account not found: 'Definitely Not Our Customer Ltd'.",
        }],
      })],
    }));
    render(<MigrationReconciliationPanel />);

    const toggle = await screen.findByRole('button', { name: /opportunity/i });
    fireEvent.click(toggle);
    expect(await screen.findByText(/D365 Opportunities.xlsx row 45/)).toBeInTheDocument();
    expect(screen.getByText(/Definitely Not Our Customer Ltd/)).toBeInTheDocument();
  });

  it('reads "reconciled, with refusals" as a PASS, not a warning', async () => {
    reconciliation.mockResolvedValue(REPORT({ verdict: 'reconciled_with_refusals' }));
    render(<MigrationReconciliationPanel />);

    expect(await screen.findByText('Reconciled, with refusals')).toBeInTheDocument();
    expect(screen.getByTestId('reconciliation-sign')).toBeEnabled();
  });

  it('says what the report does NOT cover, so a clean verdict is not overread', async () => {
    render(<MigrationReconciliationPanel />);
    expect(await screen.findByText('activities')).toBeInTheDocument();
    expect(
      screen.getByText(/does not mean the whole migration is complete/),
    ).toBeInTheDocument();
  });

  it('refuses an empty note on the FIELD instead of disabling the button', async () => {
    render(<MigrationReconciliationPanel />);
    const button = await screen.findByTestId('reconciliation-sign');

    expect(button).toBeEnabled();
    fireEvent.click(button);

    await waitFor(() => expect(screen.getByLabelText(/What did you check/i)).toHaveAttribute('aria-invalid', 'true'));
    expect(signReconciliation).not.toHaveBeenCalled();
  });

  it('signs with the note and the source system, then shows the signature', async () => {
    signReconciliation.mockResolvedValue(REPORT({
      signed: {
        signed_at: '2026-09-09T10:00:00Z',
        signed_by: 'org.admin.dev@pinacca.com',
        note: 'Counts match the export.',
        verdict_at_signing: 'clean',
      },
    }));
    render(<MigrationReconciliationPanel />);

    const note = await screen.findByLabelText(/What did you check/i);
    fireEvent.change(note, { target: { value: 'Counts match the export.' } });
    fireEvent.click(screen.getByTestId('reconciliation-sign'));

    await waitFor(() =>
      expect(signReconciliation).toHaveBeenCalledWith('dynamics', 'Counts match the export.'));
    expect(await screen.findByText(/Signed off/)).toBeInTheDocument();
    expect(screen.getByText(/“Counts match the export.”/)).toBeInTheDocument();
    expect(screen.queryByTestId('reconciliation-sign')).toBeNull();
  });

  it('flags DRIFT when the verdict has moved since it was signed', async () => {
    reconciliation.mockResolvedValue(REPORT({
      verdict: 'discrepancy',
      may_sign: false,
      blocked_because: 'The live records disagree with the ledger.',
      entities: [line('account', { live_records: 118, live_gap: 2, verdict: 'discrepancy' })],
      signed: {
        signed_at: '2026-09-09T10:00:00Z',
        signed_by: 'org.admin.dev@pinacca.com',
        note: 'All four files reconciled.',
        verdict_at_signing: 'clean',
      },
    }));
    render(<MigrationReconciliationPanel />);

    expect(await screen.findByText(/Something has changed since it was signed/)).toBeInTheDocument();
    expect(screen.getByText(/Signed as “Clean”/)).toBeInTheDocument();
  });

  it('reconciles a DIFFERENT source system on demand', async () => {
    render(<MigrationReconciliationPanel />);
    await waitFor(() => expect(reconciliation).toHaveBeenCalledWith('dynamics'));

    fireEvent.change(screen.getByLabelText('Source system'), { target: { value: 'salesforce' } });
    fireEvent.click(screen.getByTestId('reconciliation-refresh'));
    await waitFor(() => expect(reconciliation).toHaveBeenCalledWith('salesforce'));
  });

  it('refuses a blank source system on the field, and does not call the API', async () => {
    render(<MigrationReconciliationPanel />);
    await waitFor(() => expect(reconciliation).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText('Source system'), { target: { value: '   ' } });
    fireEvent.click(screen.getByTestId('reconciliation-refresh'));

    await waitFor(() =>
      expect(screen.getByLabelText('Source system')).toHaveAttribute('aria-invalid', 'true'));
    expect(reconciliation).toHaveBeenCalledTimes(1);
  });

  it('shows the load failure instead of an empty panel that looks reconciled', async () => {
    reconciliation.mockRejectedValue(new Error('boom'));
    render(<MigrationReconciliationPanel />);

    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(screen.queryByText('Clean')).toBeNull();
    expect(screen.queryByTestId('reconciliation-sign')).toBeNull();
  });
});
