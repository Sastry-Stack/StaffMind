/**
 * What a lead becomes when it is promoted.
 *
 * Its own module rather than an export off the 4,000-line Leads page, so the
 * rule can be tested without dragging that page's whole module graph into a
 * test run.
 */

/** `opportunities.name` is VARCHAR(255); a lead subject may be 500. */
export const OPPORTUNITY_NAME_MAX = 255;

/**
 * The name a promoted lead's opportunity carries: the lead's own subject.
 *
 * No "Opportunity from …" prefix. It restated what the record already is — you
 * are looking at an opportunity — and pushed the identifying part, the
 * customer's own words, past the truncation point in every list, card and
 * email subject that renders this name. Provenance is not the name's job: the
 * deal already links back to its lead with a "From lead" badge.
 *
 * Both the Promote modal's preview line and the submitted payload call this,
 * so what the modal promises is exactly what it sends. Over-long subjects are
 * clipped rather than refused — the name is an editable label and the lead
 * keeps its full subject — and because the preview renders the same clipped
 * string, the user sees the result before committing to it.
 */
export const opportunityNameFromLead = (subject: string): string =>
  subject.trim().slice(0, OPPORTUNITY_NAME_MAX);
