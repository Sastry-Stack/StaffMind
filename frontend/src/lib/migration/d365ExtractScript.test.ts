import { describe, it, expect } from 'vitest';

import { buildD365ExtractScript } from './d365ExtractScript';

const script = buildD365ExtractScript('https://pinaccaprod.crm.dynamics.com/');

describe('buildD365ExtractScript', () => {
  it('is read-only — no write verb reaches Dynamics', () => {
    expect(script).not.toMatch(/method:\s*['"](POST|PATCH|PUT|DELETE)['"]/i);
    expect(script).toContain("credentials: 'same-origin'");
  });

  it('targets the org URL it was built for, trailing slash trimmed', () => {
    expect(script).toContain('https://pinaccaprod.crm.dynamics.com');
    expect(script).not.toContain('pinaccaprod.crm.dynamics.com/ ');
  });

  it('pulls all four entities with the fields the importers need', () => {
    expect(script).toMatch(/accounts\?\$select=accountid,name,websiteurl,address1_country/);
    expect(script).toMatch(/contacts\?\$select=contactid,firstname,lastname,emailaddress1/);
    expect(script).toMatch(/leads\?\$select=leadid,subject,firstname,lastname,companyname/);
    expect(script).toMatch(/opportunities\?\$select=opportunityid,name,estimatedvalue/);
    expect(script).toContain('$expand=parentcustomerid_account($select=name)');
    expect(script).toContain('parentaccountid($select=name)');
    expect(script).toContain('transactioncurrencyid($select=isocurrencycode)');
  });

  it('pulls OPEN leads only — qualified became opportunities, disqualified are history', () => {
    expect(script).toContain('$filter=statecode eq 0');
  });

  it('follows paging so a big org is not silently truncated', () => {
    expect(script).toContain("json['@odata.nextLink']");
    expect(script).toContain('odata.maxpagesize=5000');
  });

  it('maps D365 vocabularies to the ones the importer accepts', () => {
    expect(script).toContain("0: 'Qualify', 1: 'Develop', 2: 'Propose', 3: 'Close'");
    expect(script).toContain("0: 'Open', 1: 'Won', 2: 'Lost'");
  });

  it('emits CSV headers exactly as the importers parse them', () => {
    expect(script).toContain("['name', 'domain', 'country', 'createdon', 'owner_email', 'owner_name']");
    expect(script).toContain("'title', 'account', 'createdon',");
    expect(script).toContain("'source_record_id', 'createdon', 'owner_email', 'owner_name'");
    expect(script).toContain("'close_date', 'source_record_id', 'createdon', 'owner_email', 'owner_name'");
  });

  it('asks Dynamics for createdon on every entity, and writes it out', () => {
    for (const entity of ['accounts?$select', 'contacts?$select', 'leads?$select', 'opportunities?$select']) {
      const q = script.slice(script.indexOf(entity));
      expect(q.slice(0, q.indexOf("'"))).toContain('createdon');
    }
    expect(script).toContain('a.createdon');
    expect(script).toContain('c.createdon');
    expect(script).toContain('l.createdon');
    expect(script).toContain('o.createdon');
  });

  it('carries the D365 record id so a re-import can never duplicate', () => {
    expect(script).toContain('l.leadid');
    expect(script).toContain('o.opportunityid');
  });

  it('sanitises multi-address emails instead of shipping junk', () => {
    expect(script).toContain("split(/[,;]/)[0]");
  });

  it('maps country NAMES to 2-letter codes rather than truncating them', () => {
    expect(script).toContain('"united states":"US"');
    expect(script).toContain('COUNTRY[String(raw');
  });

  it('quotes CSV cells containing commas or quotes', () => {
    expect(script).toContain('replace(/"/g, \'""\')');
  });

  it('tells the user what to do when Dynamics refuses for lack of a role', () => {
    expect(script).toMatch(/has not been assigned any roles/);
  });

  it('carries the record OWNER, so imports do not stamp the importing admin', () => {
    expect(script).toContain('owninguser($select=fullname,internalemailaddress)');
    expect(script).toContain('internalemailaddress');
    expect(script).toContain('owner_email');
    expect(script).toContain('owner_name');
    for (const entity of ['accounts?$select', 'contacts?$select', 'leads?$select', 'opportunities?$select']) {
      const rest = script.slice(script.indexOf(entity));
      const call = rest.slice(0, rest.indexOf('download('));
      expect(call).toContain('owninguser');
    }
  });
});
