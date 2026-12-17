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
    const starter = screen.getByRole('button', { name: 'What should I work on today?' });
    fireEvent.click(starter);
    await waitFor(() => expect(api.createSession).toHaveBeenCalledOnce());
    await waitFor(() => expect(api.send).toHaveBeenCalledWith('s1', 'What should I work on today?'));
    expect(await screen.findByText(/Acme renewal/)).toBeInTheDocument();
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

    fireEvent.click(screen.getByRole('button', { name: 'Close StaffMind' }));
    expect(screen.queryByLabelText('Ask StaffMind')).not.toBeInTheDocument();
    expect(screen.queryByText(/Acme renewal/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Ask StaffMind/ }));
    expect(await screen.findByText(/Acme renewal/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Ask StaffMind'), { target: { value: 'and next?' } });
    fireEvent.keyDown(screen.getByLabelText('Ask StaffMind'), { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenLastCalledWith('s1', 'and next?'));
    expect(api.createSession).toHaveBeenCalledOnce();
  });

  it('can be closed while a turn is still in flight', async () => {
    api.send.mockReturnValue(new Promise(() => {}));
    render(<MemoryRouter><StaffMindDock /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    expect(await screen.findByText(/StaffMind is thinking/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close StaffMind' }));
    expect(screen.queryByText(/StaffMind is thinking/)).not.toBeInTheDocument();
  });

  it('floats the bottom-dock thread out of page flow (no reflow per turn)', async () => {
    api.send.mockResolvedValue(assistantMsg());
    render(<MemoryRouter><StaffMindDock variant="bottom" /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Open Ask StaffMind' }));
    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    const answer = await screen.findByText(/Acme renewal/);
    const floating = answer.closest('.absolute');
    expect(floating).not.toBeNull();
    expect(floating!.className).toContain('bottom-full');
    expect(floating!.contains(screen.getByLabelText('Ask StaffMind'))).toBe(false);
    const title = screen.getByText('Ask StaffMind', { selector: 'span' });
    const header = title.parentElement!;
    expect(header.className).toContain('bg-primary');
    const close = screen.getByRole('button', { name: 'Close StaffMind' });
    expect(header.contains(close)).toBe(true);
    expect(screen.getAllByRole('button', { name: 'Close StaffMind' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Hide conversation' })).toHaveLength(1);
  });

  it('rests as a haloed launcher that cycles the example questions', () => {
    vi.useFakeTimers();
    try {
      const { container } = render(<MemoryRouter><StaffMindDock variant="bottom" /></MemoryRouter>);
      expect(screen.queryByLabelText('Ask StaffMind')).not.toBeInTheDocument();
      expect(container.querySelector('.surface-overlay-primary')).not.toBeNull();

      expect(screen.getByText(`“${STARTERS[0]}”`)).toBeInTheDocument();
      act(() => { vi.advanceTimersByTime(3200); });
      expect(screen.getByText(`“${STARTERS[1]}”`)).toBeInTheDocument();
      act(() => { vi.advanceTimersByTime(3200); });
      expect(screen.getByText(`“${STARTERS[2]}”`)).toBeInTheDocument();
      act(() => { vi.advanceTimersByTime(3200); });
      expect(screen.getByText(`“${STARTERS[0]}”`)).toBeInTheDocument();

      expect(screen.getByRole('button', { name: 'Open Ask StaffMind' })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('expands on click and drops the halo once open', async () => {
    api.send.mockResolvedValue(assistantMsg());
    const { container } = render(<MemoryRouter><StaffMindDock variant="bottom" /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: 'Open Ask StaffMind' }));

    expect(screen.getByLabelText('Ask StaffMind')).toBeInTheDocument();
    const header = screen.getByText('Ask StaffMind', { selector: 'span' }).parentElement!;
    expect(header.className).toContain('bg-primary');
    expect(container.querySelector('.surface-overlay-primary')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Which deals are at risk?' }));
    await screen.findByText(/Acme renewal/);
    fireEvent.click(screen.getByRole('button', { name: 'Close StaffMind' }));
    expect(container.querySelector('.surface-overlay-primary')).not.toBeNull();
    expect(screen.getByText('2 messages')).toBeInTheDocument();
    expect(screen.queryByText(`“${STARTERS[0]}”`)).not.toBeInTheDocument();
  });
});
