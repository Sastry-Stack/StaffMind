
export const OPPORTUNITY_NAME_MAX = 255;

export const opportunityNameFromLead = (subject: string): string =>
  subject.trim().slice(0, OPPORTUNITY_NAME_MAX);
