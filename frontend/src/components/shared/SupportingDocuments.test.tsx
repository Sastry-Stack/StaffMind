/**
 * SupportingDocuments — the ONE "attach proof" section reused by the Promote,
 * Close-deal and Log-activity dialogs. These tests pin the contract those
 * dialogs depend on: collapsed by default, always optional, and delegating to
 * the shared AttachmentPanel rather than owning a second uploader.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

let role = 'sales_manager';
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role } }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  Documents: {
    list: vi.fn(), initiate: vi.fn(), complete: vi.fn(), update: vi.fn(),
    archive: vi.fn(), restore: vi.fn(), remove: vi.fn(), download: vi.fn(),
  },
}));

import { SupportingDocuments } from './SupportingDocuments';
import { Documents } from '@/lib/api/endpoints';

const api = Documents as unknown as Record<string, ReturnType<typeof vi.fn>>;

beforeEach(() => {
  role = 'sales_manager';
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue([]);
});

describe('SupportingDocuments', () => {
  it('starts collapsed and does not fetch until opened', () => {
    render(<SupportingDocuments entityType="lead" entityId="lead-1" />);
    expect(screen.getByText('Supporting documents')).toBeInTheDocument();
    // Always announced as optional — no dialog gates its action on this.
    expect(screen.getByText('optional')).toBeInTheDocument();
    expect(screen.queryByTestId('attachment-panel')).toBeNull();
    expect(api.list).not.toHaveBeenCalled();
  });

  it('mounts the SHARED AttachmentPanel against the record when expanded', async () => {
    render(<SupportingDocuments entityType="opportunity" entityId="opp-7" />);
    fireEvent.click(screen.getByRole('button', { name: /Supporting documents/ }));
    await waitFor(() => expect(screen.getByTestId('attachment-panel')).toBeInTheDocument());
    // Files attach to the RECORD, so they reach its Documents tab.
    expect(api.list).toHaveBeenCalledWith('opportunity', 'opp-7');
  });

  it('supports a caller-specific label and hint', async () => {
    render(
      <SupportingDocuments
        entityType="opportunity" entityId="opp-7"
        label="Attach win proof" hint="Saved to this deal's Documents."
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /Attach win proof/ }));
    await waitFor(() => screen.getByTestId('attachment-panel'));
    expect(screen.getByText("Saved to this deal's Documents.")).toBeInTheDocument();
  });

  it('can open by default for a dialog that expects evidence', async () => {
    render(<SupportingDocuments entityType="lead" entityId="l1" defaultOpen />);
    await waitFor(() => expect(screen.getByTestId('attachment-panel')).toBeInTheDocument());
  });
});
