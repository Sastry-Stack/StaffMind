/**
 * BantCriterionCheck — the ONE checkbox row for a qualification criterion.
 *
 * Rendered by the Qualification Checklist (BANT) card on the lead detail panel
 * AND, since 2026-08-25, by the Approve-SQL dialog, which lets the approver
 * tick the required items without leaving the dialog. That dialog used to list
 * what was missing as flat text, so someone who HAD confirmed budget on the
 * call had to cancel out, find the card, tick it and reopen — or shrug and take
 * the governed override, which is how an exception becomes routine.
 *
 * Controlled and stateless on purpose (rule 12): it holds no opinion of its
 * own, so both surfaces read the same `qualChecks` and write through the same
 * `handleBantToggle` → PATCH /leads/{id}/bant. A tick in either place is the
 * same tick, and nothing has to sync to anything.
 *
 * Lives here rather than inside Leads.tsx so its test imports a small module
 * instead of the whole Leads page graph — importing the page added enough
 * transform load to time other test files out under parallel runs.
 */
import { cn } from '@/lib/utils';

/** Structural shape of one row in the page's qualification-criteria list.
 *  The list itself stays with the page (Phase 1 moves it to backend config). */
export type QualificationCriterion = {
  id: string;
  label: string;
  required: boolean;
};

export function BantCriterionCheck({
  criterion, checked, disabled, onToggle, className,
}: {
  criterion: QualificationCriterion;
  checked: boolean;
  disabled?: boolean;
  /** Receives the criterion id and the NEW value. */
  onToggle: (id: string, next: boolean) => void;
  className?: string;
}) {
  return (
    // A <label> wrapper, so the text ticks the box too — a bare 4×4 checkbox is
    // a poor target in a dialog someone is trying to clear quickly.
    <label
      className={cn('flex items-center gap-2 rounded-lg border border-border p-2.5 transition-colors',
        disabled ? 'cursor-default opacity-90' : 'cursor-pointer hover:bg-accent/50', className)}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onToggle(criterion.id, e.target.checked)}
        className="h-4 w-4 shrink-0 rounded accent-primary"
      />
      <span className="flex-1 text-xs">{criterion.label}</span>
      {criterion.required && (
        <span className="shrink-0 text-xs text-warning">Required</span>
      )}
    </label>
  );
}

export default BantCriterionCheck;
