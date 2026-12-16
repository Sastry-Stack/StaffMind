/**
 * StaffMindDock — the Ask StaffMind companion on Today. Mocks StaffMind API to prove
 * the dock reuses the one brain (createSession → send → confirmAction) and
 * renders backend-only content + citations + a confirm-before-execute action.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

vi.mock('@/lib/api/endpoints', () => ({
  StaffMind: {
    createSession: vi.fn(),
    send: vi.fn(),
    confirmAction: vi.fn(),
  },
}));

import { StaffMindDock, STARTERS } from './StaffMindDock';
import { StaffMind } from '@/lib/api/endpoints';

const api = StaffMind as unknown as Record<string, ReturnType<typeof vi.fn>>;

const assistantMsg = (over: Record<string, unknown> = {}) => ({
  id: 'm1', session_id: 's1', role: 'assistant',
  content: 'Focus on the Acme renewal — it slips in 5 days.',
  citations: ['opportunity:abc'], tool_trace: null, proposed_action: null,
  action_intent_id: null, created_at: null, ...over,
});

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  api.createSession.mockResolvedValue({ id: 's1', title: 't', anchors: {}, updated_at: null });
});

describe('StaffMindDock', () => {
  it('shows starter prompts and asks via the shared StaffMind brain', async () => {
    api.send.mockResolvedValue(assistantMsg());
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    // A starter prompt is offered proactively.
    const starter = screen.getByRole('button', { name: 'What should I work on today?' });
    fireEvent.click(starter);
    await waitFor(() => expect(api.createSession).toHaveBeenCalledOnce());
    await waitFor(() => expect(api.send).toHaveBeenCalledWith('s1', 'What should I work on today?'));
    // Backend content + citation render.
    expect(await screen.findByText(/Acme renewal/)).toBeInTheDocument();
    // The chip shows what the source IS, not the identifier we route on:
    // "opportunity:abc" read like a stack trace to a salesperson.
    expect(screen.getByText('Deal · abc')).toBeInTheDocument();
  });

  it('reuses one session across turns', async () => {
    api.send.mockResolvedValue(assistantMsg());
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    const input = screen.getByLabelText('Ask StaffMind');
    fireEvent.change(input, { target: { value: 'which deals are at risk?' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenCalledTimes(1));
    fireEvent.change(input, { target: { value: 'and which approvals?' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenCalledTimes(2));
    // createSession only once — one brain, one session.
    expect(api.createSession).toHaveBeenCalledOnce();
  });

  it('shows a proposed action and confirms through the engine', async () => {
    api.send.mockResolvedValue(assistantMsg({
      proposed_action: { action: 'create_task', args: {}, preview: 'Create a follow-up task for Acme' },
    }));
    api.confirmAction.mockResolvedValue({ intent_id: 'i1', status: 'executed', outcome: 'executed', result: {}, error: null });
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Which approvals are waiting?' }));
    const confirmBtn = await screen.findByRole('button', { name: 'Confirm' });
    fireEvent.click(confirmBtn);
    await waitFor(() => expect(api.confirmAction).toHaveBeenCalledWith('m1'));
    expect(await screen.findByText(/Outcome: executed/)).toBeInTheDocument();
  });

  it('surfaces a failure without fabricating an answer', async () => {
    api.send.mockRejectedValue({ message: 'staffmind down' });
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('staffmind down');
  });

  it('closes to a reopenable pill that keeps the same session', async () => {
    api.send.mockResolvedValue(assistantMsg());
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    expect(await screen.findByText(/Acme renewal/)).toBeInTheDocument();

    // Close is always available — the dock must never be un-dismissable.
    fireEvent.click(screen.getByRole('button', { name: 'Close StaffMind' }));
    expect(screen.queryByLabelText('Ask StaffMind')).not.toBeInTheDocument();
    expect(screen.queryByText(/Acme renewal/)).not.toBeInTheDocument();

    // Reopening resumes the conversation — closing hides, it never discards.
    fireEvent.click(screen.getByRole('button', { name: /Ask StaffMind/ }));
    expect(await screen.findByText(/Acme renewal/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Ask StaffMind'), { target: { value: 'and next?' } });
    fireEvent.keyDown(screen.getByLabelText('Ask StaffMind'), { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenLastCalledWith('s1', 'and next?'));
    expect(api.createSession).toHaveBeenCalledOnce();
  });

  it('can be closed while a turn is still in flight', async () => {
    api.send.mockReturnValue(new Promise(() => {}));  // never resolves
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    expect(await screen.findByText(/StaffMind is thinking/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close StaffMind' }));
    expect(screen.queryByText(/StaffMind is thinking/)).not.toBeInTheDocument();
  });

  it('floats the bottom-dock thread out of page flow (no reflow per turn)', async () => {
    // Regression guard: the bottom dock is sticky INSIDE page flow, so a
    // thread that grows in flow changes the document height on every turn and
    // makes the page jitter. It must be absolutely positioned above the bar.
    api.send.mockResolvedValue(assistantMsg());
    render(<MemoryRouter><StaffMindDock variant="bottom" /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Open Ask StaffMind' }));
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    const answer = await screen.findByText(/Acme renewal/);
    const floating = answer.closest('.absolute');
    expect(floating).not.toBeNull();
    expect(floating!.className).toContain('bottom-full');
    // ...and the input bar is not inside it, so its position never moves.
    expect(floating!.contains(screen.getByLabelText('Ask StaffMind'))).toBe(false);
    // The blue title strip is what separates the chat from the page behind it.
    const title = screen.getByText('Ask StaffMind', { selector: 'span' });
    const header = title.parentElement!;
    expect(header.className).toContain('bg-primary');
    // Close lives ON the title line, and in exactly one place — controls
    // rendered in both the header and the input bar would be a duplicate
    // control with a duplicate accessible name.
    const close = screen.getByRole('button', { name: 'Close StaffMind' });
    expect(header.contains(close)).toBe(true);
    expect(screen.getAllByRole('button', { name: 'Close StaffMind' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Hide conversation' })).toHaveLength(1);
  });

  it('rests as a haloed launcher that cycles the example questions', () => {
    vi.useFakeTimers();
    try {
      const { container } = render(<MemoryRouter><StaffMindDock variant="bottom" /></MemoryRouter>);
      // Collapsed by default: no input, just the blue-filled launcher.
      expect(screen.queryByLabelText('Ask StaffMind')).not.toBeInTheDocument();
      expect(container.querySelector('.surface-overlay-primary')).not.toBeNull();

      // The rotating question is what tells a first-time user what to ask.
      expect(screen.getByText(`“${STARTERS[0]}”`)).toBeInTheDocument();
      act(() => { vi.advanceTimersByTime(3200); });
      expect(screen.getByText(`“${STARTERS[1]}”`)).toBeInTheDocument();
      act(() => { vi.advanceTimersByTime(3200); });
      expect(screen.getByText(`“${STARTERS[2]}”`)).toBeInTheDocument();
      // ...and it wraps rather than running out.
      act(() => { vi.advanceTimersByTime(3200); });
      expect(screen.getByText(`“${STARTERS[0]}”`)).toBeInTheDocument();

      // Rotating text must NOT churn the control's accessible name.
      expect(screen.getByRole('button', { name: 'Open Ask StaffMind' })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('expands on click and drops the halo once open', async () => {
    api.send.mockResolvedValue(assistantMsg());
    const { container } = render(<MemoryRouter><StaffMindDock variant="bottom" /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Open Ask StaffMind' }));

    // Expanded: the input and the blue identity strip are there, no halo —
    // the user got here deliberately, so nothing needs to attract them.
    expect(screen.getByLabelText('Ask StaffMind')).toBeInTheDocument();
    const header = screen.getByText('Ask StaffMind', { selector: 'span' }).parentElement!;
    expect(header.className).toContain('bg-primary');
    expect(container.querySelector('.surface-overlay-primary')).toBeNull();

    // Collapsing returns to the launcher with the conversation intact.
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    await screen.findByText(/Acme renewal/);
    fireEvent.click(screen.getByRole('button', { name: 'Close StaffMind' }));
    expect(container.querySelector('.surface-overlay-primary')).not.toBeNull();
    // A conversation exists now, so the launcher reports it instead of
    // pitching example questions.
    expect(screen.getByText('2 messages')).toBeInTheDocument();
    expect(screen.queryByText(`“${STARTERS[0]}”`)).not.toBeInTheDocument();
  });
});
