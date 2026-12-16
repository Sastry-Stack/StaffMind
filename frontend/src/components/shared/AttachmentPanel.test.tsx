/**
 * AttachmentPanel — the ONE reusable Documents surface mounted on Account,
 * Contact, Lead and Opportunity. These tests mock the Documents API + a fake
 * XHR so the component's own orchestration (list/empty/upload→complete,
 * progress, failure, role-gated actions) is exercised without a network.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';

// --- mocks -------------------------------------------------------------------
let role = 'sales_rep';
// The signed-in person's ID matters now: since 2026-12-09 the delete button is
// gated on "did YOU upload this", not on role alone. READY_DOC belongs to 'u1'.
let userId = 'u1';
vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: userId, role } }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

vi.mock('@/lib/api/endpoints', () => ({
  Documents: {
    list: vi.fn(), initiate: vi.fn(), complete: vi.fn(), rename: vi.fn(),
    update: vi.fn(), archive: vi.fn(), restore: vi.fn(), remove: vi.fn(),
    download: vi.fn(),
  },
}));

import { AttachmentPanel, DOCUMENTS_CHANGED_EVENT } from './AttachmentPanel';
import { Documents } from '@/lib/api/endpoints';

const api = Documents as unknown as Record<string, ReturnType<typeof vi.fn>>;

const READY_DOC = {
  id: 'doc-1', entity_type: 'account', entity_id: 'acc-1',
  display_name: 'Proposal.pdf', original_filename: 'Proposal.pdf',
  content_type: 'application/pdf', size_bytes: 2048, status: 'ready',
  category: null as string | null, tags: [] as string[],
  owner_user_id: 'u1', uploaded_by_user_id: 'u1', failure_reason: null,
  created_at: '2026-07-23T00:00:00Z', updated_at: null, archived_at: null,
};

// Fake XHR that reports progress and succeeds.
class FakeXHR {
  upload = { onprogress: null as null | ((e: any) => void) };
  onload: null | (() => void) = null;
  onerror: null | (() => void) = null;
  status = 201;
  open() {}
  setRequestHeader() {}
  send() {
    this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 });
    this.upload.onprogress?.({ lengthComputable: true, loaded: 100, total: 100 });
    this.onload?.();
  }
}

beforeEach(() => {
  role = 'sales_rep';
  userId = 'u1';
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue([]);
  (globalThis as any).XMLHttpRequest = FakeXHR as any;
});
afterEach(() => vi.clearAllMocks());

describe('AttachmentPanel', () => {
  it('shows an empty state when there are no documents', async () => {
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => expect(screen.getByTestId('doc-empty')).toBeInTheDocument());
    expect(api.list).toHaveBeenCalledWith('account', 'acc-1');
  });

  it('lists existing documents', async () => {
    api.list.mockResolvedValue([READY_DOC]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => expect(screen.getByText('Proposal.pdf')).toBeInTheDocument());
  });

  it('asks for type + tags at upload, then initiate → PUT → complete', async () => {
    api.initiate.mockResolvedValue({
      document: { ...READY_DOC, id: 'new-1', status: 'pending_upload' },
      upload: { url: 'https://blob/x', method: 'PUT', headers: {}, expires_in_seconds: 900 },
    });
    api.complete.mockResolvedValue({ ...READY_DOC, id: 'new-1' });
    api.list.mockResolvedValueOnce([]).mockResolvedValue([{ ...READY_DOC, id: 'new-1' }]);

    const { container } = render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => expect(screen.getByTestId('doc-empty')).toBeInTheDocument());

    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File([new Uint8Array(2048)], 'Proposal.pdf', { type: 'application/pdf' });
    fireEvent.change(input, { target: { files: [file] } });

    // Upload dialog opens BEFORE any upload — nothing sent yet.
    const dialog = await screen.findByRole('dialog');
    expect(api.initiate).not.toHaveBeenCalled();
    fireEvent.change(within(dialog).getByLabelText('Document type'), { target: { value: 'contract' } });
    fireEvent.change(within(dialog).getByLabelText('Tags'), { target: { value: 'signed, final' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

    await waitFor(() => expect(api.initiate).toHaveBeenCalledOnce());
    await waitFor(() => expect(api.complete).toHaveBeenCalledWith('new-1'));
    expect(api.initiate.mock.calls[0][0]).toMatchObject({
      entity_type: 'account', entity_id: 'acc-1', filename: 'Proposal.pdf',
      content_type: 'application/pdf', size_bytes: 2048,
      category: 'contract', tags: ['signed', 'final'],
    });
  });

  it('surfaces an upload failure and abandons the stub', async () => {
    api.initiate.mockResolvedValue({
      document: { ...READY_DOC, id: 'x1', status: 'pending_upload' },
      upload: { url: 'https://blob/x', method: 'PUT', headers: {}, expires_in_seconds: 900 },
    });
    api.complete.mockRejectedValue({ message: 'storage down' });
    api.remove.mockResolvedValue(undefined);
    const { container } = render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByTestId('doc-empty'));
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(['x'], 'a.pdf', { type: 'application/pdf' })] },
    });
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));
    await waitFor(() => expect(screen.getByTestId('upload-row')).toHaveTextContent('storage down'));
    // the never-completed stub is abandoned
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith('x1'));
  });

  // Prod report #4 (2026-12-09): a rep could not remove a document they had
  // uploaded themselves. This block used to be a single test asserting the
  // opposite ('hides delete for a rep'). The rule it was really pinning -- you
  // cannot delete someone ELSE's -- is still true and is the second test here.
  it("shows delete on a rep's OWN document", async () => {
    role = 'sales_rep';
    api.list.mockResolvedValue([READY_DOC]); // uploaded_by_user_id: 'u1'
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.getByLabelText('Delete Proposal.pdf')).toBeInTheDocument();
  });

  it("hides delete on someone else's document", async () => {
    role = 'sales_rep';
    userId = 'u2';
    api.list.mockResolvedValue([READY_DOC]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.queryByLabelText('Delete Proposal.pdf')).toBeNull();
  });

  it("hides delete on a rep's own CONTRACT document", async () => {
    // A ready contract document is read elsewhere as evidence the deal is
    // real. Hidden rather than shown-and-403'd, and the server refuses it too
    // with a sentence saying why -- this button is only the first line.
    role = 'sales_rep';
    api.list.mockResolvedValue([{ ...READY_DOC, category: 'contract' }]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.queryByLabelText('Delete Proposal.pdf')).toBeNull();
  });

  it('hides delete from a restricted partner, even on their own upload', async () => {
    // restricted_partner sits inside PIPELINE_WRITE_ROLES, so without the
    // explicit fence it would inherit this right from the role tuple.
    role = 'restricted_partner';
    api.list.mockResolvedValue([READY_DOC]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.queryByLabelText('Delete Proposal.pdf')).toBeNull();
  });

  it("shows delete for a manager, including on a contract and on someone else's", async () => {
    // The manager+ fallback is UNCHANGED: this widened who may delete, it
    // narrowed nothing.
    role = 'sales_manager';
    userId = 'u2';
    api.list.mockResolvedValue([{ ...READY_DOC, category: 'contract' }]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.getByLabelText('Delete Proposal.pdf')).toBeInTheDocument();
  });

  it('renders category badge + tag chips', async () => {
    api.list.mockResolvedValue([
      { ...READY_DOC, category: 'contract', tags: ['signed', 'final'] },
    ]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.getByText('Contract')).toBeInTheDocument();
    expect(screen.getByText('#signed')).toBeInTheDocument();
    expect(screen.getByText('#final')).toBeInTheDocument();
  });

  it('offers no type filter until there are two types to choose between', async () => {
    // One option is not a filter — beside the Upload button it read as "pick
    // the type of the file I'm adding", which is the upload dialog's job.
    api.list.mockResolvedValue([{ ...READY_DOC, category: 'quote' }]);
    render(<AttachmentPanel entityType="opportunity" entityId="opp-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    expect(screen.queryByLabelText('Filter documents by type')).toBeNull();

    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', category: 'quote' },
      { ...READY_DOC, id: 'b', display_name: 'SOW.pdf', category: 'sow' },
    ]);
    await act(async () => { window.dispatchEvent(new CustomEvent(DOCUMENTS_CHANGED_EVENT)); });
    await waitFor(() => expect(screen.getByLabelText('Filter documents by type')).toBeInTheDocument());
  });

  it('drops a filter that no longer matches anything on the record', async () => {
    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', display_name: 'MSA.pdf', category: 'contract' },
      { ...READY_DOC, id: 'b', display_name: 'Deck.pdf', category: 'presentation' },
    ]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('MSA.pdf'));
    fireEvent.change(screen.getByLabelText('Filter documents by type'),
      { target: { value: 'presentation' } });
    expect(screen.queryByText('MSA.pdf')).toBeNull();

    // The presentation is deleted elsewhere: the filter's own control vanishes
    // with it, so a stuck filter would leave an empty list and no way out.
    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', display_name: 'MSA.pdf', category: 'contract' },
    ]);
    await act(async () => { window.dispatchEvent(new CustomEvent(DOCUMENTS_CHANGED_EVENT)); });
    await waitFor(() => expect(screen.getByText('MSA.pdf')).toBeInTheDocument());
    expect(screen.queryByTestId('doc-filtered-empty')).toBeNull();
  });

  it('filters the list by category', async () => {
    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', display_name: 'MSA.pdf', category: 'contract' },
      { ...READY_DOC, id: 'b', display_name: 'Deck.pdf', category: 'presentation' },
    ]);
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('MSA.pdf'));
    fireEvent.change(screen.getByLabelText('Filter documents by type'),
      { target: { value: 'contract' } });
    expect(screen.getByText('MSA.pdf')).toBeInTheDocument();
    expect(screen.queryByText('Deck.pdf')).toBeNull();
  });

  it('clears an active filter after an upload so the new file is visible', async () => {
    // Filtered on Contract, uploading a Quote: the file landed outside the
    // visible list, which reads as a failed upload — then it gets uploaded again.
    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', display_name: 'MSA.pdf', category: 'contract' },
      { ...READY_DOC, id: 'b', display_name: 'Deck.pdf', category: 'presentation' },
    ]);
    api.initiate.mockResolvedValue({
      document: { ...READY_DOC, id: 'new-1', status: 'pending_upload' },
      upload: { url: 'https://blob/x', method: 'PUT', headers: {}, expires_in_seconds: 900 },
    });
    api.complete.mockResolvedValue({ ...READY_DOC, id: 'new-1' });

    const { container } = render(<AttachmentPanel entityType="opportunity" entityId="opp-1" />);
    await waitFor(() => screen.getByText('MSA.pdf'));
    fireEvent.change(screen.getByLabelText('Filter documents by type'),
      { target: { value: 'contract' } });
    expect(screen.queryByText('Deck.pdf')).toBeNull();

    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', display_name: 'MSA.pdf', category: 'contract' },
      { ...READY_DOC, id: 'b', display_name: 'Deck.pdf', category: 'presentation' },
      { ...READY_DOC, id: 'new-1', display_name: 'Q3-quote.pdf', category: 'quote' },
    ]);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, {
      target: { files: [new File(['x'], 'Q3-quote.pdf', { type: 'application/pdf' })] },
    });
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Document type'), { target: { value: 'quote' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Upload' }));

    await waitFor(() => expect(screen.getByText('Q3-quote.pdf')).toBeInTheDocument());
  });

  it('edits name + category + tags via Documents.update', async () => {
    role = 'sales_rep';
    api.list.mockResolvedValue([READY_DOC]);
    api.update.mockResolvedValue({ ...READY_DOC, category: 'contract' });
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));
    fireEvent.click(screen.getByLabelText('Edit Proposal.pdf'));
    // set category + tags in the dialog
    fireEvent.change(screen.getByLabelText('Document type'), { target: { value: 'contract' } });
    const tagInput = screen.getByPlaceholderText('e.g. signed, final, q3');
    fireEvent.change(tagInput, { target: { value: 'signed, , final' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.update).toHaveBeenCalledOnce());
    expect(api.update.mock.calls[0][1]).toMatchObject({
      category: 'contract', tags: ['signed', 'final'],
    });
  });

  it('labels a mirrored document but keeps it actionable (delete included)', async () => {
    // A converted lead showing the deal's file. The badge is provenance, not a
    // permission: the server authorizes writes against the real parent, so
    // forcing the user to navigate to the deal just to delete would be theatre.
    role = 'sales_manager';
    api.list.mockResolvedValue([
      { ...READY_DOC, entity_type: 'opportunity', entity_id: 'opp-9', mirrored: true },
    ]);
    render(<AttachmentPanel entityType="lead" entityId="lead-1" />);
    await waitFor(() => screen.getByText('Proposal.pdf'));

    expect(screen.getByText('on the opportunity')).toBeInTheDocument();
    expect(screen.getByLabelText('Download Proposal.pdf')).toBeInTheDocument();
    expect(screen.getByLabelText('Delete Proposal.pdf')).toBeInTheDocument();
    expect(screen.getByLabelText('Edit Proposal.pdf')).toBeInTheDocument();
  });

  it('reloads when another panel reports a document change', async () => {
    // Two panels show the same documents (the Promote dialog's uploader over
    // the lead's own panel). Without this, an upload in one looked like it had
    // failed in the other until a page refresh — and users re-uploaded.
    api.list.mockResolvedValueOnce([]).mockResolvedValue([READY_DOC]);
    render(<AttachmentPanel entityType="lead" entityId="lead-1" />);
    await waitFor(() => expect(screen.getByTestId('doc-empty')).toBeInTheDocument());

    await act(async () => {
      window.dispatchEvent(new CustomEvent(DOCUMENTS_CHANGED_EVENT));
    });
    await waitFor(() => expect(screen.getByText('Proposal.pdf')).toBeInTheDocument());
  });

  it('offers lead-relevant types and accepts a custom one', async () => {
    render(<AttachmentPanel entityType="lead" entityId="lead-1" />);
    await waitFor(() => screen.getByTestId('doc-empty'));
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['x'], 'rfi.pdf', { type: 'application/pdf' });
    Object.defineProperty(input, 'files', { value: [file] });
    fireEvent.change(input);

    const select = await screen.findByLabelText('Document type');
    // Conversion evidence is offered; deal-only paperwork is not.
    expect(screen.getByRole('option', { name: 'RFP / RFI' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Budget approval' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Invoice' })).toBeNull();

    // A user-defined type is normalized to the key the server will store.
    fireEvent.change(select, { target: { value: '__custom__' } });
    fireEvent.change(screen.getByLabelText('Custom document type'), {
      target: { value: 'Security Questionnaire' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    await waitFor(() => expect(api.initiate).toHaveBeenCalled());
    expect(api.initiate.mock.calls[0][0].category).toBe('security_questionnaire');
  });

  it('filters by the types actually present, including custom ones', async () => {
    api.list.mockResolvedValue([
      { ...READY_DOC, id: 'a', display_name: 'Q.pdf', category: 'security_questionnaire' },
      { ...READY_DOC, id: 'b', display_name: 'R.pdf', category: 'rfp_rfi' },
    ]);
    render(<AttachmentPanel entityType="lead" entityId="lead-1" />);
    await waitFor(() => screen.getByText('Q.pdf'));
    const filter = screen.getByLabelText('Filter documents by type');
    // An org-authored key gets a readable label, and dead options are absent.
    expect(within(filter).getByRole('option', { name: 'Security questionnaire' })).toBeInTheDocument();
    expect(within(filter).queryByRole('option', { name: 'Contract' })).toBeNull();
    fireEvent.change(filter, { target: { value: 'rfp_rfi' } });
    expect(screen.queryByText('Q.pdf')).toBeNull();
    expect(screen.getByText('R.pdf')).toBeInTheDocument();
  });

  it('hides upload affordances for a role without write access (pre_sales on account)', async () => {
    role = 'pre_sales'; // not in PIPELINE_WRITE_ROLES
    render(<AttachmentPanel entityType="account" entityId="acc-1" />);
    await waitFor(() => screen.getByTestId('doc-empty'));
    expect(screen.queryByRole('button', { name: /Upload documents/i })).toBeNull();
  });
});
