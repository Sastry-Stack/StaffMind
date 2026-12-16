/**
 * The ONE reassign-owner dialog — behaviour, and the rules it inherited.
 *
 * UAT 2026-08-25 ("Opportunity Owner Should Be Editable"). This dialog was
 * page-embedded in Leads.tsx; the Deal Workspace needed the same capability, so
 * it was extracted here rather than copied (CLAUDE.md rule 12).
 *
 * Two of these assertions MOVED from Leads.submitButtonsAnswer.test.ts with the
 * dialog, and are the reason this file exists rather than the coverage simply
 * being deleted:
 *   - the Reassign button must NOT disable itself because the picker is empty
 *     (a grey button never says WHICH field is missing, and here there is
 *     exactly one) — it answers the click through `guard.block` instead;
 *   - the refusal renders a <FieldError> for that guard.
 *
 * The rest is what the extraction newly owns: the caller supplies the governed
 * call (lead and deal are different endpoints), the server's refusal sentence is
 * surfaced verbatim rather than replaced with a generic failure, and the target
 * list is narrowed by the caller's ownerRoles.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const toastError = vi.fn();
const toastSuccess = vi.fn();
vi.mock('sonner', () => ({
  toast: { error: (...a: unknown[]) => toastError(...a), success: (...a: unknown[]) => toastSuccess(...a) },
}));

// The picker is exercised in its own tests; here it only needs to yield a value.
let lastRoles: readonly string[] | undefined;
vi.mock('@/components/pickers', () => ({
  UserPicker: ({ roles, onChange }: { roles?: readonly string[]; onChange: (id: string) => void }) => {
    lastRoles = roles;
    return (
      <button type="button" data-testid="fake-picker" onClick={() => onChange('new-owner-id')}>
        pick
      </button>
    );
  },
}));

import { ReassignOwnerModal } from './ReassignOwnerModal';

const SOURCE = readFileSync(join(__dirname, 'ReassignOwnerModal.tsx'), 'utf-8');

const setup = (over: Partial<React.ComponentProps<typeof ReassignOwnerModal>> = {}) => {
  const submit = over.submit ?? vi.fn().mockResolvedValue({});
  const onReassigned = over.onReassigned ?? vi.fn();
  const onClose = over.onClose ?? vi.fn();
  render(
    <ReassignOwnerModal
      open
      onClose={onClose}
      onReassigned={onReassigned}
      submit={submit as (id: string) => Promise<unknown>}
      entityLabel="Deal"
      recordName="Acme migration"
      currentOwnerName="Dev SalesRep"
      ownerRoles={['sales_rep', 'sales_manager']}
      {...over}
    />,
  );
  return { submit, onReassigned, onClose };
};

beforeEach(() => {
  toastError.mockClear();
  toastSuccess.mockClear();
  lastRoles = undefined;
});

// ── the two rules inherited from the Leads test ────────────────────────────

describe('the Reassign button answers the click', () => {
  it('is never disabled because the picker is empty', () => {
    const tag = SOURCE.slice(SOURCE.indexOf('onClick={save}'));
    const opening = tag.slice(0, tag.indexOf('>'));
    // Only work-in-flight may disable it — never a value the user can supply.
    expect(opening).toContain('disabled={saving}');
    expect(opening).not.toMatch(/disabled=\{[^}]*newOwner/);
  });

  it('refuses an empty owner through the guard, not a dead button', async () => {
    const { submit } = setup();
    fireEvent.click(screen.getByRole('button', { name: /^reassign$/i }));
    expect(submit).not.toHaveBeenCalled();
    // The refusal is announced (guard.block toasts + marks the field).
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
  });

  it('renders a FieldError for its guard', () => {
    expect(SOURCE).toContain('guard={guard}');
    expect(SOURCE).toMatch(/guard\.block\('owner'/);
  });
});

// ── what the extraction owns ───────────────────────────────────────────────

describe('the governed call belongs to the caller', () => {
  it('submits the picked owner and reports success', async () => {
    const { submit, onReassigned, onClose } = setup();
    fireEvent.click(screen.getByTestId('fake-picker'));
    fireEvent.click(screen.getByRole('button', { name: /^reassign$/i }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith('new-owner-id'));
    expect(onReassigned).toHaveBeenCalledWith('new-owner-id');
    expect(onClose).toHaveBeenCalled();
    expect(toastSuccess).toHaveBeenCalled();
  });

  it('narrows the picker to the roles the caller allows', async () => {
    setup({ ownerRoles: ['sales_manager', 'exec'] });
    await waitFor(() => expect(lastRoles).toEqual(['sales_manager', 'exec']));
  });

  it("surfaces the server's refusal instead of a generic failure", async () => {
    // A closed deal keeps its owner; an owner who cannot work it is refused.
    // Those sentences are the useful part — they must not be swallowed.
    const submit = vi.fn().mockRejectedValue({
      response: { data: { error: { message: 'This deal is closed, so it keeps its owner.' } } },
    });
    const { onClose } = setup({ submit });
    fireEvent.click(screen.getByTestId('fake-picker'));
    fireEvent.click(screen.getByRole('button', { name: /^reassign$/i }));
    await waitFor(() => expect(toastError).toHaveBeenCalled());
    expect(String(toastError.mock.calls[0][0])).toMatch(/keeps its owner/i);
    // A refused save leaves the dialog OPEN so the user can pick someone else.
    expect(onClose).not.toHaveBeenCalled();
  });

  it('says who owns the record now, so the change is visible', () => {
    setup();
    expect(screen.getByText(/Dev SalesRep/)).toBeTruthy();
  });

  it('names the record being reassigned', () => {
    setup();
    expect(screen.getByText(/Acme migration/)).toBeTruthy();
  });
});

describe('reuse', () => {
  it('takes the endpoint from the caller — it never picks lead vs deal itself', () => {
    // The whole point of the extraction: one dialog, two governed endpoints.
    // Comments are stripped first — the doc block NAMES both endpoints to
    // explain why `submit` is a prop, and asserting against prose would fail on
    // its own explanation.
    const code = SOURCE.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    expect(code).not.toContain('/leads/');
    expect(code).not.toContain('/opportunities/');
    expect(code).not.toMatch(/LeadsApi|OpportunitiesApi/);
    // What it DOES depend on: a call handed in by the caller.
    expect(code).toMatch(/submit\(newOwner\)/);
  });
});
