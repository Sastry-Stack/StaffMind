import { describe, it, expect } from 'vitest';
import {
  citationHref,
  citationLabel,
  toolLabel,
  evidenceCountLabel,
  traceModeLabel,
  citationDisplay,
  citationUrl,
} from './citations';

describe('a source page cited by its address', () => {
  it('is an http(s) link labelled Source, never an in-app route', () => {
    const url = 'https://northwind.example/news/1';
    expect(citationUrl(url)).toBe(url);
    expect(citationUrl('http://x.example/a')).toBe('http://x.example/a');
    expect(citationLabel(url)).toBe('Source');
    expect(citationHref(url)).toBeNull();
  });

  it('is never made of anything but http(s), nor of a kind:id cite', () => {
    expect(citationUrl('javascript:alert(1)')).toBeNull();
    expect(citationUrl('data:text/html,x')).toBeNull();
    expect(citationUrl('ftp://x.example/a')).toBeNull();
    expect(citationUrl('research_item:i1')).toBeNull();
    expect(citationLabel('research_item:i1')).toBe('News item · i1');
  });
});

describe('citationHref', () => {
  it('maps entity citations to their record routes', () => {
    expect(citationHref('opportunity:abc')).toBe('/deals/abc');
    expect(citationHref('worry:abc')).toBe('/deals/abc'); // worry id IS the opp id
    expect(citationHref('account:a1')).toBe('/accounts?account_id=a1');
    expect(citationHref('contact:c1')).toBe('/contacts?contact_id=c1');
    expect(citationHref('lead:l1')).toBe('/leads?lead_id=l1');
  });

  it('maps analytical citations to their surfaces', () => {
    expect(citationHref('review:2026')).toBe('/revenue-attainment');
    expect(citationHref('operations_review:x')).toBe('/mission-control');
    expect(citationHref('transcript:d4ff')).toBe('/activities');
    expect(citationHref('meeting:m1')).toBe('/activities');
    expect(citationHref('notification:n1')).toBe('/today');
    // An executed AI action — its record lives on Approvals.
    expect(citationHref('intent:i1')).toBe('/approvals');
  });

  it('returns null for unknown kinds or malformed cites (renders as a plain chip)', () => {
    expect(citationHref('mystery:z')).toBeNull();
    expect(citationHref('opportunity')).toBeNull(); // no id
    expect(citationHref('')).toBeNull();
  });
});

describe('citationLabel — the reader sees a thing, not an identifier', () => {
  it('names the kind and keeps a short id to tell two chips apart', () => {
    // "transcript:d4ff7214…" told a salesperson nothing about what it was.
    expect(citationLabel('transcript:d4ff7214-6518-478d-aaf3-003c85707926')).toBe('Meeting · d4ff7214');
    expect(citationLabel('opportunity:3f2a91c4-0000-0000-0000-000000000000')).toBe('Deal · 3f2a91c4');
    expect(citationLabel('account:9c1b2d3e-1111-2222-3333-444455556666')).toBe('Account · 9c1b2d3e');
  });

  it('reads a non-uuid id as words rather than truncating it', () => {
    expect(citationLabel('review:2026')).toBe('Revenue review · 2026');
    expect(citationLabel('pipeline:answer')).toBe('Pipeline · answer');
    expect(citationLabel('revenue_review:leadership_only')).toBe('Revenue review · leadership only');
  });

  it('degrades an unmapped kind to readable words, never to a raw key', () => {
    // A new tool shipping a new citation kind must not regress the UI to
    // internals while its label is being added.
    expect(citationLabel('mystery_source:abc')).toBe('Mystery source · abc');
  });

  it('names a breakdown as what it is, with no destination promised', () => {
    // A summary bucket is a number over a set. No page shows exactly that
    // set, so the chip reads as a breakdown and does not link — pointing
    // it at one member deal would be a link that lies.
    expect(citationLabel('group:opportunities.stage.closing')).toBe(
      'Breakdown · opportunities.stage.closing',
    );
    expect(citationHref('group:opportunities.stage.closing')).toBeNull();
  });

  it('handles a bare token with no kind', () => {
    expect(citationLabel('averylongtokenwithnocolonatall')).toBe('averylongtokenwi…');
  });
});

describe('toolLabel — the trace names the work, not the function', () => {
  it('translates every read tool', () => {
    expect(toolLabel('opportunity_lookup')).toBe('Deal search');
    expect(toolLabel('customer_workspace')).toBe('Customer overview');
    expect(toolLabel('pipeline_query')).toBe('Pipeline & forecast');
    expect(toolLabel('deal_assessment')).toBe('Deal risk analysis');
  });

  it('degrades an unmapped tool to words instead of its function name', () => {
    // A name no real tool uses. This example once borrowed the name a
    // real tool later took, and started asserting the opposite of its
    // point the moment that tool got a label.
    expect(toolLabel('some_future_tool')).toBe('Some future tool');
  });
});

describe('evidenceCountLabel — an outcome, not a row count', () => {
  it('says what was found', () => {
    expect(evidenceCountLabel(0)).toBe('nothing found');
    expect(evidenceCountLabel(1)).toBe('1 result');
    expect(evidenceCountLabel(12)).toBe('12 results');
  });

  it('never shows a negative or a NaN to a reader', () => {
    expect(evidenceCountLabel(-1)).toBe('nothing found');
    expect(evidenceCountLabel(Number.NaN)).toBe('nothing found');
  });
});

describe('traceModeLabel', () => {
  it('explains how the turn was answered', () => {
    expect(traceModeLabel('runtime')).toBe('Answered from your live data');
    expect(traceModeLabel('clarify')).toBe('Asked you to clarify');
    expect(traceModeLabel('degraded')).toBe('The AI service was unavailable');
  });
});

describe('citationDisplay — the record, by name', () => {
  const OPP = 'opportunity:3f2a91c4-0000-0000-0000-000000000000';

  it('shows the record name when the turn carried one', () => {
    expect(citationDisplay(OPP, 'Litware Logistics')).toBe('Litware Logistics');
  });

  it('falls back to the kind when there is no name', () => {
    // Engine evidence refs and synthetic sources carry no name — they must
    // still read as something, never as a bare identifier.
    expect(citationDisplay(OPP)).toBe('Deal · 3f2a91c4');
    expect(citationDisplay(OPP, '   ')).toBe('Deal · 3f2a91c4');
  });

  it('trims a long name to chip size', () => {
    const long = 'Wide World Importers Global Logistics Renewal FY26';
    expect(citationDisplay(OPP, long)).toBe('Wide World Importers Global Logi…');
  });
});
