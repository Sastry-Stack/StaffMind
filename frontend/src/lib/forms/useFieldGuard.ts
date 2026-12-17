import { useCallback, useId, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';

export const INVALID_FIELD =
  'border-destructive ring-2 ring-destructive/40 focus:border-destructive focus:ring-destructive/40';

export const INVALID_GROUP = 'rounded-lg ring-2 ring-destructive/40';

type Markable = HTMLElement | null;

export type FieldGuard<K extends string = string> = {
  blocked: { field: K; message: string } | null;
  block: (field: K, message: string) => false;
  clear: () => void;
  isBlocked: (field: K) => boolean;
  bad: (field: K) => string | undefined;
  badGroup: (field: K) => string | undefined;
  mark: (field: K) => {
    ref: (el: Markable) => void;
    'aria-invalid': boolean;
    'aria-describedby': string | undefined;
    onChangeCapture: () => void;
  };
  markGroup: (field: K) => {
    ref: (el: Markable) => void;
    onChangeCapture: () => void;
  };
  errorId: (field: K) => string;
};

export function useFieldGuard<K extends string = string>(): FieldGuard<K> {
  const uid = useId();
  const [blocked, setBlocked] = useState<{ field: K; message: string } | null>(null);
  const els = useRef(new Map<K, Markable>());

  const errorId = useCallback(
    (field: K) => `err-${uid.replace(/[^\w-]/g, '')}-${field}`,
    [uid],
  );

  const block = useCallback((field: K, message: string) => {
    setBlocked({ field, message });
    toast.error(message);
    const el = els.current.get(field);
    el?.focus?.();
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
    const clearOnEdit = (field: K) => () => { if (isBlocked(field)) setBlocked(null); };
    return {
      blocked,
      block,
      clear,
      isBlocked,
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
