/**
 * formatApiError — extract a human-readable message from a thrown API error.
 *
 * The FastAPI backend (src/core/exceptions.py) returns errors as:
 *   { "error": { "code": "...", "message": "...", "details": { ... } } }
 * For 422 (RequestValidationError), `details.fields` is a list of pydantic
 * error objects: [{ loc: [...], msg: '...', type: '...' }, ...].
 *
 * Axios surfaces this as `err.response.data`. The previous client.ts pulled
 * `data.detail || data.message` — but neither key exists, so the toast just
 * showed `error.message` (typically "Request failed with status code 422").
 *
 * This helper:
 *  1) Tries the typed error classes (BackendDownError, PermissionDenied, etc).
 *  2) Falls back to `err.response.data.error.message` + a field summary for 422.
 *  3) Lastly, falls back to err.message or 'Unexpected error'.
 */
import type { AxiosError } from 'axios';

import {
  BackendDownError,
  NotFoundError,
  PermissionDeniedError,
} from './client';

type FieldErr = { loc?: unknown[]; msg?: string; type?: string };

type BackendErrorShape = {
  error?: {
    code?: string;
    message?: string;
    details?: { fields?: FieldErr[] } & Record<string, unknown>;
  };
  // Legacy / starlette HTTPException shape (uses `detail`).
  detail?: string;
  message?: string;
};

const _summarizeField = (f: FieldErr): string => {
  const loc = Array.isArray(f.loc)
    ? f.loc.filter((s) => s !== 'body' && typeof s === 'string').join('.')
    : '';
  const msg = typeof f.msg === 'string' ? f.msg : 'invalid';
  return loc ? `${loc}: ${msg}` : msg;
};

export const formatApiError = (err: unknown, fallback = 'Request failed'): string => {
  // Typed errors from client.ts — short-circuit so the UI sees a clean string.
  if (err instanceof BackendDownError) return err.message;
  if (err instanceof NotFoundError) return err.message;
  if (err instanceof PermissionDeniedError) return err.message;

  // Axios error → look inside response.data for the typed envelope.
  const axiosErr = err as AxiosError<BackendErrorShape> | undefined;
  const data = axiosErr?.response?.data;
  if (data && typeof data === 'object') {
    const envelope = data.error;
    if (envelope && typeof envelope === 'object') {
      const baseMsg = typeof envelope.message === 'string' && envelope.message.length > 0
        ? envelope.message
        : fallback;
      const fields = envelope.details?.fields;
      if (Array.isArray(fields) && fields.length > 0) {
        // Surface up to 3 field-level reasons so the toast stays compact.
        const lines = fields.slice(0, 3).map(_summarizeField);
        const more = fields.length > 3 ? ` (+${fields.length - 3} more)` : '';
        return `${baseMsg}: ${lines.join('; ')}${more}`;
      }
      return baseMsg;
    }
    // Legacy starlette shape.
    if (typeof data.detail === 'string') return data.detail;
    if (typeof data.message === 'string') return data.message;
  }

  if (err && typeof err === 'object' && 'message' in err) {
    const m = (err as { message?: unknown }).message;
    if (typeof m === 'string' && m.length > 0) return m;
  }
  return fallback;
};

/**
 * The FIELD a backend refusal is about, when it names one.
 *
 * Services that refuse a specific input put `{"field": "subject"}` in the
 * error's `details` (LeadService's duplicate-name guard is the first). Without
 * this, such a refusal could only ever be a bare toast — which says WHAT is
 * wrong but never WHERE, the exact defect `useFieldGuard` exists to prevent
 * (CLAUDE.md rule 12). With it, a caller can route the server's message to the
 * offending input: marked, described and focused.
 *
 * Returns null when the error names no field, so callers fall back to a toast.
 */
export const apiErrorField = (err: unknown): string | null => {
  const data = (err as AxiosError<BackendErrorShape>)?.response?.data;
  const field = data?.error?.details?.field;
  return typeof field === 'string' && field ? field : null;
};

/** The server's error `code` and `details`, for a caller that answers one
 *  specific refusal differently (e.g. Use this's "already filled — replace?",
 *  USE_THIS_NEEDS_CONFIRM). Null when the error is not the server's shape. */
export const apiErrorBody = (
  err: unknown,
): { code: string; details: Record<string, unknown> } | null => {
  const e = (err as AxiosError<BackendErrorShape>)?.response?.data?.error;
  return e?.code ? { code: e.code, details: (e.details ?? {}) as Record<string, unknown> } : null;
};
