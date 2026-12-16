/**
 * Deleting a proposal drafted by mistake.
 *
 * Reported 2026-07-28: a rep who created a proposal in error had no way to
 * remove it — the card offered View / Edit / Send and nothing else, so a wrong
 * draft sat on the deal permanently.
 *
 * The rule mirrored here is the SERVER's (QuoteService.discard_draft): only a
 * DRAFT may go, because the quote version chain IS the negotiation history
 * (RD §D) and a sent proposal is what the customer was actually told. These
 * tests pin that the affordance appears on a draft and NEVER on a sent,
 * accepted or declined row — a UI that offered it would produce a confusing
 * server rejection instead of an honest absence.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/components/pickers', () => ({ ContactPicker: () => null }));
vi.mock('@/components/shared/ContactQuickCreateModal', () => ({
  ContactQuickCreateModal: () => null,
}));
vi.mock('@/components/shared/SupportingDocuments', () => ({
  SupportingDocuments: () => null,
}));
vi.mock('@/lib/api/endpoints', () => ({
  Quotes: {
    listForOpportunity: vi.fn(),
    remove: vi.fn(),
    draftNarrative: vi.fn(),
    draft: vi.fn(),
    update: vi.fn(),
    send: vi.fn(),
    reply: vi.fn(),
    accept: vi.fn(),
    decline: vi.fn(),
  },
}));

import { DealProposalsCard } from './DealProposalsCard';
import { Quotes } from '@/lib/api/endpoints';

const api = Quotes as unknown as Record<string, ReturnType<typeof vi.fn>>;

const quote = (over: Partial<Record<string, unknown>> = {}) => ({
  id: 'q-1', version: 2, status: 'draft', currency: 'USD', amount: '980000.00',
  narrative: 'Proposal body.', validity_until: null, sent_at: null,
  accepted_at: null, ...over,
});

const renderCard = () =>
  render(
    <DealProposalsCard
      opportunityId="opp-1"
      accountId="acc-1"
      defaultAmount={980000}
      defaultCurrency="USD"
      isOpenDeal
    />,
  );

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.remove.mockResolvedValue(undefined);
});

describe('DealProposalsCard — deleting a mistaken draft', () => {
  it('offers Delete on a DRAFT', async () => {
    api.listForOpportunity.mockResolvedValue({ items: [quote()] });
    renderCard();
    expect(await screen.findByRole('button', { name: /delete/i })).toBeInTheDocument();
  });

  it('does NOT offer Delete on a SENT proposal — that is negotiation history', async () => {
    api.listForOpportunity.mockResolvedValue({
      items: [quote({ status: 'sent', sent_at: '2026-07-01T10:00:00Z' })],
    });
    renderCard();
    await screen.findByText(/v2/);
    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  });

  it.each(['accepted', 'declined'])('does NOT offer Delete on a %s proposal', async (status) => {
    api.listForOpportunity.mockResolvedValue({ items: [quote({ status })] });
    renderCard();
    await screen.findByText(/v2/);
    expect(screen.queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
  });

  it('confirms first, then calls the API with that quote id', async () => {
    api.listForOpportunity.mockResolvedValue({ items: [quote()] });
    renderCard();

    fireEvent.click(await screen.findByRole('button', { name: /delete/i }));

    // A destructive verb never fires straight off the row click.
    const dialog = await screen.findByRole('dialog');
    expect(api.remove).not.toHaveBeenCalled();
    // The reassurance a reviewer needs before a red button.
    expect(dialog).toHaveTextContent(/never been sent/i);
    expect(dialog).toHaveTextContent(/recoverable/i);

    fireEvent.click(within(dialog).getByRole('button', { name: /delete draft/i }));
    await waitFor(() => expect(api.remove).toHaveBeenCalledWith('q-1'));
  });

  it('refetches the chain after a successful delete', async () => {
    api.listForOpportunity.mockResolvedValue({ items: [quote()] });
    renderCard();
    await screen.findByRole('button', { name: /delete/i });
    const callsBefore = api.listForOpportunity.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: /delete/i }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: /delete draft/i }));

    await waitFor(() =>
      expect(api.listForOpportunity.mock.calls.length).toBeGreaterThan(callsBefore),
    );
  });
});
