/**
 * ImportDataModal — the mapping step, for an entity that is NOT leads.
 *
 * Two things here are worth a test rather than a read-through:
 *
 *  1. Nothing on this screen is hardcoded to leads any more. The copy used to
 *     say "Only Subject is required", which told someone importing accounts to
 *     map a field accounts do not have. Required fields, the field list and the
 *     suggestions all come from the server's catalogue.
 *  2. How each mapping was reached is stated per column, and stated honestly.
 *     The org asked for a confidence indicator; the matcher is a name table
 *     plus string similarity, so a recognised name and a similar-looking guess
 *     must not be presented as the same thing — and neither may be labelled AI
 *     or carry a percentage (CLAUDE.md rule 3, F-15 / H-3).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('@/lib/api/endpoints', () => ({
  BulkImport: { analyze: vi.fn(), upload: vi.fn(), commit: vi.fn(), rows: vi.fn() },
  LeadSources: { list: vi.fn().mockResolvedValue([]) },
}));

import { ImportDataModal } from './ImportDataModal';
import { BulkImport as BulkImportApi } from '@/lib/api/endpoints';

const api = BulkImportApi as unknown as Record<string, ReturnType<typeof vi.fn>>;

/** An account analysis: one exact match, one alias, one guess, one unknown. */
const ACCOUNT_ANALYSIS = {
  entity_type: 'account',
  file_name: 'companies.xlsx',
  total_rows: 42,
  importable_rows: 42,
  row_issues: [],
  row_errors: [],
  row_errors_truncated: false,
  duplicate_rows: [],
  account_plan: { matched: [], will_create: [], unmatched_effect: 'refused' as const },
  headers: ['Country', 'Company Name', 'Sctor', 'Internal Ref'],
  suggestions: [
    { header: 'Country', field: 'country', score: 1, basis: 'exact', confident: true },
    { header: 'Company Name', field: 'name', score: 1, basis: 'alias', confident: true },
    { header: 'Sctor', field: 'industry', score: 0.87, basis: 'fuzzy', confident: false },
    { header: 'Internal Ref', field: null, score: 0, basis: 'none', confident: false },
  ],
  missing_required: [],
  unmapped_headers: ['Internal Ref'],
  sample: [{ Country: 'US', 'Company Name': 'Ridgeline', Sctor: 'Manufacturing', 'Internal Ref': 'X-1' }],
  fields: [
    { field: 'name', label: 'Account name', kind: 'text', required: true, hint: 'The company. Required.' },
    { field: 'country', label: 'Country', kind: 'text', required: false, hint: '' },
    { field: 'industry', label: 'Industry', kind: 'text', required: false, hint: '' },
  ],
};

const openModal = (entityType: 'account' | 'lead' = 'account') =>
  render(
    <ImportDataModal
      open
      onClose={() => {}}
      entityType={entityType}
      entityLabel={entityType === 'account' ? 'accounts' : 'leads'}
    />,
  );

/** Walk the file step: choose a file, which triggers `analyze`. */
const chooseFile = async () => {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  const file = new File(['name\nRidgeline\n'], 'companies.xlsx', {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() => expect(api.analyze).toHaveBeenCalled());
};

beforeEach(() => {
  api.analyze.mockReset().mockResolvedValue(ACCOUNT_ANALYSIS);
  api.upload.mockReset();
  api.commit.mockReset();
});

describe('ImportDataModal — mapping step, non-lead entity', () => {
  it('names the required fields from the SERVER catalogue, not a lead literal', async () => {
    openModal();
    await chooseFile();

    await waitFor(() => expect(screen.getByText(/Required:/)).toBeInTheDocument());
    expect(screen.getByText('Account name')).toBeInTheDocument();
    // The old hardcoded copy. An account file has no Subject.
    expect(screen.queryByText(/Only .*Subject.* is required/)).toBeNull();
  });

  it('says HOW each column was matched, distinguishing a guess from a known name', async () => {
    openModal();
    await chooseFile();

    await waitFor(() => expect(screen.getByText('Exact')).toBeInTheDocument());
    expect(screen.getByText('Known name')).toBeInTheDocument();
    // "Sctor" is a typo the matcher only found by similarity — it must read as
    // a guess, because a wrong mapping files data in the wrong field silently.
    expect(screen.getByText('Best guess')).toBeInTheDocument();
    expect(screen.getByText('Unmatched')).toBeInTheDocument();
  });

  it('never labels the match as AI and never shows a confidence number', async () => {
    const { container } = openModal();
    await chooseFile();
    await waitFor(() => expect(screen.getByText('Exact')).toBeInTheDocument());

    // The matcher is a name table plus string similarity. Calling it AI would
    // be a fake-AI label (rule 3); printing 0.87 would present an uncalibrated
    // score as a measurement (F-15 / H-3).
    const html = container.innerHTML;
    expect(html).not.toMatch(/\bAI\b/);
    expect(html).not.toMatch(/confidence/i);
    expect(html).not.toContain('0.87');
    expect(html).not.toContain('87%');
  });

  it('counts what needs attention separately from what matched', async () => {
    openModal();
    await chooseFile();

    await waitFor(() => expect(screen.getByText(/matched\s+automatically/)).toBeInTheDocument());
    // 2 confident, 1 fuzzy to check, 1 unmatched — three different actions, so
    // three different numbers rather than one "4 mapped".
    expect(screen.getByText(/1 to check/)).toBeInTheDocument();
    expect(screen.getByText(/1 unmatched/)).toBeInTheDocument();
  });

  it('does not ask a non-lead import for a Source', async () => {
    openModal('account');
    await chooseFile();

    await waitFor(() => expect(screen.getByText('Exact')).toBeInTheDocument());
    // `source_channel` is a LEAD column. Demanding one for accounts would be a
    // required field with nowhere to land.
    expect(screen.queryByText(/Select a source/)).toBeNull();
  });

  it('refuses to offer an import when nothing in the file is new', async () => {
    // Reported 2026-08-21: a re-uploaded 1,000-account file previewed as
    // "1019 of 1019 ready to import" and warned about nothing. With the
    // duplicates now predicted, the count is 0 — and a live "Import 0
    // accounts" button invites a click that creates nothing and says nothing.
    api.analyze.mockResolvedValue({
      ...ACCOUNT_ANALYSIS,
      importable_rows: 0,
      duplicate_rows: [
        { row: 1, value: 'AtOS', reason: 'An account with this name already exists.' },
      ],
      duplicate_note: 'Accounts are ALSO matched on similar names when you import.',
    });
    openModal();
    await chooseFile();
    await waitFor(() => expect(screen.getByText('Exact')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /Preview/ }));

    const importBtn = await screen.findByRole('button', { name: /Nothing new to import/ });
    expect(importBtn).toBeDisabled();
    // The reason, not just the refusal — named on the row it belongs to.
    expect(screen.getAllByText(/already exists/).length).toBeGreaterThan(0);
    expect(screen.getByText(/1 of 42 row\(s\) won/)).toBeInTheDocument();
  });

  it('states what the duplicate check could NOT promise', async () => {
    // Accounts also match on SIMILAR names, decided at upload. The server
    // supplies that sentence so the modal stays entity-generic.
    api.analyze.mockResolvedValue({
      ...ACCOUNT_ANALYSIS,
      duplicate_note: 'Accounts are ALSO matched on similar names when you import.',
    });
    openModal();
    await chooseFile();
    await waitFor(() => expect(screen.getByText('Exact')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /Preview/ }));

    expect(
      await screen.findByText(/ALSO matched on similar names/),
    ).toBeInTheDocument();
  });

  it('marks a column the user re-mapped as their decision, not a guess', async () => {
    openModal();
    await chooseFile();
    await waitFor(() => expect(screen.getByText('Best guess')).toBeInTheDocument());

    // The user resolves the "Sctor" guess by picking Industry themselves.
    const selects = screen.getAllByRole('combobox');
    const sctorSelect = selects.find(
      (s) => (s as HTMLSelectElement).value === '',
    ) as HTMLSelectElement;
    fireEvent.change(sctorSelect, { target: { value: 'industry' } });

    await waitFor(() => expect(screen.getByText('You chose')).toBeInTheDocument());
  });
});


/**
 * The Source picker changes JOB depending on the file (org decision
 * 2026-09-08). This is the half I got wrong: the service was taught that a
 * row's own Lead Source wins and the picker fills the blanks, and this screen
 * went on saying "Applied to every row in this file" and demanding a value.
 *
 * Copy that states the opposite of what the server does is worse than no copy
 * — the user makes a decision on it. So both readings are pinned here.
 */
const LEAD_ANALYSIS = (opts: { withSourceColumn: boolean }) => ({
  entity_type: 'lead',
  file_name: 'leads.xlsx',
  total_rows: 140,
  importable_rows: 140,
  row_issues: [],
  row_errors: [],
  row_errors_truncated: false,
  duplicate_rows: [],
  account_plan: { matched: [], will_create: [], unmatched_effect: 'created' as const },
  headers: opts.withSourceColumn ? ['Topic', 'Lead Source'] : ['Topic'],
  suggestions: [
    { header: 'Topic', field: 'subject', score: 1, basis: 'alias', confident: true },
    ...(opts.withSourceColumn
      ? [{
          header: 'Lead Source', field: 'source_channel', score: 1,
          basis: 'alias', confident: true,
        }]
      : []),
  ],
  missing_required: [],
  unmapped_headers: [],
  sample: [{ Topic: 'Plant retrofit', 'Lead Source': 'Trade Show' }],
  fields: [
    { field: 'subject', label: 'Subject', kind: 'text', required: true, hint: '' },
    {
      field: 'source_channel', label: 'Source', kind: 'text', required: false,
      hint: 'Blank rows fall back to the Source you pick for the whole file.',
    },
  ],
});

describe('ImportDataModal — the Source picker', () => {
  it('never blocks the import, even with no column and no pick', async () => {
    api.analyze.mockResolvedValue(LEAD_ANALYSIS({ withSourceColumn: false }));
    openModal('lead');
    await chooseFile();

    await waitFor(() =>
      expect(screen.getByText(/Applied to every row in this file/)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /Preview/ }));

    // Reached the preview. `leads.source_channel` is nullable (0073), so
    // blocking here would refuse a file the database would happily accept.
    await waitFor(() => expect(api.analyze).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Pick a source/)).toBeNull();
  });

  it('says it applies to every row, and that it is optional', async () => {
    api.analyze.mockResolvedValue(LEAD_ANALYSIS({ withSourceColumn: false }));
    openModal('lead');
    await chooseFile();

    await waitFor(() =>
      expect(screen.getByText(/Applied to every row in this file/)).toBeInTheDocument());
    // The consequence of leaving it, stated where the decision is made.
    expect(
      screen.getByText(/these leads import with no source/),
    ).toBeInTheDocument();
  });

  it('becomes a FALLBACK once a source column is mapped', async () => {
    api.analyze.mockResolvedValue(LEAD_ANALYSIS({ withSourceColumn: true }));
    openModal('lead');
    await chooseFile();

    await waitFor(() =>
      expect(screen.getByText(/fallback for blank rows/i)).toBeInTheDocument());
    // ...and it names the COLUMN that wins, so the precedence is legible
    // rather than something to be inferred from the result. Queried via the
    // sentence, because "Lead Source" also appears in the mapping table.
    expect(screen.getByText(/that wins wherever a row fills it in/)).toBeInTheDocument();
    expect(screen.getAllByText('Lead Source').length).toBeGreaterThan(1);
    // The other sentence must be gone: with a column mapped it is false.
    expect(screen.queryByText(/Applied to every row in this file/)).toBeNull();
  });

  it('lets the import proceed with no picker value when the file has a column', async () => {
    api.analyze.mockResolvedValue(LEAD_ANALYSIS({ withSourceColumn: true }));
    openModal('lead');
    await chooseFile();

    await waitFor(() =>
      expect(screen.getByText(/fallback for blank rows/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /Preview/ }));

    // Reached the preview instead of being blocked — demanding a fallback
    // would force every import to name a channel it may not need.
    await waitFor(() => expect(api.analyze).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Pick a source/)).toBeNull();
  });

  it('says what a blank row gets, and what it costs', async () => {
    api.analyze.mockResolvedValue(LEAD_ANALYSIS({ withSourceColumn: true }));
    openModal('lead');
    await chooseFile();

    // Those leads IMPORT — nothing is refused over a missing source. What is
    // worth stating is the consequence nobody would guess: a source-less lead
    // is absent from every source-based filter and count, because NULL equals
    // nothing in SQL.
    await waitFor(() =>
      expect(
        screen.getByText(/those leads import with no source, which you can set later/),
      ).toBeInTheDocument());
    expect(
      screen.getByText(/does not appear in the source filter/),
    ).toBeInTheDocument();
  });
});
