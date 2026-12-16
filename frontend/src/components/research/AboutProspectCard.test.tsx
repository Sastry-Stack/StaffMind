import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import type { AboutProspect, BriefItem } from '@/lib/api/endpoints';

import { AboutProspectCard } from './AboutProspectCard';

const src = (title: string, published_at: string | null = '2026-10-29') => ({
  title, url: `https://northwind.test/${title.toLowerCase().replace(/\W+/g, '-')}`,
  quote: `${title}.`, published_at, service: 'exa',
});

const post = (id: string, headline: string, at: string): BriefItem => ({
  id, headline, summary: '', kind: 'post', tone: 'mixed', material: false,
  source: src(`Public post ${id}`, at), source_count: 1, company_confirmed: false,
  found_at: `${at}T09:00:00Z`, subject_name: null, confirmation_label: null,
});

const full: AboutProspect = {
  role: {
    value: 'Head of Operations', source: src('Northwind announcement'), run_id: 'run-p',
    role_since: { value: 'February 2025', source: src('Northwind announcement'), run_id: 'run-p' },
  },
  before_this: [
    { kind: 'career', title: 'Regional Operations Director', org: 'Fairway Supply Chain', from: '2018', to: '2025', source: src('Fairway release'), run_id: 'run-p' },
    { kind: 'education', title: 'BSc Logistics', org: 'University of Huddersfield', from: 2008, to: 2011, source: src('Event programme'), run_id: 'run-p' },
  ],
  talks_about: {
    chips: ['Telematics', 'Driver retention'],
    source: src('Event programme'),
    latest: post('i1', 'Routing when the order window is an hour', '2026-10-29'),
  },
  posts: [post('i2', 'On driver retention', '2026-10-24')],
  reason: {
    text: 'Two routing systems since the Celtic Chill Chain deal',
    likely: true,
    rests_on: ['fp-1'],
    rests_on_headlines: ['Northwind buys Celtic Chill Chain'],
  },
  in_common: { customers: [{ account_id: 'acc-9', name: 'Orinoco Foods' }] },
  contact_so_far: {
    count: 2,
    last: [{ id: 'a1', type: 'meeting', subject: 'Met at Retail Tech Week', occurred_at: '2026-10-29T15:00:00Z' }],
  },
};

const wrap = (prospect: AboutProspect, personRun: { status: string; note: string | null } | null = null) => render(
  <MemoryRouter>
    <AboutProspectCard
      kind="leads" recordId="l1" name="Marcus Webb" prospect={prospect}
      personRun={personRun ? { id: 'run-p', trigger: 'added', finished_at: null, ...personRun } : null}
    />
  </MemoryRouter>,
);

const rowLabels = () => Array.from(document.querySelectorAll('[data-prospect-row]')).map((r) => r.getAttribute('data-prospect-row'));

describe('AboutProspectCard', () => {
  it('lists the rows in the fixed order, each with its source', () => {
    wrap(full);
    expect(screen.getByText('About the prospect')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the lead' })).toHaveAttribute('href', '/leads?lead_id=l1');
    expect(rowLabels()).toEqual([
      'Role', 'Before this', 'Talks about', 'Recent posts',
      'Reason for the conversation', 'In common', 'Contact with us so far',
    ]);
    expect(screen.getByText(/Head of Operations/)).toBeInTheDocument();
    expect(screen.getByText(/since February 2025/)).toBeInTheDocument();
    expect(screen.getByText('2018 – 2025')).toBeInTheDocument();
    expect(screen.getByText('Regional Operations Director, Fairway Supply Chain')).toBeInTheDocument();
    expect(screen.getByText('Telematics')).toBeInTheDocument();
    expect(screen.getByText('On driver retention')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Orinoco Foods' })).toHaveAttribute('href', '/accounts?account_id=acc-9');
    expect(screen.getByText(/2 activities in our records/)).toBeInTheDocument();
    expect(document.querySelector('[data-run-id="run-p"]')).not.toBeNull();
  });

  it('marks the reason Likely and names what it rests on', () => {
    wrap(full);
    const row = document.querySelector('[data-prospect-row="Reason for the conversation"]') as HTMLElement;
    expect(within(row).getByText('Likely')).toBeInTheDocument();
    expect(within(row).getByText('Two routing systems since the Celtic Chill Chain deal')).toBeInTheDocument();
    expect(within(row).getByText('Rests on: Northwind buys Celtic Chill Chain')).toBeInTheDocument();
  });

  it('renders no row for a source that is not wired', () => {
    wrap({ role: full.role });
    expect(rowLabels()).toEqual(['Role']);
    // No LinkedIn row, placeholder or mention anywhere (the source is reserved, not wired).
    expect(screen.queryByText(/LinkedIn/i)).toBeNull();
    expect(screen.queryByText('Recent posts')).toBeNull();
    expect(screen.queryByText('In common')).toBeNull();
  });

  it('says what happened when nothing is known about the person', () => {
    wrap({}, { status: 'skipped', note: 'person research is off' });
    expect(rowLabels()).toEqual([]);
    expect(screen.getByText('Not looked for: person research is off.')).toBeInTheDocument();
  });

  it('says the check could not be completed when the person run failed', () => {
    wrap({}, { status: 'failed', note: 'Exa did not answer' });
    expect(screen.getByText('The check on this person could not be completed: Exa did not answer.')).toBeInTheDocument();
    expect(screen.queryByText(/Not looked for/)).toBeNull();
  });

  it('says the check could not be completed for a failed run with no note', () => {
    wrap({}, { status: 'failed', note: null });
    expect(screen.getByText('The check on this person could not be completed.')).toBeInTheDocument();
  });

  it('says the cap is reached when the person run was capped', () => {
    wrap({}, { status: 'capped', note: "This month's research budget is reached." });
    expect(screen.getByText('The research budget is reached, so this person was not looked up.')).toBeInTheDocument();
    expect(screen.queryByText(/Not looked for/)).toBeNull();
  });

  it('keeps the note of a run that ended early because no company is known', () => {
    wrap({}, { status: 'done', note: 'Not looked for: no company is known for this person.' });
    expect(screen.getByText('Not looked for: no company is known for this person.')).toBeInTheDocument();
  });

  it('says nothing was found once the person has been looked for', () => {
    wrap({}, { status: 'done', note: null });
    expect(screen.getByText('Nothing found about Marcus Webb in public, professional sources.')).toBeInTheDocument();
  });
});
