/**
 * The Accounts page crashed with "Objects are not valid as a React child
 * (found: object with keys {revenue, employee_count, domain, country,
 * headquarters})".
 *
 * Cause: enrichment output is free-form JSON from a language model. `notes` is
 * DECLARED `string` and arrived as an object — the model nested its research
 * under it. TypeScript describes the shape we asked for; nothing enforced the
 * shape we got, and one unexpected object took down the whole page.
 *
 * These pin the coercion. The bar is deliberately "render it plainly", not
 * "drop it": the agent put real research in those objects, and silently
 * swallowing them to avoid a crash would discard the thing this panel exists
 * to show.
 */
import { describe, expect, it } from 'vitest';

import type { Contact } from '@/lib/types';

import { asText, matchExistingContact, nameTokens } from './AccountIntelligencePanel';

describe('asText — model output is a hope, not a contract', () => {
  it('passes strings through untouched', () => {
    expect(asText('Healthcare')).toBe('Healthcare');
  });

  it('renders numbers and booleans', () => {
    expect(asText(4200)).toBe('4200');
    expect(asText(false)).toBe('false');
  });

  it('treats null and undefined as empty, not as "null"', () => {
    // A literal "null" on screen is worse than a blank — it looks like data.
    expect(asText(null)).toBe('');
    expect(asText(undefined)).toBe('');
  });

  it('renders the object that caused the crash, rather than throwing', () => {
    const crasher = {
      revenue: '$8.7M',
      employee_count: 69,
      domain: 'example.com',
      country: 'SA',
      headquarters: 'Riyadh',
    };
    const out = asText(crasher);
    expect(out).toContain('revenue: $8.7M');
    expect(out).toContain('employee count: 69');
    expect(out).toContain('headquarters: Riyadh');
  });

  it('keeps the research instead of collapsing to [object Object]', () => {
    // The failure mode a naive String() fix would have shipped.
    expect(asText({ a: 1 })).not.toContain('[object Object]');
  });

  it('drops empty members so a half-filled object does not read as noise', () => {
    expect(asText({ name: 'Jane', title: null, dept: '' })).toBe('name: Jane');
  });

  it('handles nesting, which is how the model actually returns notes', () => {
    expect(asText({ outer: { inner: 'value' } })).toContain('inner: value');
  });

  it('joins arrays rather than rendering them as a comma-mash', () => {
    expect(asText(['a', 'b'])).toBe('a, b');
  });
});

/**
 * The "Already a contact" rule.
 *
 * The two failure modes are NOT symmetric, and these tests exist to keep the
 * asymmetry:
 *   - a missed match shows "Add" for someone already in the StaffMind. The user gets a
 *     duplicate they can SEE and merge.
 *   - a wrong match shows "Contact" for someone who is not one. The only
 *     affordance for adding them disappears, and nothing on screen says why.
 * So every ambiguous case must resolve toward Add (null), never toward a claim.
 */
const contact = (name: string): Contact => ({ id: name, name } as Contact);

describe('nameTokens', () => {
  it('folds case, accents and punctuation so the same name compares equal', () => {
    expect(nameTokens("José O'Brien-Smith")).toEqual(['jose', 'o', 'brien', 'smith']);
  });

  it('drops honorifics and suffixes, which are decoration and not identity', () => {
    expect(nameTokens('Dr. Jane Roe PhD')).toEqual(['jane', 'roe']);
    expect(nameTokens('Robert Downey Jr.')).toEqual(['robert', 'downey']);
  });
});

describe('matchExistingContact — matches', () => {
  it('matches the same name written differently', () => {
    expect(matchExistingContact('  jane   ROE ', [contact('Jane Roe')])?.name).toBe('Jane Roe');
  });

  it('matches through an honorific the web page added', () => {
    expect(matchExistingContact('Dr. Jane Roe', [contact('Jane Roe')])?.name).toBe('Jane Roe');
  });

  it('tolerates a middle name on either side', () => {
    expect(matchExistingContact('Mary Jane Watson', [contact('Mary Watson')])?.name).toBe('Mary Watson');
    expect(matchExistingContact('Mary Watson', [contact('Mary Jane Watson')])?.name).toBe('Mary Jane Watson');
  });

  it('picks the matching contact out of a list', () => {
    const found = matchExistingContact('Priya Nair', [
      contact('Alan Turing'), contact('Priya Nair'), contact('Grace Hopper'),
    ]);
    expect(found?.name).toBe('Priya Nair');
  });
});

describe('matchExistingContact — refuses to claim a match', () => {
  it('never matches on a first name alone', () => {
    // "David" is not evidence that this is the David we already know.
    expect(matchExistingContact('David', [contact('David Kim')])).toBeNull();
    expect(matchExistingContact('David Kim', [contact('David')])).toBeNull();
  });

  it('never matches one mononym against another, even character-for-character', () => {
    // Both sides say "David" and nothing else. The strings are equal; the PEOPLE
    // are not established as equal, and this is the case the >=2-token rule
    // exists for — a first-name-only research hit must not consume the Add.
    expect(matchExistingContact('David', [contact('David')])).toBeNull();
  });

  it('does not match initial+surname against itself either', () => {
    // "J. Smith" both sides is still not a person we can identify: it is
    // equally Jane and John. Deliberate, not an oversight — the cost is one
    // visible duplicate, not a hidden missing action.
    expect(matchExistingContact('J. Smith', [contact('J. Smith')])).toBeNull();
  });

  it('does not let an initial stand in for a name', () => {
    // "J. Smith" is equally not "Jane Smith", so it cannot be "John Smith".
    expect(matchExistingContact('J. Smith', [contact('John Smith')])).toBeNull();
  });

  it('does not guess nicknames', () => {
    expect(matchExistingContact('Bob Smith', [contact('Robert Smith')])).toBeNull();
  });

  it('does not match on a shared surname', () => {
    expect(matchExistingContact('Anna Roe', [contact('Jane Roe')])).toBeNull();
  });

  it('does not match on a shared first name', () => {
    expect(matchExistingContact('Jane Doe', [contact('Jane Roe')])).toBeNull();
  });

  it('claims nothing when the contact list is absent or empty', () => {
    // Contacts still loading, or the fetch failed: the panel must show Add.
    expect(matchExistingContact('Jane Roe', undefined)).toBeNull();
    expect(matchExistingContact('Jane Roe', [])).toBeNull();
  });

  it('claims nothing for an empty or junk researched name', () => {
    expect(matchExistingContact('', [contact('Jane Roe')])).toBeNull();
    expect(matchExistingContact('Dr.', [contact('Jane Roe')])).toBeNull();
  });

  it('ignores a contact row with no usable name instead of matching it', () => {
    expect(matchExistingContact('Jane Roe', [contact(''), contact('Jane Roe')])?.name).toBe('Jane Roe');
  });
});
