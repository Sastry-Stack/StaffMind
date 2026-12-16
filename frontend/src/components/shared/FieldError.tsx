/**
 * FieldError — the accessible half of a guarded refusal (see lib/forms/useFieldGuard).
 *
 * Renders nothing until its field is the one blocking submit. Then it carries
 * the guard's message under the id that field's `aria-describedby` points at —
 * but VISUALLY HIDDEN (org, 2026-08-25).
 *
 * Why hidden rather than shown: `guard.block` already toasts the same sentence,
 * so printing it under the field put the identical text on screen twice, and on
 * a short field the paragraph was bigger than the field it described. The toast
 * says WHAT is missing; the red border + ring + scroll-to says WHERE. The
 * sentence under the input was the third copy of an answer already given.
 *
 * Why hidden rather than DELETED: a screen-reader user gets neither the colour
 * nor the position. For them this element is the only thing that says what is
 * wrong with the field their cursor just landed in, so it stays in the DOM,
 * stays wired to `aria-describedby`, and keeps `role="alert"` so it is
 * announced. `sr-only` clips it; it does not `display: none` it, which would
 * take it out of the accessibility tree along with the pixels.
 *
 * The copy still comes from the guard, never from here, so the toast and the
 * announced text can never drift apart.
 */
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
      // `sr-only` is the whole visual contract of this component. A caller
      // passing className cannot get its text back on screen by accident —
      // anything it adds lands after, and there is nothing here to override
      // except the clipping, which is deliberate.
      className={cn('sr-only', className)}
    >
      {guard.blocked?.message}
    </p>
  );
}

export default FieldError;
