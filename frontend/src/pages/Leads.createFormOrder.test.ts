import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

function at(marker: string): number {
  const start = SOURCE.indexOf('>Subject *<');
  const end = SOURCE.indexOf('Create lead', start);
  expect(start).toBeGreaterThan(-1);
  expect(end).toBeGreaterThan(start);
  const found = SOURCE.indexOf(marker, start);
  expect(found, `not found in the create modal: ${marker}`).toBeGreaterThan(-1);
  expect(found, `found outside the create modal: ${marker}`).toBeLessThan(end);
  return found;
}

describe('new-lead form field order', () => {
  it('puts Region directly after the account, not below Source Channel', () => {
    expect(at('value={newLead.accountId}')).toBeLessThan(at('>Region *<'));
    expect(at('>Region *<')).toBeLessThan(at('>Source Channel *<'));
  });

  it('puts Notes last — after qualification, just before the buttons', () => {
    const notes = at('>Notes / the ask *<');
    expect(at('>Source Channel *<')).toBeLessThan(notes);
    expect(at('Est. Value (optional)')).toBeLessThan(notes);
    expect(at('Qualification (optional)')).toBeLessThan(notes);
  });

  it('keeps the whole order in one chain', () => {
    const order = ['>Subject *<', 'Who is this lead for? *',
                   'value={newLead.accountId}', '>Region *<',
                   '>Source Channel *<', 'Est. Value (optional)',
                   'Qualification (optional)', '>Notes / the ask *<'];
    const positions = order.map(at);
    expect(positions).toEqual([...positions].sort((a, b) => a - b));
  });
});

describe('Notes / the ask is required', () => {
  it('is labelled required', () => {
    expect(SOURCE).toContain('>Notes / the ask *<');
    expect(SOURCE).not.toContain('Notes / the ask (optional)');
  });

  it('blocks submit at the FIELD, not with a bare toast', () => {
    expect(SOURCE).toMatch(/createGuard\.block\('description',/);
    expect(SOURCE).toContain("createGuard.mark('description')");
    expect(SOURCE).toContain('field="description"');
  });

  it('does NOT disable the Create button while it is empty', () => {
    expect(SOURCE).not.toMatch(/disabled=\{[\s\S]{0,240}newLead\.description/);
  });

  it('is in the guard’s field union, or the block call is a type error', () => {
    expect(SOURCE).toMatch(/useFieldGuard<[^>]*'description'[^>]*>\(\)/);
  });
});

describe('validation order follows the visible order', () => {
  it('checks the account before the region, and notes last', () => {
    const body = SOURCE.slice(SOURCE.indexOf('const handleCreateLead'));
    const account = body.indexOf("createGuard.block('account'");
    const region = body.indexOf("createGuard.block('region'");
    const description = body.indexOf("createGuard.block('description'");
    expect(account).toBeGreaterThan(-1);
    expect(region).toBeGreaterThan(account);
    expect(description).toBeGreaterThan(region);
  });
});

describe('the requirement is FORM-level only', () => {
  it('does not claim the server requires it', () => {
    expect(SOURCE).not.toMatch(/required by the server/i);
  });
});
