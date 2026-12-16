/**
 * Shared auth-form validation helpers.
 *
 * WHAT CHANGED
 * ------------
 * This file used to enforce a DOMAIN: only `@pinacca.com` addresses could
 * sign in, register or reset, with `SAGE_DOMAIN` hard-coded here and the rule
 * mirrored in LoginModal's placeholders and labels.
 *
 * That has to go, and not as tidy-up: leaving it would break a second tenant
 * outright. An `@appstekcorp.com` user could not SUBMIT the form — the client
 * refused before a request ever left the browser, so no amount of server-side
 * work would have helped. The error even named the permitted domain, telling
 * anyone who tried whose product this is.
 *
 * WHAT THE CLIENT MAY STILL KNOW
 * ------------------------------
 * Shape, and only shape. Whether a domain is permitted depends on which
 * organization owns it — a fact that lives in `org_email_domains` and is
 * resolved server-side in the request path. The browser cannot know it and
 * must not pretend to.
 *
 * A rejected domain therefore comes back from the SERVER, through the existing
 * `useFieldGuard` + `formatApiError` path, with a message that deliberately
 * reveals nothing about which organizations exist (IAM-14).
 */

/** True when the email is syntactically plausible. Shape only — no domain rule. */
export const isValidEmailShape = (email: string): boolean => {
  const e = email.trim().toLowerCase();
  // Loose by design. The server is the source of truth for whether the address
  // belongs to a known organization and whether the account exists; the only
  // job here is to catch a typo before a round trip.
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e);
};

/**
 * Real-time validation message for an email field. Returns:
 *   null    — empty (don't nag before they type) OR plausible
 *   string  — a user-friendly reason it isn't an address yet
 */
export const emailShapeError = (email: string): string | null => {
  const e = email.trim();
  if (e.length === 0) return null;
  if (!e.includes('@')) return 'Enter a full email address.';
  if (!isValidEmailShape(e)) return 'That email doesn’t look quite right.';
  return null;
};

/** Convenience: the field is in a "good" state (non-empty and plausible). */
export const isEmailComplete = (email: string): boolean =>
  email.trim().length > 0 && isValidEmailShape(email);
