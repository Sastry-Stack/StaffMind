/**
 * The ONE rule every attach-proof surface must keep: the upload is OPTIONAL.
 *
 * Six dialogs now embed SupportingDocuments (promote, close won/lost, log
 * activity, disqualify, revert-win / re-open, draft proposal, approve/reject).
 * Each has its own primary action, and none of them may become un-submittable
 * because a user has no file to hand. This guards the shared component's half
 * of that contract — it never renders a required control, never blocks, and
 * never fetches until asked.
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
import { PromptDialog } from '@/components/ui/PromptDialog';
import { Documents } from '@/lib/api/endpoints';

const api = Documents as unknown as Record<string, ReturnType<typeof vi.fn>>;

beforeEach(() => {
  role = 'sales_manager';
  Object.values(api).forEach((f) => f.mockReset());
  api.list.mockResolvedValue([]);
});

describe('SupportingDocuments is always optional', () => {
  it('marks itself optional and renders no required field', () => {
    const { container } = render(
      <SupportingDocuments entityType="lead" entityId="l1" label="Attach win proof" />,
    );
    expect(screen.getByText('optional')).toBeInTheDocument();
    expect(container.querySelector('[required]')).toBeNull();
    expect(container.querySelector('[aria-required="true"]')).toBeNull();
  });

  it('costs nothing until opened — no fetch, no upload control mounted', () => {
    render(<SupportingDocuments entityType="opportunity" entityId="o1" />);
    expect(api.list).not.toHaveBeenCalled();
    expect(screen.queryByTestId('attachment-panel')).toBeNull();
  });

  it('a governed correction still confirms with no file attached', async () => {
    // PromptDialog hosts revert-win / re-open / stage-back. Embedding the
    // section must not add a second gate on top of the required rationale.
    const onConfirm = vi.fn();
    render(
      <PromptDialog
        open title="Revert win" label="Why?" required confirmLabel="Revert win"
        onConfirm={onConfirm} onClose={() => {}}
        extra={<SupportingDocuments entityType="opportunity" entityId="o1" />}
      />,
    );
    expect(screen.getByText('Supporting documents')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox'), {
      target: { value: 'Booked against the wrong deal.' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Revert win' }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith('Booked against the wrong deal.'));
    expect(api.initiate).not.toHaveBeenCalled();
  });

  it('PromptDialog without the slot is unchanged (no stray section)', () => {
    render(
      <PromptDialog
        open title="Re-open deal" label="Why?" required
        onConfirm={() => {}} onClose={() => {}}
      />,
    );
    expect(screen.queryByText('Supporting documents')).toBeNull();
    expect(screen.queryByText('optional')).toBeNull();
  });
});
