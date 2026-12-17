import { beforeAll, describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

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

const assignRole = vi.fn();
const team = vi.fn();
vi.mock('@/lib/api/endpoints', () => ({
  Staffing: {
    assignRole: (...a: unknown[]) => assignRole(...a),
    team: () => team(),
  },
}));

const toastError = vi.fn();
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: (m: string) => toastError(m) } }));

import { RoleTeamDialog } from './RoleTeamDialog';

const PEOPLE = [
  { id: 'u1', name: 'Asha Rao', role: 'recruiter' },
  { id: 'u2', name: 'Ben Carter', role: 'recruiter' },
  { id: 'u3', name: 'Dana Brooks', role: 'account_manager' },
];

const open = (assignees: { user_id: string; name: string | null }[]) =>
  render(
    <RoleTeamDialog
      open
      onClose={() => {}}
      requirementId="req-1"
      role={{ id: 'role-1', title: 'QA Engineer', assignees } as never}
      onSaved={() => {}}
    />,
  );

const pick = async (name: string) => {
  fireEvent.click(await screen.findByTestId('picker-role-team'));
  fireEvent.click(await screen.findByRole('option', { name: new RegExp(name) }));
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
};

const save = () => fireEvent.click(screen.getByRole('button', { name: 'Save team' }));

beforeEach(() => {
  assignRole.mockReset().mockResolvedValue({});
  team.mockReset().mockResolvedValue(PEOPLE);
  toastError.mockReset();
});

describe('RoleTeamDialog', () => {
  it('sends everybody who is on the role, not only the person just added', async () => {
    open([{ user_id: 'u1', name: 'Asha Rao' }]);
    await pick('Ben Carter');
    save();
    await waitFor(() => expect(assignRole).toHaveBeenCalled());
    expect(assignRole.mock.calls[0][0]).toBe('req-1');
    expect(assignRole.mock.calls[0][1]).toBe('role-1');
    expect([...assignRole.mock.calls[0][2]].sort()).toEqual(['u1', 'u2']);
  });

  it('opens on the people already assigned, so saving unchanged changes nothing', async () => {
    open([
      { user_id: 'u1', name: 'Asha Rao' },
      { user_id: 'u3', name: 'Dana Brooks' },
    ]);
    await screen.findByText('Asha Rao');
    save();
    await waitFor(() => expect(assignRole).toHaveBeenCalled());
    expect([...assignRole.mock.calls[0][2]].sort()).toEqual(['u1', 'u3']);
  });

  it('can take the last person off — an empty team is a real answer', async () => {
    open([{ user_id: 'u1', name: 'Asha Rao' }]);
    await pick('Asha Rao');
    save();
    await waitFor(() => expect(assignRole).toHaveBeenCalled());
    expect(assignRole.mock.calls[0][2]).toEqual([]);
  });

  it('says so when the save fails, instead of closing as though it worked', async () => {
    assignRole.mockRejectedValue(new Error('nope'));
    open([]);
    await pick('Asha Rao');
    save();
    await waitFor(() => expect(toastError).toHaveBeenCalled());
  });

  it('says the team could not be loaded rather than showing an empty list', async () => {
    team.mockRejectedValue(new Error('offline'));
    open([]);
    fireEvent.click(await screen.findByTestId('picker-role-team'));
    expect(await screen.findByText(/could not be loaded/i)).toBeTruthy();
  });
});
