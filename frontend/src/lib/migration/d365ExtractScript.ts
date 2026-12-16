import { BRAND_NAME } from '@/lib/brand';
/**
 * Builds the browser-session extraction script for a Dynamics 365 org.
 *
 * WHY this exists: the OData connector needs an Azure app registration, which
 * many orgs cannot get quickly. But a person who can merely SEE the data in
 * Dynamics already holds a session that can read the Dataverse Web API. This
 * productises the manual extraction used for the first real migration
 * (2026-08-04): the user runs the generated script in their own D365 tab and
 * gets four CSVs shaped exactly for the importers in this app.
 *
 * Why generated-script-and-upload rather than the app fetching directly: our
 * origin is not the Dynamics origin, so a browser fetch from this app carries
 * no Dynamics session and Dataverse sends no CORS grant. The script must run
 * ON the Dynamics origin. That is a constraint, not a shortcut.
 *
 * The script is READ-ONLY — every call is a GET. It never writes to Dynamics.
 * All the mapping the importers expect happens here so an upload is never a
 * guess: D365 salesstage/statecode → our stage/status vocabulary, country
 * names → 2-letter codes, multi-address emails → their first address, and the
 * D365 GUID carried as source_record_id so a re-import can never duplicate.
 */

/** Country names Dynamics commonly stores, mapped to the 2-letter code the
 *  account importer expects. Unknown values are left blank rather than
 *  truncated — "United States" must not become "Un". */
const COUNTRY_MAP: Record<string, string> = {
  'united states': 'US', 'united states of america': 'US', usa: 'US', 'u.s.a.': 'US',
  india: 'IN', australia: 'AU', canada: 'CA', 'united kingdom': 'GB', uk: 'GB',
  singapore: 'SG', germany: 'DE', mexico: 'MX', france: 'FR', japan: 'JP',
  'new zealand': 'NZ', ireland: 'IE', netherlands: 'NL', spain: 'ES',
  switzerland: 'CH', sweden: 'SE', brazil: 'BR', 'south africa': 'ZA',
  'united arab emirates': 'AE', uae: 'AE', bahrain: 'BH', philippines: 'PH',
};

export const buildD365ExtractScript = (baseUrl: string): string => {
  const origin = (baseUrl || '').trim().replace(/\/+$/, '');
  return `/* ${BRAND_NAME} — Dynamics 365 extract (READ-ONLY: every call is a GET).
   Run this in a browser tab signed in to ${origin || 'your Dynamics org'}.
   It downloads 4 CSV files, ready to upload in Settings > D365 Migration.  */
(async () => {
  const COUNTRY = ${JSON.stringify(COUNTRY_MAP)};
  const H = { Accept: 'application/json', 'OData-MaxVersion': '4.0',
              'OData-Version': '4.0', Prefer: 'odata.maxpagesize=5000' };

  const all = async (query) => {
    let url = '/api/data/v9.2/' + query, rows = [];
    while (url) {
      const res = await fetch(url, { headers: H, credentials: 'same-origin' });
      const json = await res.json();
      if (json.error) throw new Error(query.split('?')[0] + ': ' + json.error.message);
      rows = rows.concat(json.value || []);
      url = json['@odata.nextLink'] ? json['@odata.nextLink'].replace(location.origin, '') : null;
      console.log(query.split('?')[0] + ': ' + rows.length + ' rows...');
    }
    return rows;
  };

  /* One valid address or blank — Dynamics allows "a@x.com, b@x.com", which the
     importer would otherwise refuse row by row. */
  const email = (raw) => {
    const first = String(raw || '').split(/[,;]/)[0].trim();
    return /^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$/.test(first) ? first : '';
  };
  const country = (raw) => COUNTRY[String(raw || '').trim().toLowerCase()] || '';

  /* OWNER. The 'ownerid' field is polymorphic (a user OR a team) and cannot be
     expanded directly, so we expand 'owninguser' — the single-valued link to
     systemuser. A team-owned record therefore has no owninguser and lands
     unassigned, which is honest: a StaffMind user is not a team.
     (No backticks in here: this whole script lives inside a TS template
     literal, and one would end the string.) */
  const ownerEmail = (r) => (r.owninguser && r.owninguser.internalemailaddress) || '';
  const ownerName = (r) => (r.owninguser && r.owninguser.fullname) || '';
  const cell = (v) => {
    if (v === null || v === undefined) return '';
    const s = String(v).replace(/\\r?\\n/g, ' ').trim();
    return /[",]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const csv = (header, rows) =>
    header.join(',') + '\\n' + rows.map((r) => r.map(cell).join(',')).join('\\n') + '\\n';

  const download = (name, text) => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
    a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
  };

  const STAGE = { 0: 'Qualify', 1: 'Develop', 2: 'Propose', 3: 'Close' };
  const STATE = { 0: 'Open', 1: 'Won', 2: 'Lost' };

  try {
    /* 1 — accounts */
    const accounts = await all('accounts?$select=accountid,name,websiteurl,address1_country,industrycode,createdon&$expand=owninguser($select=fullname,internalemailaddress)');
    download('d365-accounts.csv', csv(['name', 'domain', 'country', 'createdon', 'owner_email', 'owner_name'],
      accounts.map((a) => [a.name, a.websiteurl, country(a.address1_country), a.createdon,
        ownerEmail(a), ownerName(a)])));

    /* 2 — contacts (parent account name drives the account link) */
    const contacts = await all('contacts?$select=contactid,firstname,lastname,emailaddress1,telephone1,jobtitle,createdon&$expand=parentcustomerid_account($select=name),owninguser($select=fullname,internalemailaddress)');
    download('d365-contacts.csv', csv(
      ['first_name', 'last_name', 'email', 'phone', 'title', 'account', 'createdon',
       'owner_email', 'owner_name'],
      contacts.map((c) => [c.firstname, c.lastname, email(c.emailaddress1), c.telephone1,
        c.jobtitle, c.parentcustomerid_account ? c.parentcustomerid_account.name : '',
        c.createdon, ownerEmail(c), ownerName(c)])));

    /* 3 — OPEN leads only: qualified leads arrive as opportunities below and
           disqualified ones are closed history. */
    const leads = await all('leads?$select=leadid,subject,firstname,lastname,companyname,emailaddress1,telephone1,jobtitle,createdon,budgetamount&$expand=owninguser($select=fullname,internalemailaddress),transactioncurrencyid($select=isocurrencycode)&$filter=statecode eq 0');
    download('d365-leads.csv', csv(
      ['subject', 'first_name', 'last_name', 'company', 'email', 'phone', 'title',
       'source_record_id', 'createdon', 'owner_email', 'owner_name',
       'estimated_value', 'currency'],
      leads.map((l) => [l.subject, l.firstname, l.lastname, l.companyname,
        email(l.emailaddress1), l.telephone1, l.jobtitle, l.leadid, l.createdon,
        ownerEmail(l), ownerName(l),
        /* D365 calls this BUDGET on a lead; our field is estimated_value. */
        l.budgetamount,
        l.transactioncurrencyid ? l.transactioncurrencyid.isocurrencycode : ''])));

    /* 4 — opportunities, with historical stage/outcome preserved */
    const opps = await all('opportunities?$select=opportunityid,name,estimatedvalue,closeprobability,estimatedclosedate,actualclosedate,statecode,salesstage,createdon&$expand=parentaccountid($select=name),transactioncurrencyid($select=isocurrencycode),owninguser($select=fullname,internalemailaddress)');
    download('d365-opportunities.csv', csv(
      ['name', 'account', 'amount', 'currency', 'stage', 'status', 'probability',
       'close_date', 'source_record_id', 'createdon', 'owner_email', 'owner_name'],
      opps.map((o) => [o.name,
        o.parentaccountid ? o.parentaccountid.name : '',
        o.estimatedvalue,
        o.transactioncurrencyid ? o.transactioncurrencyid.isocurrencycode : 'USD',
        o.salesstage === null || o.salesstage === undefined ? '' : (STAGE[o.salesstage] || ''),
        STATE[o.statecode] || '',
        o.closeprobability,
        String(o.actualclosedate || o.estimatedclosedate || '').slice(0, 10),
        o.opportunityid, o.createdon, ownerEmail(o), ownerName(o)])));

    console.log('%cDone — 4 CSVs downloaded. Upload them in Settings > D365 Migration, in this order: accounts, contacts, leads, opportunities.',
      'color:#2E7D32;font-weight:bold');
    console.log('Counts — accounts: ' + accounts.length + ', contacts: ' + contacts.length +
      ', open leads: ' + leads.length + ', opportunities: ' + opps.length);
  } catch (err) {
    console.error('Extract failed:', err && err.message ? err.message : err);
    console.error('If this says the user has not been assigned any roles, ask a Dynamics admin for a read-capable security role — nothing here can work around that.');
  }
})();`;
};
