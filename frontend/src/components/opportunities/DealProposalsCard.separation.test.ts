/**
 * The proposal's document and its covering email are TWO artefacts, and the
 * UI has to treat them as two (UAT 2026-08-30).
 *
 * Before this, `submit_send` did `body = quote.narrative or subject` — one text
 * served as both the PDF body and the email body, and the send dialog collected
 * only a recipient. So there was nothing in this component to review as an
 * email, and no way to correct one without the other.
 *
 * Source-level, in the same spirit as `EntityGrid.savedViews.test.tsx` and
 * `tabs.contrast.test.tsx`: the behaviour these guard is a matter of which
 * fields exist and what is sent, and the live browser pass covers the rendering.
 */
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
    // The point of the change: correcting the email must not rewrite the
    // document. Sending one combined field would restore the old behaviour.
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
    // Attaching is the norm; unticking is the deliberate exception.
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
    // The API takes a Bearer token, not a cookie: a plain href would be an
    // unauthenticated request and a 401.
    expect(API).toMatch(/document: \(quote_id: string\) =>/);
    expect(API).toMatch(/responseType: 'blob'/);
    expect(CARD).toMatch(/QuotesApi\.document\(/);
  });

  it('opens the preview rather than downloading it', () => {
    // A reviewer wants to look at the document, not find it in Downloads and
    // then have to delete it.
    expect(CARD).toMatch(/openBlobResponse/);
    expect(CARD).not.toMatch(/saveBlobResponse/);
  });

  it('surfaces a blocked popup instead of appearing to do nothing', () => {
    expect(CARD).toMatch(/blocked the preview window/);
  });
});

describe('the approval card shows text, never machine output', () => {
  it('renders a section dict as readable prose, not JSON', () => {
    // `send_proposal` falls through to the generic payload rows, where
    // JSON.stringify would have shown the approver
    // `{"executive_summary":"This proposal sets…` — the same dev-output-on-
    // screen defect as a raw intent code.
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
    // A rep may want the document drafted while writing the covering note
    // themselves, or the reverse. Four combinations are legitimate; a single
    // mode toggle served two of them (rule 11 — enumerate every scenario).
    expect(CARD).toMatch(/data-testid="draft-document-ai"/);
    expect(CARD).toMatch(/data-testid="draft-email-ai"/);
  });

  it('tells the server which artefact to draft', () => {
    // Asking for one must not bill a model call for the other and discard it.
    expect(CARD).toMatch(/want_document: wantDoc/);
    expect(CARD).toMatch(/want_email: wantMail/);
  });

  it('only overwrites the artefact that was asked for', () => {
    // Both branches are guarded, so drafting the email never clobbers a
    // document the rep wrote (and vice versa). The document branch also
    // carries the SECTIONS — taking only the flat text is what discarded the
    // model's structure before it could be saved.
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
    // The ids are built from the loop variable (`proposal-mode-${m}`), so the
    // literal string is never in the source. Asserted on the template plus the
    // values it is fed — the rendered ids are covered by the browser pass.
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
    // It showed the document alone, so the covering email — what the customer
    // opens first — could not be reviewed from the review surface.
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
    // 0 drafts -> draft one (the stage said send because none was sent; if
    // none exists, drafting IS the next step). 1 -> straight to send, because
    // a picker holding one row is a step for its own sake. 2+ -> ask, because
    // a customer send cannot be recalled and picking the newest silently
    // made that decision for the rep.
    expect(CARD).toMatch(/if \(drafts\.length === 0\) \{ openDraft\(\); return; \}/);
    expect(CARD).toMatch(/if \(drafts\.length === 1\) \{ beginSend\(drafts\[0\]\); return; \}/);
    expect(CARD).toMatch(/setPickSend\(drafts\)/);
  });

  it('routes every send through one entry point', () => {
    // The picker and the card's own Send button must not drift on what they
    // reset (recipient, attach flag, preview tab, field guard).
    expect(CARD).toMatch(/const beginSend = \(q: QuoteRow\) => \{/);
    expect(CARD).toMatch(/onClick=\{\(\) => beginSend\(q\)\}/);
    expect(CARD).not.toMatch(/setSendFor\(q\);\s*\}\}/);
  });

  it('previews BOTH artefacts before queueing a customer send', () => {
    // The email was previewable here and the document was not, so a rep could
    // queue a send having never seen the attachment going with it.
    expect(CARD).toMatch(/data-testid=\{`send-tab-\$\{t\}`\}/);
    expect(CARD).toMatch(/data-testid="send-preview-document"/);
    expect(CARD).toMatch(/data-testid="send-preview-pdf"/);
  });

  it('never puts a line clamp on the same element as a display utility', () => {
    // `block` and `line-clamp-*` both set `display`, so the clamp silently
    // lost and the picker rendered whole documents. The picker uses `truncate`.
    expect(CARD).not.toMatch(/block line-clamp-/);
    expect(CARD).not.toMatch(/line-clamp-\d+ block/);
  });
});

