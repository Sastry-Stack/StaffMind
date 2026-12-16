/**
 * Approval-intent predicates — the editable/customer-send classification.
 *
 * Found live 2026-07-28: a pending `intent.send_proposal` approval card (a
 * USD 980,000 proposal to a university) offered no Edit affordance, while a
 * follow-up email did. The Action Execution Engine already permitted it —
 * `_REVIEWER_EDITABLE` in src/services/action_engine.py whitelists the same
 * {subject, body_markdown} pair for BOTH intents — so the restriction was
 * purely a frontend gate keyed on "is this a follow-up email".
 *
 * These tests pin the capability, not the intent name, so narrowing the gate
 * back to a single type fails here rather than silently removing the reviewer's
 * ability to fix the words on the more consequential of the two sends.
 */
import { describe, it, expect } from 'vitest';

import {
  REVIEWER_EDITABLE_INTENTS,
  CUSTOMER_SEND_INTENTS,
  isIntent,
  isFollowUpEmailIntent,
  isReviewerEditableIntent,
  isCustomerSendIntent,
} from './approvals';

const FOLLOW_UP = 'intent.send_follow_up_email';
const PROPOSAL = 'intent.send_proposal';

describe('reviewer-editable intents', () => {
  it('allows editing a PROPOSAL — the regression this guards', () => {
    expect(isReviewerEditableIntent(PROPOSAL)).toBe(true);
  });

  it('still allows editing a follow-up email', () => {
    expect(isReviewerEditableIntent(FOLLOW_UP)).toBe(true);
  });

  it('mirrors the engine whitelist exactly — no more, no less', () => {
    // Keep in lockstep with _REVIEWER_EDITABLE (action_engine.py). If the
    // engine gains an editable intent, this fails until the UI offers it.
    expect([...REVIEWER_EDITABLE_INTENTS].sort()).toEqual([FOLLOW_UP, PROPOSAL].sort());
  });

  it('does NOT offer editing on intents with no human-text fields', () => {
    for (const t of [
      'intent.create_task',
      'intent.record_meeting_summary',
      'intent.request_contract',
      'intent.apply_enrichment',
      'intent.link_meeting_to_deal',
    ]) {
      expect(isReviewerEditableIntent(t)).toBe(false);
    }
  });

  it('does not treat a plain business approval as editable', () => {
    expect(isReviewerEditableIntent('opportunity.downsize')).toBe(false);
  });
});

describe('customer-visible sends', () => {
  it('counts both the proposal and the follow-up email', () => {
    expect(isCustomerSendIntent(PROPOSAL)).toBe(true);
    expect(isCustomerSendIntent(FOLLOW_UP)).toBe(true);
    expect([...CUSTOMER_SEND_INTENTS].sort()).toEqual([FOLLOW_UP, PROPOSAL].sort());
  });

  it('excludes internal actions — those execute, they do not send', () => {
    expect(isCustomerSendIntent('intent.create_task')).toBe(false);
    expect(isCustomerSendIntent('intent.create_cs_handoff')).toBe(false);
  });
});

describe('intent vs business approval', () => {
  it('recognises engine intents by prefix', () => {
    expect(isIntent(PROPOSAL)).toBe(true);
    expect(isIntent('opportunity.downsize')).toBe(false);
  });

  it('keeps follow-up-email identity narrow — a proposal is not an email', () => {
    // The Mail icon and the "drafted by Scribe" header still key off this, so
    // it must NOT widen to cover proposals.
    expect(isFollowUpEmailIntent(PROPOSAL)).toBe(false);
    expect(isFollowUpEmailIntent(FOLLOW_UP)).toBe(true);
  });
});

/**
 * Regression: what the reviewer SEES must be what will send.
 *
 * Reported live 2026-07-28: after editing a proposal and clicking "Done
 * editing", the card still showed the agent's original text, so the edit
 * looked lost. It was staged and would have sent — the read view was built
 * from the raw payload instead of the staged draft. This models that view
 * so the substitution cannot regress.
 */
describe('staged-edit visibility (WYSIWYS)', () => {
  /** Mirrors how ApprovalCard derives its payload rows. */
  const rowsFor = (
    payload: Record<string, unknown>,
    draftSubject: string,
    draftBody: string,
  ) =>
    Object.entries({
      ...payload,
      ...(typeof payload.subject === 'string' ? { subject: draftSubject } : {}),
      ...(typeof payload.body_markdown === 'string' ? { body_markdown: draftBody } : {}),
    }).filter(([k]) => k !== 'intent_id');

  const PAYLOAD = {
    intent_id: 'i-1',
    subject: 'Proposal — USD 980,000',
    body_markdown: 'Original agent draft.',
    quote_id: 'q-1',
    opportunity_id: 'o-1',
  };

  it('shows the STAGED subject and body, not the original', () => {
    const rows = new Map(rowsFor(PAYLOAD, 'Reworded subject', 'My rewritten body.'));
    expect(rows.get('subject')).toBe('Reworded subject');
    expect(rows.get('body_markdown')).toBe('My rewritten body.');
  });

  it('leaves every non-editable field untouched — including the quote', () => {
    const rows = new Map(rowsFor(PAYLOAD, 'x', 'y'));
    expect(rows.get('quote_id')).toBe('q-1');
    expect(rows.get('opportunity_id')).toBe('o-1');
  });

  it('drops engine plumbing from the visible rows', () => {
    expect(rowsFor(PAYLOAD, 'x', 'y').map(([k]) => k)).not.toContain('intent_id');
  });

  it('does not invent a subject row on a payload that has none', () => {
    const rows = new Map(rowsFor({ intent_id: 'i', task_title: 'Call back' }, 'x', 'y'));
    expect(rows.has('subject')).toBe(false);
    expect(rows.get('task_title')).toBe('Call back');
  });
});
