/**
 * Lead creation: the region follows the selected account.
 *
 * Requested by the org on 2026-08-24. When a lead is captured against an
 * EXISTING account, that account already knows its region — making the user
 * re-state it invites a mismatch, and a lead filed in a different region from
 * its own account is an Iron Rule 4 problem rather than a cosmetic one: the two
 * become visible to different people, so the record reads as having gone
 * missing. The importer has always taken the same care in the other direction
 * (`_ensure_account` gives a new account the LEAD's region), and Opportunity
 * Quick Create already had this behaviour ("the opportunity's region is the
 * account's region"), so this makes Leads consistent with a settled design
 * rather than inventing one (CLAUDE.md rule 14).
 *
 * Asserted against the source: Leads.tsx is ~4,800 lines behind a modal that
 * needs a dozen endpoints mocked, and the property worth protecting is the
 * WIRING — that the account picker feeds the region field, and that it can only
 * ever set it. Two behaviours are pinned because each fails silently:
 *
 *   - never CLEARS. `opt?.regionId || p.regionId` means an account with no
 *     region leaves the existing value alone. A bare assignment would blank a
 *     required field the user had already filled and read as a bug.
 *   - only in the EXISTING-ACCOUNT branch. Rule 11 makes the two capture modes
 *     exclusive; a net-new-company lead has no account to inherit from.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, it, expect } from 'vitest';

const SOURCE = readFileSync(join(__dirname, 'Leads.tsx'), 'utf-8');

/** The create-modal's AccountPicker call, from its tag to its closing slash. */
function createModalAccountPicker(): string {
  // The create modal is the only AccountPicker wired to `newLead`.
  const at = SOURCE.indexOf('value={newLead.accountId}');
  expect(at).toBeGreaterThan(-1);
  const start = SOURCE.lastIndexOf('<AccountPicker', at);
  const end = SOURCE.indexOf('/>', at);
  expect(start).toBeGreaterThan(-1);
  expect(end).toBeGreaterThan(start);
  return SOURCE.slice(start, end);
}

describe('lead creation — region follows the account', () => {
  it('sets the region from the selected account', () => {
    const block = createModalAccountPicker();
    expect(block).toContain('regionId:');
    expect(block).toContain('opt?.regionId');
  });

  it('never clears an existing region when the account has none', () => {
    // The fallback is the whole safety property. Without it, picking an account
    // with no region blanks a required field nobody touched.
    const block = createModalAccountPicker();
    expect(block).toMatch(/regionId:\s*opt\?\.regionId\s*\|\|\s*p\.regionId/);
  });

  it('keeps clearing the primary contact, which does NOT survive the account', () => {
    // Pre-existing behaviour that had to be preserved through the edit: a
    // contact belongs to one account, so it cannot carry over. Region can,
    // contact cannot — the difference is the point.
    const block = createModalAccountPicker();
    expect(block).toContain("primaryContactId: ''");
  });

  it('keeps the region picker label truthful without a second fetch', () => {
    // The option's hint IS the region name, so the visible label tracks the id.
    // Opportunity Quick Create re-fetches the whole account for this; the
    // option now carries it.
    const block = createModalAccountPicker();
    expect(block).toContain('setSelectedRegionLabel(opt.hint)');
  });

  it('leaves the region field editable rather than locking it', () => {
    // A default, not a lock: the RegionPicker keeps its own onChange, so a user
    // can still override what the account implied.
    expect(SOURCE).toMatch(/<RegionPicker[\s\S]{0,400}value=\{newLead\.regionId\}/);
    expect(SOURCE).toMatch(/value=\{newLead\.regionId\}[\s\S]{0,400}onChange=/);
  });
});

// ─── The inline EDIT panel (org, 2026-08-25) ────────────────────────────────
// Added after the create form, on request. This surface is materially different
// and the tests reflect that: it PATCHES on select with no Save to review, so
// the region moves immediately on a live record -- and moving a lead between
// regions changes who can see it (Iron Rule 4).

/** The inline-edit AccountPicker call — the one wired to `patchLeadField`. */
function inlineEditAccountPicker(): string {
  const at = SOURCE.indexOf("value={selected.accountId ?? ''}");
  expect(at).toBeGreaterThan(-1);
  const start = SOURCE.lastIndexOf('<AccountPicker', at);
  const end = SOURCE.indexOf('onAddNew=', at);
  return SOURCE.slice(start, end);
}

describe('lead edit — region follows the account', () => {
  it('sends the region in the SAME patch as the account', () => {
    // Not a follow-up request. Two patches would leave a window where the lead
    // sits in the old region under the new account, and would write two audit
    // rows for one user action.
    const block = inlineEditAccountPicker();
    expect(block).toContain('account_id:');
    expect(block).toContain('region_id: opt.regionId');
    expect(block).toMatch(/patchLeadField\(\{[\s\S]*region_id/);
  });

  it('omits region entirely when the account has none', () => {
    // Same never-clear rule as create, expressed differently: a PATCH must not
    // send `region_id: null` and blank a required column on a live record. The
    // key is spread in conditionally so it is simply absent.
    const block = inlineEditAccountPicker();
    expect(block).toMatch(/\.\.\.\(opt\?\.regionId \? \{ region_id: opt\.regionId \} : \{\}\)/);
  });

  it('tells the user the region moved, and what that means', () => {
    // The change is immediate and consequential, so it is announced rather
    // than done quietly. Only when the region ACTUALLY changed.
    const block = inlineEditAccountPicker();
    expect(block).toMatch(/const moved = [\s\S]*opt\.regionId !== \(selected\.regionId/);
    expect(block).toContain('toast.info');
    expect(block).toContain('who can see this lead');
  });

  it('only announces after the patch SUCCEEDED', () => {
    // patchLeadField toasts its own failures and resolves either way, so an
    // ungated .then() would report a region move that never happened.
    const block = inlineEditAccountPicker();
    expect(block).toMatch(/\.then\(\(ok\) => \{[\s\S]*if \(ok && moved\)/);
    // And the helper has to actually report it.
    expect(SOURCE).toContain('Promise<boolean>');
    expect(SOURCE).toMatch(/toast\.success\('Lead updated'\);[\s\S]{0,40}return true;/);
    expect(SOURCE).toMatch(/formatApiError\(err, 'Update failed'\)\);[\s\S]{0,40}return false;/);
  });

  it('still clears the primary contact on the edit surface too', () => {
    const block = inlineEditAccountPicker();
    expect(block).toContain('primary_contact_id: null');
  });
});
