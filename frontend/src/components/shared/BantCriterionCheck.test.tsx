import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

import { BantCriterionCheck } from './BantCriterionCheck';

const SOURCE = readFileSync(
  join(__dirname, '..', '..', 'pages', 'Leads.tsx'), 'utf-8');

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
    expect(screen.getByRole('checkbox')).toBeDisabled();
  });

  it('has a clickable label, so the whole row is the target', () => {
    render(
      <BantCriterionCheck criterion={REQUIRED[0]} checked={false} onToggle={vi.fn()} />,
    );
    expect(screen.getByText('Budget Confirmed').closest('label')).not.toBeNull();
  });
});

describe('the Approve-SQL dialog renders them', () => {
  it('renders the row component, not its own checkboxes', () => {
    expect(DIALOG).toContain('<BantCriterionCheck');
    expect(DIALOG).not.toContain('type="checkbox"');
  });

  it('is the SAME row the panel card renders — both surfaces, one component', () => {
    const ELEMENT = new RegExp('<BantCriterionCheck(?![A-Za-z0-9_])', 'g');
    const first = SOURCE.search(ELEMENT);
    const card = SOURCE.slice(Math.max(0, first - 600), first + 600);
    expect(card.match(ELEMENT) || []).toHaveLength(1);
    expect(card).not.toContain('type="checkbox"');
    expect(SOURCE.match(ELEMENT) || []).toHaveLength(2);
    const IMPORT = "import { BantCriterionCheck } from '@/components/shared/BantCriterionCheck';";
    expect(SOURCE.split(IMPORT).length - 1).toBe(1);
  });

  it('writes through the same handler as the panel card', () => {
    expect(DIALOG).toContain('onToggle={handleBantToggle}');
    expect(SOURCE.match(/onToggle=\{handleBantToggle\}/g)).toHaveLength(2);
    expect(SOURCE.match(/LeadsApi\.setBant/g)).toHaveLength(1);
  });

  it('reads the same state the rest of the page reads', () => {
    expect(DIALOG).toContain('checked={qualChecks[criterion.id] || false}');
  });

  it('lists the required three from the criteria list, not a copy', () => {
    expect(DIALOG).toContain('requiredQualificationCriteria.map');
    expect(SOURCE).toContain(
      'const requiredQualificationCriteria = qualificationCriteria.filter((c) => c.required)',
    );
  });

  it('keeps all three on screen even when nothing is missing', () => {
    const box = DIALOG.indexOf('{canActBant && (');
    const list = DIALOG.indexOf('requiredQualificationCriteria.map');
    expect(box).toBeGreaterThan(-1);
    expect(list).toBeGreaterThan(box);
    expect(DIALOG.slice(box, list)).not.toContain('bantMissing.length > 0 && (');
  });

  it('gates on the permission that governs the write', () => {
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
    expect(SOURCE).toContain('if (bantMissing.length > 0) body.bant_override = true;');
  });

  it('drops the reason refusal when the last item is ticked', () => {
    expect(SOURCE).toContain('if (requiredQualificationCriteria.every((c) => optimistic[c.id])) {');
    const toggle = SOURCE.slice(
      SOURCE.indexOf('const handleBantToggle'),
      SOURCE.indexOf('LeadsApi.setBant'),
    );
    expect(toggle).toContain('sqlGuard.clear();');
  });

  it('rolls the tick back if the save fails', () => {
    const toggle = SOURCE.slice(
      SOURCE.indexOf('const handleBantToggle'),
      SOURCE.indexOf('const openSqlApproveModal'),
    );
    expect(toggle).toContain('setQualChecks(prior);');
    expect(toggle).toMatch(/toast\.error\(formatApiError\(err, 'Failed to save BANT'\)\)/);
  });
});
