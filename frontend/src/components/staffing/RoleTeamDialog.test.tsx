/**
 * RoleTeamDialog — who is working a role.
 *
 * The endpoint is a PUT whose body is the COMPLETE set of people, so the one
 * way this screen can be wrong is sending a set that is not what the user is
 * looking at: a delta, a stale list, or an empty array it reached by accident.
 * These tests are about that body.
 */
import { beforeAll, describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

// The same local polyfills MultiSelectField.test and ApprovalDecisionDialog
// .test record: Radix drives off Pointer Events and measures its trigger with
// a ResizeObserver, neither of which jsdom implements.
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

/** Open the picker, click one person by name, and close it again.
 *
 *  The popover is modal (it has to be — see the note in MultiSelectField), so
 *  while it is open everything behind it is aria-hidden and Save is not
 *  reachable by role. That is correct behaviour, not a test workaround: a
 *  real user closes the list before saving too. */
const pick = async (name: string) => {
  fireEvent.click(await screen.findByTestId('picker-role-team'));
  // By ROLE, not by text: somebody already on the role is named twice — once
  // as a chip on the trigger and once in the list — and only the list row is
  // the one that toggles.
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
    // The defect a delta-shaped body would cause: adding Ben removes Asha.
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
    // Nobody assigned is the state every role starts in, so clearing one has
    // to be expressible. A dialog that refused an empty set would make
    // "assigned by mistake" permanent.
    open([{ user_id: 'u1', name: 'Asha Rao' }]);
    await pick('Asha Rao'); // toggles off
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
    // An empty picker reads as "there is nobody to assign", which is a
    // different fact from "we could not ask".
    team.mockRejectedValue(new Error('offline'));
    open([]);
    fireEvent.click(await screen.findByTestId('picker-role-team'));
    expect(await screen.findByText(/could not be loaded/i)).toBeTruthy();
  });
});
