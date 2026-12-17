import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const read = (p: string) => fs.readFileSync(path.resolve(__dirname, p), 'utf8');
const strip = (s: string) =>
  s.replace(/\/\*[\s\S]*?\*\//g, '')
   .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
   .replace(/^\s*\/\/.*$/gm, '');

const CARD = strip(read('./DealProposalsCard.tsx'));
const API = strip(read('../../lib/api/endpoints.ts'));
const APPROVALS = strip(read('../../pages/Approvals.tsx'));

describe('the draft dialog authors both artefacts', () => {
  it('gives the covering email its own subject and body fields', () => {
    expect(CARD).toMatch(/data-testid="proposal-email-subject"/);
    expect(CARD).toMatch(/data-testid="proposal-email-body"/);
  });

  it('labels each artefact so they cannot be mistaken for one thing', () => {
    expect(CARD).toContain('Proposal document');
    expect(CARD).toContain('Covering email');
  });

  it('sends the email fields separately from the document', () => {
    expect(CARD).toMatch(/email_subject:/);
    expect(CARD).toMatch(/email_body:/);
  });

  it('loads both when editing an existing draft', () => {
    expect(CARD).toMatch(/setEmailSubject\(q\.email_subject/);
    expect(CARD).toMatch(/setEmailBody\(q\.email_body/);
  });
});

describe('the attachment is a choice, and it defaults to attaching', () => {
  it('defaults the checkbox to ticked', () => {
    expect(CARD).toMatch(/useState\(true\)/);
    expect(CARD).toMatch(/data-testid="attach-document"/);
  });

  it('carries the choice on the send', () => {
    expect(CARD).toMatch(/attach_document: attachDocument/);
  });

  it('is offered by the API client as optional, so existing callers attach', () => {
    expect(API).toMatch(/attach_document\?: boolean/);
  });
});

describe('the document can be previewed before anyone approves it', () => {
  it('fetches the PDF through the authenticated client, not a bare link', () => {
    expect(API).toMatch(/document: \(quote_id: string\) =>/);
    expect(API).toMatch(/responseType: 'blob'/);
    expect(CARD).toMatch(/QuotesApi\.document\(/);
  });

  it('opens the preview rather than downloading it', () => {
    expect(CARD).toMatch(/openBlobResponse/);
    expect(CARD).not.toMatch(/saveBlobResponse/);
  });

  it('surfaces a blocked popup instead of appearing to do nothing', () => {
    expect(CARD).toMatch(/blocked the preview window/);
  });
});

describe('the approval card shows text, never machine output', () => {
  it('renders a section dict as readable prose, not JSON', () => {
    expect(APPROVALS).toMatch(/DOC_SECTION_LABELS/);
    expect(APPROVALS).toMatch(/typeof v === 'boolean'/);
  });

  it('labels the two new payload fields', () => {
    expect(APPROVALS).toMatch(/document_sections: 'Proposal document'/);
    expect(APPROVALS).toMatch(/attach_document: 'Attach document'/);
  });
});


describe('authorship is per artefact, not a mode you are locked into', () => {
  it('offers "Draft with AI" on each block, not one all-or-nothing button', () => {
    expect(CARD).toMatch(/data-testid="draft-document-ai"/);
    expect(CARD).toMatch(/data-testid="draft-email-ai"/);
  });

  it('tells the server which artefact to draft', () => {
    expect(CARD).toMatch(/want_document: wantDoc/);
    expect(CARD).toMatch(/want_email: wantMail/);
  });

  it('only overwrites the artefact that was asked for', () => {
    expect(CARD).toMatch(/if \(wantDoc\) \{[\s\S]{0,200}setNarrative\(text\)/);
    expect(CARD).toMatch(/if \(wantDoc\) \{[\s\S]{0,200}setSections\(document_sections/);
    expect(CARD).toMatch(/if \(wantMail\) \{/);
  });

  it('tracks WHICH artefact is generating, so one spinner does not freeze both', () => {
    expect(CARD).toMatch(/useState<'document' \| 'email' \| 'both' \| null>/);
  });
});

describe('the two modes are a starting point', () => {
  it('offers both', () => {
    expect(CARD).toMatch(/data-testid=\{`proposal-mode-\$\{m\}`\}/);
    expect(CARD).toMatch(/\['ai', 'Draft with AI'/);
    expect(CARD).toMatch(/\['manual', 'Write it myself'/);
  });

  it('asks the AI branch what to generate before generating it', () => {
    expect(CARD).toMatch(/data-testid="want-document"/);
    expect(CARD).toMatch(/data-testid="generate-proposal"/);
  });
});

describe('View shows BOTH artefacts', () => {
  it('has an email tab and a document tab', () => {
    expect(CARD).toMatch(/data-testid=\{`view-tab-\$\{t\}`\}/);
    expect(CARD).toMatch(/\['email', 'Covering email'\]/);
    expect(CARD).toMatch(/\['document', 'Document'\]/);
  });

  it('states an honest absence for a proposal drafted before emails existed', () => {
    expect(CARD).toMatch(/No covering email was drafted/);
  });
});


describe('sending: which proposal, and what is in it', () => {
  it('asks WHICH draft only when there is a choice', () => {
    expect(CARD).toMatch(/if \(drafts\.length === 0\) \{ openDraft\(\); return; \}/);
    expect(CARD).toMatch(/if \(drafts\.length === 1\) \{ beginSend\(drafts\[0\]\); return; \}/);
    expect(CARD).toMatch(/setPickSend\(drafts\)/);
  });

  it('routes every send through one entry point', () => {
    expect(CARD).toMatch(/const beginSend = \(q: QuoteRow\) => \{/);
    expect(CARD).toMatch(/onClick=\{\(\) => beginSend\(q\)\}/);
    expect(CARD).not.toMatch(/setSendFor\(q\);\s*\}\}/);
  });

  it('previews BOTH artefacts before queueing a customer send', () => {
    expect(CARD).toMatch(/data-testid=\{`send-tab-\$\{t\}`\}/);
    expect(CARD).toMatch(/data-testid="send-preview-document"/);
    expect(CARD).toMatch(/data-testid="send-preview-pdf"/);
  });

  it('never puts a line clamp on the same element as a display utility', () => {
    expect(CARD).not.toMatch(/block line-clamp-/);
    expect(CARD).not.toMatch(/line-clamp-\d+ block/);
  });
});

