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
    expect(normalizeUrl('javascript:alert(1)')).toBe('https://javascript:alert(1)');
  });
});
