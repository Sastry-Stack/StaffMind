/**
 * Pure predicates over an approval request's `request_type`.
 *
 * Extracted from Approvals.tsx so they can be tested without rendering the
 * page (which fetches half a dozen endpoints). No React, no I/O.
 *
 * These classify an intent, they do not authorise anything — the Action
 * Execution Engine is the authority on both counts and re-checks server-side.
 */

/** Intents whose HUMAN-TEXT fields a reviewer may amend before approving.
 *
 *  MUST mirror `_REVIEWER_EDITABLE` in `src/services/action_engine.py`, which
 *  whitelists the same `{subject, body_markdown}` pair for both entries and
 *  rejects any other field. This set therefore only decides whether the UI
 *  OFFERS the affordance — it can never widen what the server accepts.
 *
 *  History: the UI used to gate editing on "is this a follow-up email", so a
 *  follow-up could be reworded but a proposal could not — even though the
 *  engine already permitted it, and the proposal is the more consequential
 *  customer-visible send of the two. Adding an intent to the engine whitelist
 *  means adding it here too, or the capability stays invisible.
 */
export const REVIEWER_EDITABLE_INTENTS: ReadonlySet<string> = new Set([
  'intent.send_follow_up_email',
  'intent.send_proposal',
]);

/** Customer-visible sends: they reach the contact on approval, cannot be
 *  recalled, and the wording is the reviewer's to own. L1 forever (004 §6). */
export const CUSTOMER_SEND_INTENTS: ReadonlySet<string> = new Set([
  'intent.send_follow_up_email',
  'intent.send_proposal',
]);

export const isIntent = (requestType: string): boolean =>
  requestType.startsWith('intent.');

export const isFollowUpEmailIntent = (requestType: string): boolean =>
  requestType === 'intent.send_follow_up_email';

export const isReviewerEditableIntent = (requestType: string): boolean =>
  REVIEWER_EDITABLE_INTENTS.has(requestType);

export const isCustomerSendIntent = (requestType: string): boolean =>
  CUSTOMER_SEND_INTENTS.has(requestType);
