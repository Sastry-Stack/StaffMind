/**
 * useFieldGuard — the ONE way a form refuses to submit (rule 12).
 *
 * Every form in this app used to fail the same way: `toast.error('Pick a
 * region.')` and nothing else. The toast says WHAT is missing but never WHERE,
 * so on a dense dialog — or a scrolled one, where the offending input is off
 * screen — the user is left hunting. Reported against Mark-Deal-as-Won's
 * evidence reference; it was true of every form.
 *
 * A guarded refusal does four things from one call:
 *   1. toasts the message (unchanged behaviour, so nothing regresses),
 *   2. marks the field `aria-invalid` and paints it with INVALID_FIELD,
 *   3. carries the SAME message on the field via aria-describedby, so a screen
 *      reader gets it too (see <FieldError> — VISUALLY HIDDEN since
 *      2026-08-25, at the org's request: the toast already says WHAT and the
 *      highlight says WHERE, so printing it under the input was the same
 *      answer a third time, in a paragraph often taller than the field),
 *   4. focuses + scrolls the field into view.
 * The highlight clears the moment the user edits that field.
 *
 * So the division of labour is: TOAST says what is wrong, HIGHLIGHT + scroll
 * says which field, and the hidden text is there for the users who can see
 * neither. A message that must be READ on screen is not a refusal — it is a
 * verdict the user cannot learn any other way ("that username is taken"), and
 * it belongs in a control's own visible slot, not here.
 *
 * Usage — three touches per field, no per-form state:
 *
 *   const guard = useFieldGuard();
 *   ...
 *   if (!region) return guard.block('region', 'Pick a region.');
 *   ...
 *   <select value={region} onChange={…} {...guard.mark('region')}
 *           className={cn('h-10 w-full …', guard.bad('region'))} />
 *   <FieldError guard={guard} field="region" />
 *
 * ONE message per refusal: pass it to block() and it appears in both places —
 * a toast string and an inline string can never drift apart.
 *
 * Not everything belongs here: load failures, API errors (formatApiError),
 * permission refusals and workflow-state gates ("approve SQL first") have no
 * field to point at and stay plain toasts.
 */
import { useCallback, useId, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';

/** Applied to a blocked field. Border AND ring — a red border alone is easy to
 *  miss on the dark theme. Feed it through cn() so it beats `border-input`.
 *
 *  The `focus:` halves are not decoration. A field's own
 *  `focus:border-primary` / `focus:ring-ring` sits in a DIFFERENT
 *  tailwind-merge group from the unprefixed `border-destructive`, so twMerge
 *  keeps both and the focus variant wins as soon as the field has the cursor —
 *  which is immediately, because `block()` focuses what it refuses. The result
 *  was a purple border over a red ring, reported as "pink instead of red", on
 *  44 of the 47 guarded inputs in the app. Restating the destructive colour
 *  under the same modifier is what lets twMerge drop the competing one. */
export const INVALID_FIELD =
  'border-destructive ring-2 ring-destructive/40 focus:border-destructive focus:ring-destructive/40';

/** Applied to the WRAPPER of a composite control (a picker, a radio group, a
 *  combobox) whose inner element we don't own — ring only, since the border
 *  belongs to whatever is inside.
 *
 *  No `focus:` twin here, on purpose: the focus styling that could compete
 *  lives on the INNER control, in a className this string never merges with,
 *  so restating the colour here would change nothing. If a focused picker ever
 *  reads wrong inside a red ring, that is the picker's own ring to fix. */
export const INVALID_GROUP = 'rounded-lg ring-2 ring-destructive/40';

type Markable = HTMLElement | null;

export type FieldGuard<K extends string = string> = {
  /** The field that blocked the last submit, with the reason. */
  blocked: { field: K; message: string } | null;
  /** Refuse: toast + highlight + focus. Returns false so a handler can
   *  `return guard.block(…)` in one line. */
  block: (field: K, message: string) => false;
  /** Drop any highlight (on close/reset, or once a submit gets through). */
  clear: () => void;
  isBlocked: (field: K) => boolean;
  /** className fragment for a blocked field — `undefined` when it is fine. */
  bad: (field: K) => string | undefined;
  /** Same, for the wrapper of a composite control (picker / group). */
  badGroup: (field: K) => string | undefined;
  /** Spread onto the input/select/textarea: ref + aria + clear-on-edit. */
  mark: (field: K) => {
    ref: (el: Markable) => void;
    'aria-invalid': boolean;
    'aria-describedby': string | undefined;
    onChangeCapture: () => void;
  };
  /** Spread onto the WRAPPER of a composite control we don't own (a picker).
   *  No aria-invalid — that belongs on a real form control — but the ref still
   *  scrolls it into view and the capture handler still clears on any inner
   *  change, because change events bubble. */
  markGroup: (field: K) => {
    ref: (el: Markable) => void;
    onChangeCapture: () => void;
  };
  /** id of this field's inline message — <FieldError> uses it. */
  errorId: (field: K) => string;
};

export function useFieldGuard<K extends string = string>(): FieldGuard<K> {
  const uid = useId();
  const [blocked, setBlocked] = useState<{ field: K; message: string } | null>(null);
  const els = useRef(new Map<K, Markable>());

  // useId embeds ':' — legal in an HTML id but hostile to CSS selectors.
  const errorId = useCallback(
    (field: K) => `err-${uid.replace(/[^\w-]/g, '')}-${field}`,
    [uid],
  );

  const block = useCallback((field: K, message: string) => {
    setBlocked({ field, message });
    toast.error(message);
    const el = els.current.get(field);
    el?.focus?.();
    // Guarded call: the dialog may scroll, and jsdom has no scrollIntoView.
    el?.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
    return false as const;
  }, []);

  const clear = useCallback(() => setBlocked(null), []);

  return useMemo(() => {
    const isBlocked = (field: K) => blocked?.field === field;
    const register = (field: K) => (el: Markable) => {
      if (el) els.current.set(field, el);
      else els.current.delete(field);
    };
    // Capture phase, so it composes with the caller's own onChange instead of
    // competing with it for the prop.
    const clearOnEdit = (field: K) => () => { if (isBlocked(field)) setBlocked(null); };
    return {
      blocked,
      block,
      clear,
      isBlocked,
      // No `messageFor` any more. It existed so a control with its own error
      // slot could PRINT the refusal, which is the thing we just stopped
      // doing; leaving the accessor would be an open invitation to put the
      // sentence back on screen one form at a time. A control that needs the
      // highlight reads `aria-invalid` off mark().
      bad: (field: K) => (isBlocked(field) ? INVALID_FIELD : undefined),
      badGroup: (field: K) => (isBlocked(field) ? INVALID_GROUP : undefined),
      mark: (field: K) => ({
        ref: register(field),
        'aria-invalid': isBlocked(field),
        'aria-describedby': isBlocked(field) ? errorId(field) : undefined,
        onChangeCapture: clearOnEdit(field),
      }),
      markGroup: (field: K) => ({
        ref: register(field),
        onChangeCapture: clearOnEdit(field),
      }),
      errorId,
    };
  }, [blocked, block, clear, errorId]);
}
