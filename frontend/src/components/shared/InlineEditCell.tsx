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
  value: string | number | null | undefined;
  display: ReactNode;
  type?: 'text' | 'number' | 'date' | 'email' | 'select';
  options?: { value: string; label: string }[];
  editor?: (args: {
    value: string;
    commit: (next: string) => void;
    cancel: () => void;
  }) => ReactNode;
  ariaLabel: string;
  placeholder?: string;
  align?: 'left' | 'right';
  onSave: (newValue: string) => Promise<void>;
}) => {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const selectRef = useRef<HTMLSelectElement>(null);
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

  const settle = async (next: string) => {
    setSaving(true);
    try {
      await onSave(next);
      setInvalid(false);
      setEditing(false);
    } catch {
      setInvalid(true);
      settledRef.current = false;
    } finally {
      setSaving(false);
    }
  };

  const invalidClass = invalid ? INVALID_FIELD : 'border-primary/50';

  const save = async () => {
    if (settledRef.current) return;
    settledRef.current = true;
    const next = draft.trim();
    const prev = value === null || value === undefined ? '' : String(value);
    if (next === prev) { setEditing(false); return; }
    await settle(next);
  };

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
          type={type === 'select' ? 'text' : type}
          value={draft}
          disabled={saving}
          placeholder={placeholder}
          aria-label={ariaLabel}
          onChange={(e) => setDraft(e.target.value)}
          aria-invalid={invalid || undefined}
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
