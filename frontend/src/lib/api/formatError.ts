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
  if (err instanceof BackendDownError) return err.message;
  if (err instanceof NotFoundError) return err.message;
  if (err instanceof PermissionDeniedError) return err.message;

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
        const lines = fields.slice(0, 3).map(_summarizeField);
        const more = fields.length > 3 ? ` (+${fields.length - 3} more)` : '';
        return `${baseMsg}: ${lines.join('; ')}${more}`;
      }
      return baseMsg;
    }
    if (typeof data.detail === 'string') return data.detail;
    if (typeof data.message === 'string') return data.message;
  }

  if (err && typeof err === 'object' && 'message' in err) {
    const m = (err as { message?: unknown }).message;
    if (typeof m === 'string' && m.length > 0) return m;
  }
  return fallback;
};

export const apiErrorField = (err: unknown): string | null => {
  const data = (err as AxiosError<BackendErrorShape>)?.response?.data;
  const field = data?.error?.details?.field;
  return typeof field === 'string' && field ? field : null;
};

export const apiErrorBody = (
  err: unknown,
): { code: string; details: Record<string, unknown> } | null => {
  const e = (err as AxiosError<BackendErrorShape>)?.response?.data?.error;
  return e?.code ? { code: e.code, details: (e.details ?? {}) as Record<string, unknown> } : null;
};
