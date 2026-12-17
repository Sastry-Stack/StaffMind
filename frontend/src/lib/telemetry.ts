import { useCallback, useEffect, useRef } from 'react';
import { api } from './api/client';

const FLUSH_INTERVAL_MS = 30_000;
const MAX_BUFFER = 50;
const POST_TIMEOUT_MS = 5_000;

type RawEvent = {
  event_type: string;
  occurred_at: string;
  metadata?: Record<string, unknown> | null;
};

const buffer: RawEvent[] = [];
let flushInFlight = false;

const flushNow = async () => {
  if (flushInFlight) return;
  if (buffer.length === 0) return;
  flushInFlight = true;
  const batch = buffer.splice(0, buffer.length);
  try {
    await api.post(
      '/telemetry/event',
      { events: batch },
      { timeout: POST_TIMEOUT_MS },
    );
  } catch {
  } finally {
    flushInFlight = false;
  }
};

const enqueue = (event_type: string, metadata?: Record<string, unknown>) => {
  if (!event_type) return;
  buffer.push({
    event_type,
    occurred_at: new Date().toISOString(),
    metadata: metadata ?? null,
  });
  if (buffer.length >= MAX_BUFFER) {
    void flushNow();
  }
};

export function useTelemetry() {
  const installed = useRef(false);

  useEffect(() => {
    if (installed.current) return;
    installed.current = true;

    const interval = window.setInterval(() => {
      void flushNow();
    }, FLUSH_INTERVAL_MS);

    const onVisibility = () => {
      if (document.visibilityState === 'hidden') {
        void flushNow();
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    return () => {
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisibility);
      void flushNow();
    };
  }, []);

  const emit = useCallback((event_type: string, metadata?: Record<string, unknown>) => {
    enqueue(event_type, metadata);
  }, []);

  const emitLogin = useCallback(() => enqueue('auth.login'), []);
  const emitLogout = useCallback(() => {
    enqueue('auth.logout');
    void flushNow();
  }, []);
  const emitPageView = useCallback((route: string) => {
    enqueue(`page.${route}`, { route });
  }, []);
  const emitMutation = useCallback((name: string, ok: boolean = true) => {
    enqueue(`mutation.${name}`, { ok });
  }, []);

  return { emit, emitLogin, emitLogout, emitPageView, emitMutation, flushNow };
}

export const telemetry = {
  emit: (event_type: string, metadata?: Record<string, unknown>) =>
    enqueue(event_type, metadata),
  flushNow,
};
