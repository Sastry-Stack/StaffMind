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
    expect(isFollowUpEmailIntent(PROPOSAL)).toBe(false);
    expect(isFollowUpEmailIntent(FOLLOW_UP)).toBe(true);
  });
});

describe('staged-edit visibility (WYSIWYS)', () => {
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
