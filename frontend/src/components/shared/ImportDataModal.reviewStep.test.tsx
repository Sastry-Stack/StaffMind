/**
 * ImportDataModal — finishing an import that the server held back.
 *
 * Until 2026-11-17 this modal assumed every upload auto-committed. That was
 * true for the only entity it was open to (leads commit inside the upload via
 * `AUTO_COMMIT_ENTITIES`), and quietly false for the rest: an account upload
 * staged rows, reported "Created 0", and left the user to discover that the
 * only Commit button in the product lived on an entirely different page.
 *
 * Opening import to every role made that the common case rather than the
 * admin's edge case, so the review and commit steps moved into the modal.
 *
 * Three properties are worth pinning, and the third is the one a careless
 * refactor would break:
 *
 *   * a held job reaches a REVIEW step, and commit is refused until something
 *     is actually accepted — a button that creates nothing must not be live;
 *   * committing goes through `commitAll`, the CHUNKED path, not a single
 *     request. One request here times out on a real file while every row
 *     lands, which is the failure mode that makes someone import twice;
 *   * the LEAD path is unchanged. Leads arrive already committed, so they must
 *     still go straight to Done. The step is chosen by what the rows say, not
 *     by an entity name in the component — this is what proves that.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('@/lib/api/endpoints', () => ({
  BulkImport: {
    analyze: vi.fn(), upload: vi.fn(), listRows: vi.fn(), reviewRow: vi.fn(),
    bulkReview: vi.fn(), commitAll: vi.fn(), getJob: vi.fn(), failedRowsCsv: vi.fn(),
  },
  LeadSources: { list: vi.fn().mockResolvedValue([]) },
}));

import { ImportDataModal } from './ImportDataModal';
import { BulkImport as BulkImportApi, type BulkImportRow } from '@/lib/api/endpoints';

const api = BulkImportApi as unknown as Record<string, ReturnType<typeof vi.fn>>;

const ANALYSIS = {
  entity_type: 'account', file_name: 'companies.csv',
  total_rows: 2, importable_rows: 2,
  row_issues: [], row_errors: [], row_errors_truncated: false, duplicate_rows: [],
  account_plan: { matched: [], will_create: [], unmatched_effect: 'refused' as const },
  headers: ['name'],
  suggestions: [{ header: 'name', field: 'name', score: 1, basis: 'exact', confident: true }],
  missing_required: [], unmapped_headers: [],
  sample: [{ name: 'Ridgeline' }],
  fields: [{ field: 'name', label: 'Account name', kind: 'text', required: true, hint: '' }],
};

/** A job the server staged and did NOT commit — the account/contact/opp shape. */
const HELD_JOB = {
  id: 'job-1', total_rows: 2, rows_committed: 0, rows_failed: 0,
  rows_pending_review: 2, rows_rejected: 0,
};

/** Typed against the real wire shape, so a field rename breaks this test
 *  rather than being papered over by an object literal that merely looks
 *  plausible — which is exactly how the first draft of it failed. */
const row = (id: string, status: string): BulkImportRow => ({
  id, row_number: 1, status, raw_data: { name: 'Ridgeline' },
  matched_entity_id: null, dedup_similarity: null,
  validation_error: null, committed_entity_id: null,
});

const open = (entityType: 'account' | 'lead' = 'account') =>
  render(
    <ImportDataModal
      open onClose={() => {}} entityType={entityType}
      entityLabel={entityType === 'account' ? 'accounts' : 'leads'}
    />,
  );

/** file -> mapping -> preview -> upload. Leaves the modal wherever upload sent it. */
const uploadThrough = async () => {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, {
    target: { files: [new File(['name\nRidgeline\n'], 'companies.csv', { type: 'text/csv' })] },
  });
  await waitFor(() => expect(api.analyze).toHaveBeenCalled());
  fireEvent.click(await screen.findByRole('button', { name: /Preview/i }));
  const go = await screen.findByRole('button', { name: /Import 2 account/i });
  fireEvent.click(go);
  await waitFor(() => expect(api.upload).toHaveBeenCalled());
};

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.analyze.mockResolvedValue(ANALYSIS);
  api.upload.mockResolvedValue(HELD_JOB);
  api.listRows.mockResolvedValue([row('r1', 'pending_review'), row('r2', 'pending_review')]);
  api.bulkReview.mockResolvedValue({ accepted: 2 });
  api.commitAll.mockResolvedValue({ committed: 2, failed: 0 });
  api.getJob.mockResolvedValue({ ...HELD_JOB, rows_committed: 2, rows_pending_review: 0 });
});

describe('ImportDataModal — the review step', () => {
  it('lands on Review when the server staged rows instead of committing them', async () => {
    open();
    await uploadThrough();

    expect(await screen.findByTestId('import-review')).toBeInTheDocument();
    // And it has NOT claimed success for rows that do not exist yet.
    expect(screen.queryByTestId('import-created')).not.toBeInTheDocument();
  }, 30_000);

  it('refuses to commit while nothing is accepted', async () => {
    open();
    await uploadThrough();

    const commit = await screen.findByRole('button', { name: /Accept rows to import/i });
    expect(commit).toBeDisabled();
    fireEvent.click(commit);
    expect(api.commitAll).not.toHaveBeenCalled();
  }, 30_000);

  it('accepts, then commits through the CHUNKED path', async () => {
    open();
    await uploadThrough();

    // Accepting flips the rows, which is what makes the commit button live.
    api.listRows.mockResolvedValue([row('r1', 'accepted'), row('r2', 'accepted')]);
    fireEvent.click(await screen.findByRole('button', { name: /Accept all 2 waiting/i }));
    await waitFor(() => expect(api.bulkReview).toHaveBeenCalledWith('job-1', {
      accept_all_pending: true, accept_duplicates: false,
    }));

    fireEvent.click(await screen.findByRole('button', { name: /Import 2 accepted accounts/i }));
    await waitFor(() => expect(api.commitAll).toHaveBeenCalled());
    expect(api.commitAll.mock.calls[0][0]).toBe('job-1');
    // Then, and only then, does it report creation.
    expect(await screen.findByTestId('import-created')).toBeInTheDocument();
  }, 30_000);

  it('asks about duplicates SEPARATELY from untouched rows', async () => {
    // One waiting, one possible duplicate. "Import what nobody looked at" and
    // "import something that matches a record we hold" are two decisions.
    api.listRows.mockResolvedValue([row('r1', 'pending_review'), row('r2', 'duplicate')]);
    open();
    await uploadThrough();

    fireEvent.click(await screen.findByRole('button', { name: /possible duplicate/i }));
    await waitFor(() => expect(api.bulkReview).toHaveBeenCalledWith('job-1', {
      accept_all_pending: true, accept_duplicates: true,
    }));
  }, 30_000);

  it('leaves the LEAD path alone — an auto-committed job goes straight to Done', async () => {
    // Leads commit inside the upload, so the job comes back decided and the
    // only rows left are duplicates, which can never be accepted.
    api.upload.mockResolvedValue({
      id: 'job-2', total_rows: 2, rows_committed: 1, rows_failed: 0,
      rows_pending_review: 1, rows_rejected: 0,
    });
    api.listRows.mockResolvedValue([row('r1', 'duplicate')]);

    open('lead');
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(['subject\nAcme\n'], 'leads.csv', { type: 'text/csv' })] },
    });
    await waitFor(() => expect(api.analyze).toHaveBeenCalled());
    fireEvent.click(await screen.findByRole('button', { name: /Preview/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Import 2 lead/i }));
    await waitFor(() => expect(api.upload).toHaveBeenCalled());

    expect(await screen.findByTestId('import-created')).toBeInTheDocument();
    expect(screen.queryByTestId('import-review')).not.toBeInTheDocument();
    expect(api.commitAll).not.toHaveBeenCalled();
  }, 30_000);
});
