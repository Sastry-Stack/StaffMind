/**
 * ApprovalDecisionDialog — the confirm-and-say-why step in front of every
 * governed decision.
 *
 * These pin the two rules that make an approval queue governance rather than a
 * rubber stamp: nothing decides on a single click, and EVERY decision carries a
 * written basis — approvals as well as rejections. Today used to do neither:
 * its card approved on click and posted the literal string "Declined from
 * Today" as the rationale.
 */
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import { ApprovalDecisionDialog } from './ApprovalDecisionDialog';

beforeAll(() => {
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.setPointerCapture = () => {};
  Element.prototype.releasePointerCapture = () => {};
  Element.prototype.scrollIntoView = () => {};
  if (!('PointerEvent' in window)) {
    (window as unknown as { PointerEvent: unknown }).PointerEvent = MouseEvent;
  }
  if (!('ResizeObserver' in window)) {
    (window as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
});

const setup = (props: Partial<React.ComponentProps<typeof ApprovalDecisionDialog>> = {}) => {
  const onConfirm = vi.fn().mockResolvedValue(undefined);
  const onClose = vi.fn();
  const utils = render(
    <ApprovalDecisionDialog
      open
      kind="reject"
      onClose={onClose}
      onConfirm={onConfirm}
      title="Send proposal awaiting your approval"
      description="Declining stops this."
      confirmLabel="Decline"
      {...props}
    />,
  );
  return { onConfirm, onClose, ...utils };
};

const type = (text: string) =>
  fireEvent.change(screen.getByRole('textbox'), { target: { value: text } });

describe('ApprovalDecisionDialog', () => {
  it('refuses to decline without a reason', async () => {
    const { onConfirm } = setup();

    fireEvent.click(screen.getByRole('button', { name: 'Decline' }));

    await waitFor(() =>
      expect(screen.getByText(/reason is required/i)).toBeInTheDocument());
    // The decision must NOT have gone through.
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('marks the field rather than only toasting, so the user sees WHERE', async () => {
    setup();
    fireEvent.click(screen.getByRole('button', { name: 'Decline' }));
    await waitFor(() =>
      expect(screen.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true'));
  });

  it('leaves the confirm button ENABLED so the refusal can explain itself', () => {
    // A greyed-out button says "no" without saying why. Clicking routes through
    // the guard, which names the missing field and focuses it.
    setup();
    expect(screen.getByRole('button', { name: 'Decline' })).toBeEnabled();
  });

  it('passes the trimmed reason through on decline', async () => {
    const { onConfirm } = setup();
    type('  Pricing is below floor  ');

    fireEvent.click(screen.getByRole('button', { name: 'Decline' }));

    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith('Pricing is below floor'));
  });

  it('refuses to APPROVE without a note either', async () => {
    // Mandatory on both sides (2026-08-12). An approval is the decision that
    // authorised an irreversible act, so the ledger has to say on what basis.
    const { onConfirm } = setup({ kind: 'approve', confirmLabel: 'Approve & execute' });

    fireEvent.click(screen.getByRole('button', { name: 'Approve & execute' }));

    await waitFor(() =>
      expect(screen.getByText(/note is required/i)).toBeInTheDocument());
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('passes the approval note through once given', async () => {
    const { onConfirm } = setup({ kind: 'approve', confirmLabel: 'Approve & execute' });
    type('Pricing signed off in the 30 Jun QBR');

    fireEvent.click(screen.getByRole('button', { name: 'Approve & execute' }));

    await waitFor(() =>
      expect(onConfirm).toHaveBeenCalledWith('Pricing signed off in the 30 Jun QBR'));
  });

  it('closes only after the decision succeeds', async () => {
    const { onClose, onConfirm } = setup({ kind: 'approve', confirmLabel: 'Approve' });
    type('Approved per QBR');
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(onConfirm).toHaveBeenCalled());
    expect(onClose).toHaveBeenCalled();
  });

  it('stays open with the typed reason intact when the decision fails', async () => {
    // Losing a carefully-worded rejection to a 409 would teach reviewers to
    // write nothing at all.
    const onConfirm = vi.fn().mockRejectedValue(new Error('409'));
    const onClose = vi.fn();
    render(
      <ApprovalDecisionDialog
        open kind="reject" onClose={onClose} onConfirm={onConfirm}
        title="t" description="d" confirmLabel="Decline"
      />,
    );
    type('Budget not confirmed');

    fireEvent.click(screen.getByRole('button', { name: 'Decline' }));

    await waitFor(() => expect(onConfirm).toHaveBeenCalled());
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox')).toHaveValue('Budget not confirmed');
  });

  it('does not carry one decision\'s reason into the next', async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(
      <ApprovalDecisionDialog
        open kind="reject" onClose={() => {}} onConfirm={onConfirm}
        title="first" description="d" confirmLabel="Decline"
      />,
    );
    type('Reason for the FIRST request');

    rerender(
      <ApprovalDecisionDialog
        open={false} kind="reject" onClose={() => {}} onConfirm={onConfirm}
        title="first" description="d" confirmLabel="Decline"
      />,
    );
    rerender(
      <ApprovalDecisionDialog
        open kind="reject" onClose={() => {}} onConfirm={onConfirm}
        title="second" description="d" confirmLabel="Decline"
      />,
    );

    await waitFor(() => expect(screen.getByRole('textbox')).toHaveValue(''));
  });

  it('offers no note field for a cancel, which is not a judgement', () => {
    setup({ kind: 'cancel', confirmLabel: 'Cancel request' });
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('renders caller-supplied context so the decision is made against facts', () => {
    setup({ children: <p>Proposal — USD 10,000</p> });
    expect(screen.getByText('Proposal — USD 10,000')).toBeInTheDocument();
  });
});
