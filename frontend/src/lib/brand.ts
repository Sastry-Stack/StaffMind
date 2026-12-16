/**
 * The product's name, in ONE place.
 *
 * WHY THIS EXISTS. Before the 2026-09 rebrand the brand string was copy-pasted,
 * and the browser tab alone was hardcoded twice — `useDocumentTitle.ts` (5
 * pages) and `AppLayout.tsx` (the other 24). Editing one and missing the other
 * is exactly how the PREVIOUS rename half-landed: "StaffMind" was still on the
 * Contacts page and in the email-integration dialog eighteen months later,
 * shipping to users, while every other surface said "StaffMind".
 *
 * So the rule is the same one the backend already follows for email
 * (`src/notifications/templates.py` → `BRAND_NAME`) and the same one CLAUDE.md
 * rule 12 states generally: one canonical definition, consumed everywhere.
 * A second copy of this string is a defect, not a convenience.
 *
 * NOT IN HERE, deliberately:
 *   - "Pinacca Inc." — the COMPANY that makes this product. It appears in the
 *     Landing footer and the index.html author tag and does NOT move when the
 *     product is renamed. Of 172 "Pinacca" occurrences in this repo, only ~21
 *     were ever the product.
 *   - "Ask StaffMind" — the assistant's own sub-brand, which the org kept.
 */

/** The product name. Use this, never a literal. */
export const BRAND_NAME = 'StaffMind';

/** The company that makes it. Separate on purpose — see above. */
export const VENDOR_NAME = 'Pinacca Inc.';

/**
 * Browser tab title for a page.
 *
 * `documentTitle()` with no argument is the bare product name, which is what a
 * route with no label should show.
 */
export const documentTitle = (pageName?: string): string =>
  pageName ? `${BRAND_NAME} — ${pageName}` : BRAND_NAME;
