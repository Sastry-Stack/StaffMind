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
    expect(matchExistingContact('David', [contact('David Kim')])).toBeNull();
    expect(matchExistingContact('David Kim', [contact('David')])).toBeNull();
  });

  it('never matches one mononym against another, even character-for-character', () => {
    expect(matchExistingContact('David', [contact('David')])).toBeNull();
  });

  it('does not match initial+surname against itself either', () => {
    expect(matchExistingContact('J. Smith', [contact('J. Smith')])).toBeNull();
  });

  it('does not let an initial stand in for a name', () => {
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
