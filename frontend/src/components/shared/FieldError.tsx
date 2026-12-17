import { cn } from '@/lib/utils';
import type { FieldGuard } from '@/lib/forms/useFieldGuard';

export function FieldError<K extends string>({
  guard, field, className,
}: {
  guard: FieldGuard<K>;
  field: K;
  className?: string;
}) {
  if (!guard.isBlocked(field)) return null;
  return (
    <p
      id={guard.errorId(field)}
      role="alert"
      className={cn('sr-only', className)}
    >
      {guard.blocked?.message}
    </p>
  );
}

export default FieldError;
