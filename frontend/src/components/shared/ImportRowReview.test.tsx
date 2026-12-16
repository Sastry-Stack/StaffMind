/**
 * Which import rows offer which action.
 *
 * The rule that matters: a LEAD duplicate offers no Accept. Lead subjects are
 * unique org-wide (`LeadService._assert_subject_unique`), which is a harder rule
 * than "this looks like a duplicate" — accepting such a row never imported it,
 * it flipped straight to `failed` with "a lead named X already exists". So the
 * button is gone, not greyed out (org decision 2026-08-20: "accept is not
 * required for duplicate, remove that button, only reject is fine for now").
 *
 * Reject stays: "yes, we already have this — drop it" is a real decision.
 *
 * And the exception the rule needs: accounts / contacts / opportunities dedup by
 * SIMILARITY, so a near-match may genuinely be a different company and forcing
 * it in is a legitimate call. Removing Accept for them would take away the only
 * way to import a company whose name merely resembles one on file.
 */
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { BulkImportRow } from '@/lib/api/endpoints';

import { ImportRowReview, canAcceptRow, canRejectRow } from './ImportRowReview';

const row = (over: Partial<BulkImportRow> = {}): BulkImportRow => ({
  id: over.id ?? 'r1',
  row_number: 1,
  raw_data: { subject: 'Test 102', mql_status: 'approved' },
  status: 'duplicate',
  matched_entity_id: 'lead-1',
  dedup_similarity: 1,
  validation_error: null,
  committed_entity_id: null,
  ...over,
});

describe('canAcceptRow', () => {
  it('refuses a LEAD duplicate — accepting it could never import it', () => {
    expect(canAcceptRow(row({ status: 'duplicate' }), 'lead')).toBe(false);
  });

  it('allows a duplicate for entities that dedup by similarity', () => {
    for (const e of ['account', 'contact', 'opportunity'] as const) {
      expect(canAcceptRow(row({ status: 'duplicate' }), e)).toBe(true);
    }
  });

  it('still allows a lead row that is merely pending review', () => {
    // The refusal is about DUPLICATES, not about leads.
    expect(canAcceptRow(row({ status: 'pending_review' }), 'lead')).toBe(true);
  });

  it('offers nothing on a row that is already decided', () => {
    for (const status of ['committed', 'rejected', 'failed', 'accepted']) {
      expect(canAcceptRow(row({ status }), 'lead')).toBe(false);
      expect(canRejectRow(row({ status }))).toBe(false);
    }
  });

  it('always allows rejecting something still awaiting a decision', () => {
    expect(canRejectRow(row({ status: 'duplicate' }))).toBe(true);
    expect(canRejectRow(row({ status: 'pending_review' }))).toBe(true);
  });
});

describe('ImportRowReview', () => {
  it('renders Reject but NOT Accept for a lead duplicate', () => {
    render(
      <ImportRowReview rows={[row()]} entityType="lead" onReview={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Accept' })).toBeNull();
  });

  it('renders both for an account duplicate', () => {
    render(
      <ImportRowReview rows={[row()]} entityType="account" onReview={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'Accept' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument();
  });

  it('explains a skipped duplicate instead of only labelling it', () => {
    render(<ImportRowReview rows={[row()]} entityType="lead" onReview={vi.fn()} />);
    expect(screen.getByText(/subjects are unique across the org/i)).toBeInTheDocument();
  });

  it('shows the refusal reason on the row it belongs to', () => {
    const why = "Unrecognised MQL status: 'new'.";
    render(
      <ImportRowReview
        rows={[row({ status: 'rejected', validation_error: why })]}
        entityType="lead"
      />,
    );
    expect(screen.getByText(why)).toBeInTheDocument();
  });

  it('is read-only with no handler — no action column at all', () => {
    render(<ImportRowReview rows={[row()]} entityType="lead" />);
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByText('Actions')).toBeNull();
  });

  it('says so plainly when there is nothing held back', () => {
    render(<ImportRowReview rows={[]} entityType="lead" onReview={vi.fn()} />);
    expect(screen.getByText(/nothing to review/i)).toBeInTheDocument();
  });
});
