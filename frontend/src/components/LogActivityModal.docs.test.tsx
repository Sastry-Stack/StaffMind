/**
 * Log Activity — optional document proof.
 *
 * An Activity is not a document parent (documents hang off StaffMind records), so
 * proof must attach to the most specific RECORD the activity is anchored to —
 * which is also the record whose Documents tab the user is looking at. These
 * tests pin that anchor precedence and that logging never depends on a file.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

let role = 'sales_manager';
vi.mock('@/contexts/AuthContext', () => ({ useAuth: () => ({ user: { role } }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/endpoints', () => ({
  Activities: { create: vi.fn() },
  Documents: {
    list: vi.fn(), initiate: vi.fn(), complete: vi.fn(), update: vi.fn(),
    archive: vi.fn(), restore: vi.fn(), remove: vi.fn(), download: vi.fn(),
  },
}));

import { LogActivityModal } from './LogActivityModal';
import { Activities, Documents } from '@/lib/api/endpoints';

const acts = Activities as unknown as Record<string, ReturnType<typeof vi.fn>>;
const docs = Documents as unknown as Record<string, ReturnType<typeof vi.fn>>;

beforeEach(() => {
  role = 'sales_manager';
  [...Object.values(acts), ...Object.values(docs)].forEach((f) => f.mockReset());
  docs.list.mockResolvedValue([]);
  acts.create.mockResolvedValue({});
});

const open = (props: Record<string, unknown>) =>
  render(<LogActivityModal open onClose={() => {}} {...props} />);

describe('LogActivityModal — supporting documents', () => {
  it('attaches proof to the LEAD when logging against a lead', async () => {
    open({ leadId: 'lead-1' });
    fireEvent.click(screen.getByRole('button', { name: /Supporting documents/ }));
    await waitFor(() => expect(docs.list).toHaveBeenCalledWith('lead', 'lead-1'));
  });

  it('attaches proof to the DEAL when logging against an opportunity', async () => {
    open({ opportunityId: 'opp-1' });
    fireEvent.click(screen.getByRole('button', { name: /Supporting documents/ }));
    await waitFor(() => expect(docs.list).toHaveBeenCalledWith('opportunity', 'opp-1'));
  });

  it('prefers the most specific anchor when several are supplied', async () => {
    // A deal-anchored activity also carries its account; the deal is the
    // record the user is on, so its Documents tab is where proof belongs.
    open({ opportunityId: 'opp-1', accountId: 'acc-1', leadId: 'lead-1' });
    fireEvent.click(screen.getByRole('button', { name: /Supporting documents/ }));
    await waitFor(() => expect(docs.list).toHaveBeenCalledWith('opportunity', 'opp-1'));
    expect(docs.list).not.toHaveBeenCalledWith('account', 'acc-1');
  });

  it('logs the activity with no attachment — proof is never required', async () => {
    open({ leadId: 'lead-1' });
    fireEvent.change(screen.getByPlaceholderText(/Quick call|Subject|call with/i), {
      target: { value: 'Discovery call' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Log Activity|Schedule Activity/ }));
    await waitFor(() => expect(acts.create).toHaveBeenCalled());
    expect(docs.initiate).not.toHaveBeenCalled();
  });

  it('stays inside the viewport once documents are attached', () => {
    // The form + an uploaded file is taller than a laptop screen; unscrolled,
    // it spilled off the top and the Log button was unreachable.
    open({ opportunityId: 'opp-1' });
    const cls = screen.getByRole('dialog').className;
    expect(cls).toContain('max-h-[85vh]');
    expect(cls).toContain('overflow-y-auto');
  });
});
