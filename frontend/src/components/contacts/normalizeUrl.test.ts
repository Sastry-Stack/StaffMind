/**
 * A typed URL must accept the form people actually use.
 *
 * The LinkedIn field was `type="url"`, so the browser refused to submit the
 * whole form on "linkedin.com/in/jane" — the thing that comes off a business
 * card — with a tooltip reading "Please enter a URL" over something that
 * plainly is one. Nobody types the scheme.
 *
 * The last test is the one that matters beyond convenience: the value is
 * rendered into an `href`, and a stored `javascript:` URL there is an XSS
 * vector. The rule is "prepend unless it ALREADY starts http(s)://" rather
 * than "unless it has a scheme", so such a value becomes inert instead of
 * executable — and nothing the person typed is silently discarded.
 */
import { describe, it, expect } from 'vitest';

import { normalizeUrl } from './contactFormShared';

describe('normalizeUrl', () => {
  it('adds the scheme people leave out', () => {
    expect(normalizeUrl('linkedin.com/in/jane')).toBe('https://linkedin.com/in/jane');
    expect(normalizeUrl('www.linkedin.com/in/jane')).toBe('https://www.linkedin.com/in/jane');
  });

  it('leaves a complete URL alone, either scheme, any casing', () => {
    expect(normalizeUrl('https://linkedin.com/in/jane')).toBe('https://linkedin.com/in/jane');
    expect(normalizeUrl('http://linkedin.com/in/jane')).toBe('http://linkedin.com/in/jane');
    expect(normalizeUrl('HTTPS://linkedin.com/in/jane')).toBe('HTTPS://linkedin.com/in/jane');
  });

  it('trims, and treats blank as absent rather than as a value', () => {
    expect(normalizeUrl('  linkedin.com/in/jane  ')).toBe('https://linkedin.com/in/jane');
    expect(normalizeUrl('   ')).toBeNull();
    expect(normalizeUrl('')).toBeNull();
    expect(normalizeUrl(null)).toBeNull();
    expect(normalizeUrl(undefined)).toBeNull();
  });

  it('does not produce https://// from a protocol-relative URL', () => {
    expect(normalizeUrl('//linkedin.com/in/jane')).toBe('https://linkedin.com/in/jane');
  });

  it('renders a hostile scheme inert instead of trusting or dropping it', () => {
    // Not executable as an href, and the text is still visible to whoever
    // looks at the record — a silent drop would hide that someone tried.
    expect(normalizeUrl('javascript:alert(1)')).toBe('https://javascript:alert(1)');
  });
});
