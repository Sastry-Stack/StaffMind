
export const REVIEWER_EDITABLE_INTENTS: ReadonlySet<string> = new Set([
  'intent.send_follow_up_email',
  'intent.send_proposal',
]);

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
