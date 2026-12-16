/**
 * RemoteBoundary's empty-state must be able to carry a primary action.
 *
 * Found live: a fresh org's first-ever visit to a list page (Leads,
 * Accounts, ...) hits the `empty` branch, which rendered ONLY a title,
 * message, and a Refresh button — no way to create the first record.
 * The underlying DS primitive (`EmptyState`) already supports an
 * `action` slot; RemoteBoundary's wrapper just never threaded it through.
 */
import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { RemoteBoundary } from "@/lib/api/RemoteBoundary";
import type { RemoteState } from "@/lib/api/useRemoteData";

const emptyState: RemoteState<string[]> = {
  status: "empty",
  retry: () => {},
};

describe("RemoteBoundary empty state", () => {
  it("renders a passed emptyAction alongside the empty message", () => {
    render(
      <RemoteBoundary
        state={emptyState}
        emptyTitle="No leads yet"
        emptyMessage="No leads in the system."
        emptyAction={<button>+ New Lead</button>}
      >
        {() => <div>never rendered</div>}
      </RemoteBoundary>,
    );
    expect(screen.getByText("No leads yet")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ New Lead" })).toBeInTheDocument();
  });

  it("falls back to the Refresh retry button when no emptyAction is given", () => {
    render(
      <RemoteBoundary state={emptyState} emptyTitle="No data" emptyMessage="Nothing here.">
        {() => <div>never rendered</div>}
      </RemoteBoundary>,
    );
    expect(screen.getByRole("button", { name: /refresh/i })).toBeInTheDocument();
  });
});
