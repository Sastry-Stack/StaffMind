import { cn } from '@/lib/utils';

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
  onToggle: (id: string, next: boolean) => void;
  className?: string;
}) {
  return (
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
