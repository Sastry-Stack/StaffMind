/**
 * Regression tests for the 4-state classifier — closes DA finding #6.
 *
 * Two layers:
 *   1) Pure-function tests for defaultIsEmpty / defaultIsPartial — these are
 *      the heart of the classifier and need no react-query wiring.
 *   2) Integration tests via renderHook + QueryClientProvider, exercising the
 *      down / empty / ok / partial branches with synthetic fetchers.
 */
import { describe, it, expect } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import {
  defaultIsEmpty,
  defaultIsPartial,
  useRemoteData,
} from "@/lib/api/useRemoteData";
import { BackendDownError } from "@/lib/api/client";

// ─── Pure classifier tests ────────────────────────────────────────────────────

describe("defaultIsEmpty", () => {
  it("returns true for null / undefined / empty array / empty object", () => {
    expect(defaultIsEmpty(null)).toBe(true);
    expect(defaultIsEmpty(undefined)).toBe(true);
    expect(defaultIsEmpty([])).toBe(true);
    expect(defaultIsEmpty({})).toBe(true);
  });

  it("returns true for paginated envelopes with empty items/results/data", () => {
    expect(defaultIsEmpty({ items: [] })).toBe(true);
    expect(defaultIsEmpty({ results: [] })).toBe(true);
    expect(defaultIsEmpty({ data: [] })).toBe(true);
  });

  it("returns false for non-empty data", () => {
    expect(defaultIsEmpty([1, 2])).toBe(false);
    expect(defaultIsEmpty({ items: [{ id: 1 }] })).toBe(false);
    expect(defaultIsEmpty({ foo: "bar" })).toBe(false);
  });
});

describe("defaultIsPartial", () => {
  it("returns null for ok-looking payloads", () => {
    expect(defaultIsPartial({ items: [1] })).toBeNull();
    expect(defaultIsPartial(null)).toBeNull();
    expect(defaultIsPartial("string-payload")).toBeNull();
  });

  it("flags is_indicative / is_stale / is_partial / partial_reason", () => {
    expect(defaultIsPartial({ is_indicative: true })).toBe("indicative values");
    expect(defaultIsPartial({ is_stale: true })).toBe("stale data");
    expect(
      defaultIsPartial({ is_partial: true, partial_reason: "missing rows" }),
    ).toBe("missing rows");
    expect(defaultIsPartial({ partial_reason: "fx rate mock" })).toBe(
      "fx rate mock",
    );
  });
});

// ─── Integration tests via renderHook ────────────────────────────────────────

const wrap =
  () =>
  ({ children }: { children: ReactNode }) => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  };

describe("useRemoteData state machine", () => {
  it("classifies BackendDownError as 'down'", async () => {
    const fetcher = () =>
      Promise.reject(new BackendDownError("Network unreachable"));
    // retries: 0 — the hook's own retry (1 + exponential backoff) would
    // outlast waitFor's 1s window; the down-classification is what's under
    // test, not the backoff.
    const { result } = renderHook(
      () => useRemoteData(["test-down"], fetcher, { retries: 0 }),
      { wrapper: wrap() },
    );
    await waitFor(() => expect(result.current.status).toBe("down"));
    expect(result.current.status).toBe("down");
    if (result.current.status === "down") {
      expect(result.current.error.message).toBe("Network unreachable");
      expect(typeof result.current.retry).toBe("function");
    }
  });

  it("classifies an empty array response as 'empty'", async () => {
    const fetcher = async () => [] as unknown[];
    const { result } = renderHook(
      () => useRemoteData(["test-empty"], fetcher),
      { wrapper: wrap() },
    );
    await waitFor(() => expect(result.current.status).toBe("empty"));
    expect(result.current.status).toBe("empty");
  });

  it("classifies is_partial:true as 'partial' with the reason exposed", async () => {
    const fetcher = async () => ({
      is_partial: true,
      partial_reason: "fx mock",
      cumulative: "0",
    });
    const { result } = renderHook(
      () => useRemoteData(["test-partial"], fetcher),
      { wrapper: wrap() },
    );
    await waitFor(() => expect(result.current.status).toBe("partial"));
    if (result.current.status === "partial") {
      expect(result.current.reason).toBe("fx mock");
      expect(result.current.data).toMatchObject({ is_partial: true });
    }
  });

  it("classifies a non-empty payload as 'ok'", async () => {
    const fetcher = async () => ({ items: [{ id: 1 }] });
    const { result } = renderHook(() => useRemoteData(["test-ok"], fetcher), {
      wrapper: wrap(),
    });
    await waitFor(() => expect(result.current.status).toBe("ok"));
    if (result.current.status === "ok") {
      expect((result.current.data as { items: unknown[] }).items).toHaveLength(
        1,
      );
    }
  });
});
