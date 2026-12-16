/**
 * V&R §3.2 SC #10 — adoption telemetry emitter.
 *
 * `useTelemetry()` returns a small API the app can call to enqueue
 * events. Events are buffered in memory and flushed:
 *   - every 30 seconds while the page is open
 *   - immediately when the buffer reaches 50 events
 *   - on `visibilitychange` hidden (best-effort, before tab close)
 *   - on unmount of the hook (React strict-mode safe — flush is
 *     idempotent thanks to the empty-buffer guard)
 *
 * The hook is intentionally fire-and-forget: a telemetry POST failure
 * MUST NOT impact the user's experience, so we swallow errors and
 * drop the failing batch. The backend treats each event as best-effort
 * (per `AdoptionTelemetryService.record`).
 *
 * Event types follow the convention in the V&R spec:
 *   auth.login        — caller passes from AuthContext after login
 *   auth.logout       — caller passes from AuthContext before logout
 *   page.{route}      — emitted by a router listener (see usePageView)
 *   mutation.{name}   — emitted on mutation success
 */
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

// Module-level buffer so multiple hook instances share one queue. This
// matters for SPAs where the hook may be mounted on several routes.
const buffer: RawEvent[] = [];
let flushInFlight = false;

const flushNow = async () => {
  if (flushInFlight) return;
  if (buffer.length === 0) return;
  flushInFlight = true;
  // Take a snapshot, clear the live buffer so new events don't get
  // duplicated if the POST is slow.
  const batch = buffer.splice(0, buffer.length);
  try {
    await api.post(
      '/telemetry/event',
      { events: batch },
      { timeout: POST_TIMEOUT_MS },
    );
  } catch {
    // Drop on failure. We intentionally do NOT re-enqueue: a backend
    // outage shouldn't cause unbounded growth, and adoption telemetry
    // is sampling-grade — losing one batch is acceptable.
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
    // Fire and forget — do not await.
    void flushNow();
  }
};

/**
 * Hook the app mounts once (e.g. inside AuthProvider or the root layout).
 * Returns an object with helpers for emitting events. The interval +
 * unmount flush are installed automatically.
 */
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
      // Final flush on unmount. Don't block teardown.
      void flushNow();
    };
  }, []);

  const emit = useCallback((event_type: string, metadata?: Record<string, unknown>) => {
    enqueue(event_type, metadata);
  }, []);

  const emitLogin = useCallback(() => enqueue('auth.login'), []);
  const emitLogout = useCallback(() => {
    enqueue('auth.logout');
    // Logout is the one case we want to flush synchronously to maximise
    // delivery before the session token disappears.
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

/** Module-level helpers so non-component code (e.g. AuthContext callbacks)
 *  can emit without instantiating the hook. */
export const telemetry = {
  emit: (event_type: string, metadata?: Record<string, unknown>) =>
    enqueue(event_type, metadata),
  flushNow,
};
