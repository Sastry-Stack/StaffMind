/**
 * MigrationReconciliationPanel — the migration's deliverable, and the screen a
 * cutover gets signed on.
 *
 * What these tests hold is the honesty of the report, because every failure
 * mode here is a screen that LOOKS fine:
 *
 *   • the verdict is the SERVER's — rendered, never recomputed from the row
 *     counts. A second opinion on this screen is a second brain (rule 12), and
 *     the two would drift in exactly the situation that matters;
 *   • a blocked sign-off NAMES why, and "discrepancy" and "in progress" must
 *     read differently — they need opposite actions;
 *   • refusals are ENUMERATED, not just counted;
 *   • the two gap columns show a zero as an em-dash and a non-zero loudly;
 *   • drift after signing is surfaced, because the signature describes counts
 *     at a moment;
 *   • the sign-off refuses an empty note through `useFieldGuard`, and the
 *     button does NOT sit there disabled while the note is empty (rule 12
 *     amendment 2026-08-25).
 */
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
    // A report nobody pressed a button for is one fewer chance that somebody
    // signs a cutover having never looked at it.
    await waitFor(() => expect(reconciliation).toHaveBeenCalledWith('dynamics'));
    expect(await screen.findByText('Clean')).toBeInTheDocument();
  });

  it("renders the SERVER's verdict rather than deriving one from the counts", async () => {
    // Every count on this row says "fine". Only the server's verdict says
    // otherwise, and it is the one that must win — the numbers a client can
    // see are not the whole basis for the call (rows awaiting review are
    // counted, an unimported entity is not a row at all).
    reconciliation.mockResolvedValue(
      REPORT({ verdict: 'in_progress', may_sign: false, blocked_because: 'Leads have not been imported yet.' }),
    );
    render(<MigrationReconciliationPanel />);

    expect(await screen.findByText('In progress')).toBeInTheDocument();
    expect(screen.queryByText('Clean')).toBeNull();
    expect(screen.queryByTestId('reconciliation-sign')).toBeNull();
  });

  it('names WHY a sign-off is blocked, in the server\'s own words', async () => {
    // "Not ready" would leave the reader unable to tell whether to chase a
    // discrepancy or finish an import — opposite actions.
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

    // A column of "0"s trains the eye to skip it, and these are the two
    // numbers that must not be skipped.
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

    // "4 refused" is the START of a reconciliation, not one: the org has to
    // see WHICH four before it can decide to fix the sheet or accept the loss.
    const toggle = await screen.findByRole('button', { name: /opportunity/i });
    fireEvent.click(toggle);
    expect(await screen.findByText(/D365 Opportunities.xlsx row 45/)).toBeInTheDocument();
    expect(screen.getByText(/Definitely Not Our Customer Ltd/)).toBeInTheDocument();
  });

  it('reads "reconciled, with refusals" as a PASS, not a warning', async () => {
    reconciliation.mockResolvedValue(REPORT({ verdict: 'reconciled_with_refusals' }));
    render(<MigrationReconciliationPanel />);

    // Refusals that the org has looked at and accepted are a finished
    // migration. Rendering them as a failure state is how a cutover stalls on
    // a verdict that was never blocking.
    expect(await screen.findByText('Reconciled, with refusals')).toBeInTheDocument();
    expect(screen.getByTestId('reconciliation-sign')).toBeEnabled();
  });

  it('says what the report does NOT cover, so a clean verdict is not overread', async () => {
    render(<MigrationReconciliationPanel />);
    // 006 §6 also wants 24 months of activities, which this importer cannot
    // carry. Stated on the screen that gets signed, never inferred.
    expect(await screen.findByText('activities')).toBeInTheDocument();
    expect(
      screen.getByText(/does not mean the whole migration is complete/),
    ).toBeInTheDocument();
  });

  it('refuses an empty note on the FIELD instead of disabling the button', async () => {
    render(<MigrationReconciliationPanel />);
    const button = await screen.findByTestId('reconciliation-sign');

    // A grey button refuses silently. Let the click land and answer it.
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
    // The form is gone: signing is a one-way statement about a moment, not a
    // field to keep editing.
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

    // Keeping the counts AS SIGNED is what makes this visible: two records
    // have been deleted since, so the signature now describes a state that no
    // longer holds — and the screen says so rather than quietly re-reading it.
    expect(await screen.findByText(/Something has changed since it was signed/)).toBeInTheDocument();
    expect(screen.getByText(/Signed as “Clean”/)).toBeInTheDocument();
  });

  it('reconciles a DIFFERENT source system on demand', async () => {
    render(<MigrationReconciliationPanel />);
    await waitFor(() => expect(reconciliation).toHaveBeenCalledWith('dynamics'));

    // An org that also imported a Salesforce list has a second, separate
    // reconciliation — mixing them would make either verdict meaningless.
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
    // No table, no verdict, no sign-off: nothing here may imply a state the
    // server never returned.
    expect(screen.queryByText('Clean')).toBeNull();
    expect(screen.queryByTestId('reconciliation-sign')).toBeNull();
  });
});
