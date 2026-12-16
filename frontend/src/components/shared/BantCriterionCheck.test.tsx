/**
 * The three required BANT items are tickable from inside Approve SQL.
 *
 * Requested by the org on 2026-08-25. Before this, that dialog listed exactly
 * what was missing — "Budget Confirmed, Decision Maker Identified, Business
 * Need Validated" — as flat text, and then required an override reason. So an
 * approver who HAD confirmed budget on the call was told what was wrong,
 * shown it, and given no way to say so: cancel out, find the Qualification
 * Checklist card, tick it, reopen. Most people would take the override
 * instead, which is how a governed exception becomes routine and stops meaning
 * anything.
 *
 * The fix carries a rule-12 obligation: NOT a second set of checkboxes. There
 * is one row component and one write path (`handleBantToggle` → PATCH
 * /leads/{id}/bant), so a tick in the dialog and a tick on the panel are the
 * same tick, and every derived reader — the heading, the BANT badge, the
 * checklist card, the stepper advisory, the "override reason (required)"
 * label, the button text — recomputes from the one `qualChecks` state.
 *
 * Two halves, tested two ways. The row is rendered here, because its behaviour
 * is the claim. The page WIRING is asserted against Leads.tsx source, because
 * proving it by rendering means standing up every endpoint that page touches,
 * and the mock would be doing the talking.
 *
 * The row lives in components/shared/ rather than inside Leads.tsx partly so
 * this file imports a small module: importing the page pulled its whole graph
 * into the test run and timed unrelated test files out under parallel load.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { BantCriterionCheck } from './BantCriterionCheck';

const SOURCE = readFileSync(
  join(__dirname, '..', '..', 'pages', 'Leads.tsx'), 'utf-8');

/** The Approve-SQL dialog's own source region. */
const DIALOG = (() => {
  const start = SOURCE.indexOf('{showSqlApproveModal && selected && (');
  expect(start).toBeGreaterThan(-1);
  const end = SOURCE.indexOf('onClick={submitSqlApprove}', start);
  expect(end).toBeGreaterThan(start);
  return SOURCE.slice(start, end);
})();

const REQUIRED = [
  { id: 'budget', label: 'Budget Confirmed', required: true },
  { id: 'authority', label: 'Decision Maker Identified', required: true },
  { id: 'need', label: 'Business Need Validated', required: true },
] as const;

describe('BantCriterionCheck — the one row both surfaces render', () => {
  it('reports the id and the NEW value, so one handler serves both', () => {
    const onToggle = vi.fn();
    render(
      <BantCriterionCheck
        criterion={REQUIRED[0]} checked={false} onToggle={onToggle}
      />,
    );
    fireEvent.click(screen.getByRole('checkbox'));
    expect(onToggle).toHaveBeenCalledWith('budget', true);
  });

  it('unticks — a mis-click is recoverable where it happened', () => {
    const onToggle = vi.fn();
    render(
      <BantCriterionCheck
        criterion={REQUIRED[0]} checked onToggle={onToggle}
      />,
    );
    expect(screen.getByRole('checkbox')).toBeChecked();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(onToggle).toHaveBeenCalledWith('budget', false);
  });

  it('is controlled — it shows the lead, never its own opinion', () => {
    // The row holds no state. That is what makes the dialog and the panel card
    // agree without either one syncing to the other.
    const { rerender } = render(
      <BantCriterionCheck criterion={REQUIRED[1]} checked={false} onToggle={vi.fn()} />,
    );
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    rerender(
      <BantCriterionCheck criterion={REQUIRED[1]} checked onToggle={vi.fn()} />,
    );
    expect(screen.getByRole('checkbox')).toBeChecked();
  });

  it('marks a required criterion, and does not label an optional one', () => {
    const { unmount } = render(
      <BantCriterionCheck criterion={REQUIRED[2]} checked={false} onToggle={vi.fn()} />,
    );
    expect(screen.getByText('Required')).toBeInTheDocument();
    unmount();
    render(
      <BantCriterionCheck
        criterion={{ id: 'timeline', label: 'Timeline Established', required: false }}
        checked={false} onToggle={vi.fn()}
      />,
    );
    expect(screen.queryByText('Required')).toBeNull();
  });

  it('cannot be toggled while a save is in flight', () => {
    render(
      <BantCriterionCheck criterion={REQUIRED[0]} checked={false} disabled onToggle={vi.fn()} />,
    );
    // Asserted on the attribute, not by firing a click and expecting silence:
    // `fireEvent.click` dispatches straight at the node and does not honour
    // `disabled`, so that version would have been testing jsdom rather than
    // this row. A browser fires no click on a disabled input at all.
    expect(screen.getByRole('checkbox')).toBeDisabled();
  });

  it('has a clickable label, so the whole row is the target', () => {
    // A bare 4×4 checkbox is a poor hit area in a dialog people are trying to
    // clear quickly. The <label> wrapper makes the text tick it too.
    render(
      <BantCriterionCheck criterion={REQUIRED[0]} checked={false} onToggle={vi.fn()} />,
    );
    expect(screen.getByText('Budget Confirmed').closest('label')).not.toBeNull();
  });
});

describe('the Approve-SQL dialog renders them', () => {
  it('renders the row component, not its own checkboxes', () => {
    // rule 12: the defect would be a second <input type="checkbox"> here.
    expect(DIALOG).toContain('<BantCriterionCheck');
    expect(DIALOG).not.toContain('type="checkbox"');
  });

  it('is the SAME row the panel card renders — both surfaces, one component', () => {
    // The rule-12 claim in one assertion. A mutation that pointed the panel
    // card at a different component survived everything else in this file:
    // every other test here looks at the dialog, so "one row, two surfaces"
    // was being asserted for exactly one surface.
    // Matched as the element NAME, not as a prefix: a first version of this
    // used toContain('<BantCriterionCheck') and a substring count, and a
    // mutant that renamed the panel card's element to `<BantCriterionCheckX`
    // sailed through both -- the wrong name contains the right one. Built with
    // `new RegExp` from a plain string on purpose; a regex literal is what put
    // an invisible backspace in this file earlier today.
    const ELEMENT = new RegExp('<BantCriterionCheck(?![A-Za-z0-9_])', 'g');
    const card = SOURCE.slice(
      SOURCE.indexOf('Qualification Checklist (BANT)'),
      SOURCE.indexOf('AI assist modal'),
    );
    expect(card.match(ELEMENT) || []).toHaveLength(1);
    expect(card).not.toContain('type="checkbox"');
    expect(SOURCE.match(ELEMENT) || []).toHaveLength(2);
    // ...and exactly one import of it, so neither surface has a local copy.
    // Counted as a plain substring: a regex here needs both JS and shell
    // escaping for the '@/components/...' path and silently matched nothing.
    const IMPORT = "import { BantCriterionCheck } from '@/components/shared/BantCriterionCheck';";
    expect(SOURCE.split(IMPORT).length - 1).toBe(1);
  });

  it('writes through the same handler as the panel card', () => {
    // One write path. Two would mean two chances to forget the rollback, the
    // audit or the refetch.
    expect(DIALOG).toContain('onToggle={handleBantToggle}');
    expect(SOURCE.match(/onToggle=\{handleBantToggle\}/g)).toHaveLength(2);
    expect(SOURCE.match(/LeadsApi\.setBant/g)).toHaveLength(1);
  });

  it('reads the same state the rest of the page reads', () => {
    expect(DIALOG).toContain('checked={qualChecks[criterion.id] || false}');
  });

  it('lists the required three from the criteria list, not a copy', () => {
    // A second hardcoded list of three labels would drift the day someone
    // changes what `required` means.
    expect(DIALOG).toContain('requiredQualificationCriteria.map');
    expect(SOURCE).toContain(
      'const requiredQualificationCriteria = qualificationCriteria.filter((c) => c.required)',
    );
  });

  it('keeps all three on screen even when nothing is missing', () => {
    // The old block was `{bantMissing.length > 0 && (…)}` around the WHOLE
    // box. Ticking the last item under that condition unmounts the row just
    // ticked — no way to undo a mis-click from where it happened, and that
    // mis-click costs an override nobody needed.
    //
    // `bantMissing` still gates things INSIDE the box (the "you can still
    // approve without ticking them" line, which is untrue once nothing is
    // missing), so this is positional rather than a banned string: nothing
    // between the box opening and the checkbox list may be conditional on it.
    const box = DIALOG.indexOf('{canActBant && (');
    const list = DIALOG.indexOf('requiredQualificationCriteria.map');
    expect(box).toBeGreaterThan(-1);
    expect(list).toBeGreaterThan(box);
    expect(DIALOG.slice(box, list)).not.toContain('bantMissing.length > 0 && (');
  });

  it('gates on the permission that governs the write', () => {
    // canActBant, not canActSql. They are the same predicate today; if they
    // ever diverge this must render read-only rather than a control that 403s.
    expect(SOURCE).toContain('const canActBant = canSeeBant && (isActorManagerPlus || isOwnLead)');
  });
});

describe('what the ticks change, without anything being recomputed', () => {
  it('leaves the missing-count derived from the one state', () => {
    expect(SOURCE).toContain(
      'const bantMissing = qualificationCriteria.filter((c) => c.required && !qualChecks[c.id]).map((c) => c.label);',
    );
  });

  it('still requires a reason only while something is unconfirmed', () => {
    expect(SOURCE).toContain('if (bantMissing.length > 0 && !sqlApproveRationale.trim()) {');
  });

  it('still sends bant_override only while something is unconfirmed', () => {
    // The governed part. Ticking the items is not a way to skip the override —
    // it is a way to not NEED one, which is the whole point.
    expect(SOURCE).toContain('if (bantMissing.length > 0) body.bant_override = true;');
  });

  it('drops the reason refusal when the last item is ticked', () => {
    // The guard clears on edit of its OWN field. Here the refusal is satisfied
    // from a different control, so a red ring would sit around a box that is
    // no longer required.
    expect(SOURCE).toContain('if (requiredQualificationCriteria.every((c) => optimistic[c.id])) {');
    const toggle = SOURCE.slice(
      SOURCE.indexOf('const handleBantToggle'),
      SOURCE.indexOf('LeadsApi.setBant'),
    );
    expect(toggle).toContain('sqlGuard.clear();');
  });

  it('rolls the tick back if the save fails', () => {
    // Pre-existing, pinned because the dialog now depends on it: an optimistic
    // tick that silently failed would tell the approver they had confirmed
    // budget when the lead says otherwise.
    const toggle = SOURCE.slice(
      SOURCE.indexOf('const handleBantToggle'),
      SOURCE.indexOf('const openSqlApproveModal'),
    );
    expect(toggle).toContain('setQualChecks(prior);');
    expect(toggle).toMatch(/toast\.error\(formatApiError\(err, 'Failed to save BANT'\)\)/);
  });
});
