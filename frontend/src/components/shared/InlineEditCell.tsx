/**
 * InlineEditCell — the ONE inline cell editor for listing grids (CLAUDE.md
 * rule 12). Grid rows navigate on click, so the edit affordance is a hover
 * pencil (not double-click — that would race the row's onRowClick). Click the
 * pencil → the cell swaps to an input; Enter or blur saves (only if changed),
 * Escape cancels. Errors surface honestly via the caller's onSave (toast) and
 * the display keeps the server truth.
 *
 * SCOPE (deliberate): safe scalar fields only — name-like text, money
 * amounts, dates, titles/emails/phones. Governed fields (stage, Won/Lost,
 * probability, status flips) must NEVER get an inline editor; they stay
 * behind their governed dialogs (rules 7/13; RD §C).
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Pencil, Loader2 } from 'lucide-react';
import { INVALID_FIELD } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

export const InlineEditCell = ({
  value,
  display,
  type = 'text',
  options,
  editor,
  ariaLabel,
  placeholder,
  align = 'left',
  onSave,
}: {
  /** Current raw value (seed for the editor). null/undefined → empty. */
  value: string | number | null | undefined;
  /** Read-mode content (formatted currency/date/text). */
  display: ReactNode;
  type?: 'text' | 'number' | 'date' | 'email' | 'select';
  /** Required for type='select'. A closed set only — this is for fields whose
   *  legal values are a short catalogue (source channel, owner). A field whose
   *  options need searching or paging belongs in the edit drawer's picker, not
   *  in a cell-sized dropdown. */
  options?: { value: string; label: string }[];
  /** Custom control for values a native input/select cannot offer honestly —
   *  an Account whose list needs server-side search and paging, for instance.
   *  The cell still owns the pencil affordance, the saving spinner and the
   *  "unchanged saves nothing" rule; only the control itself is the caller's.
   *  Takes precedence over `type`. */
  editor?: (args: {
    value: string;
    commit: (next: string) => void;
    cancel: () => void;
  }) => ReactNode;
  ariaLabel: string;
  placeholder?: string;
  /** Cell alignment. In a right-aligned column (money), 'right' floats the
   *  hover pencil to the LEFT of the value so the value stays flush with the
   *  column's right edge — matching the read-only rows in the same column. */
  align?: 'left' | 'right';
  /** Persist the new raw value (caller PATCHes + refetches + toasts). Only
   *  called when the value actually changed. */
  onSave: (newValue: string) => Promise<void>;
}) => {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  //: The server refused this value. The editor STAYS OPEN, keeps what was
  //: typed, and turns red — closing on failure threw away the user's input and
  //: left a toast pointing at a cell that had already reverted, so the only way
  //: to act on the message was to find the row and start over.
  const [invalid, setInvalid] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const selectRef = useRef<HTMLSelectElement>(null);
  // Guard against Enter-then-blur double-saving the same draft.
  const settledRef = useRef(false);

  useEffect(() => {
    if (!editing) return;
    (type === 'select' ? selectRef.current : inputRef.current)?.focus();
  }, [editing, type]);

  const begin = (e: React.MouseEvent) => {
    e.stopPropagation();
    setDraft(value === null || value === undefined ? '' : String(value));
    settledRef.current = false;
    setInvalid(false);
    setEditing(true);
  };

  const cancel = () => { settledRef.current = true; setInvalid(false); setEditing(false); };

  /** Shared outcome handling for both the input and the select.
   *  Success closes the editor; a refusal keeps it open, red, and editable so
   *  the fix is one keystroke away instead of a fresh hunt for the row. */
  const settle = async (next: string) => {
    setSaving(true);
    try {
      await onSave(next);
      setInvalid(false);
      setEditing(false);
    } catch {
      // The caller surfaces the reason (toast). Our job is to keep the user
      // where they can act on it.
      setInvalid(true);
      settledRef.current = false; // let them retry without re-opening
    } finally {
      setSaving(false);
    }
  };

  // Through INVALID_FIELD, not a copy of it: this input's base carries an
  // unconditional `focus:ring-ring`, and an inline editor is focused for its
  // entire life -- so with a literal that had no red focus twin, an invalid
  // cell showed the ordinary focus ring and never the red one.
  const invalidClass = invalid ? INVALID_FIELD : 'border-primary/50';

  const save = async () => {
    if (settledRef.current) return;
    settledRef.current = true;
    const next = draft.trim();
    const prev = value === null || value === undefined ? '' : String(value);
    if (next === prev) { setEditing(false); return; }
    await settle(next);
  };

  // A select commits on CHANGE, not on blur+Enter like a text input: picking
  // an option IS the decision, and making the user then click away to confirm
  // it reads as the pick not having registered.
  const commit = async (next: string) => {
    if (settledRef.current) return;
    settledRef.current = true;
    const prev = value === null || value === undefined ? '' : String(value);
    if (next === prev) { setEditing(false); return; }
    await settle(next);
  };

  if (editing && editor) {
    return (
      <span onClick={(e) => e.stopPropagation()} className="inline-flex w-full items-center gap-1">
        <span className={`min-w-0 flex-1 ${invalid ? "rounded-md ring-2 ring-destructive/40" : ""}`}>
          {editor({ value: draft, commit: (next) => void commit(next), cancel })}
        </span>
        {saving && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />}
      </span>
    );
  }

  if (editing && type === 'select') {
    return (
      <span onClick={(e) => e.stopPropagation()} className="inline-flex items-center gap-1">
        <select
          ref={selectRef}
          value={draft}
          disabled={saving}
          aria-label={ariaLabel}
          aria-invalid={invalid || undefined}
          onChange={(e) => { setDraft(e.target.value); void commit(e.target.value); }}
          onBlur={() => { if (!settledRef.current) cancel(); }}
          onKeyDown={(e) => { if (e.key === 'Escape') cancel(); }}
          className={cn('h-7 w-full min-w-24 max-w-44 rounded-md border bg-background px-1.5 text-sm outline-none focus:ring-2 focus:ring-ring', invalidClass)}
        >
          {(options ?? []).map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>
        {saving && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />}
      </span>
    );
  }

  if (editing) {
    return (
      <span onClick={(e) => e.stopPropagation()} className="inline-flex items-center gap-1">
        <input
          ref={inputRef}
          // 'select' is handled by the branch above; narrow so this can never
          // render <input type="select">, which browsers treat as text.
          type={type === 'select' ? 'text' : type}
          value={draft}
          disabled={saving}
          placeholder={placeholder}
          aria-label={ariaLabel}
          onChange={(e) => setDraft(e.target.value)}
          aria-invalid={invalid || undefined}
          // While red, clicking away ABANDONS the edit rather than retrying it.
          // Re-saving on blur would fail again and trap the user in a cell they
          // cannot leave; Escape and clicking away should always be a way out.
          onBlur={() => { if (invalid) cancel(); else void save(); }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') { e.preventDefault(); void save(); }
            if (e.key === 'Escape') cancel();
          }}
          className={cn('h-7 w-full min-w-24 max-w-44 rounded-md border bg-background px-1.5 text-sm outline-none focus:ring-2 focus:ring-ring', invalidClass, align === 'right' && 'text-right')}
        />
        {saving && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />}
      </span>
    );
  }

  return (
    <span className={`group/edit inline-flex max-w-full items-center gap-1 ${align === 'right' ? 'flex-row-reverse' : ''}`}>
      <span className="truncate">{display}</span>
      <button
        type="button"
        aria-label={`Edit ${ariaLabel}`}
        title={`Edit ${ariaLabel}`}
        onClick={begin}
        className="shrink-0 rounded p-0.5 text-muted-foreground opacity-0 transition-opacity hover:bg-accent hover:text-foreground focus:opacity-100 group-hover/edit:opacity-100"
      >
        <Pencil className="h-3 w-3" />
      </button>
    </span>
  );
};

export default InlineEditCell;
