/**
 * RecordChangeList / RecordHistoryCard — the record-level audit history.
 *
 * THE RULE THESE EXIST TO HOLD. A "previous value" is three different things,
 * and they must never render alike:
 *
 *   a real value      -> the value
 *   recorded as empty -> "(empty)"      the field WAS blank before
 *   never recorded    -> "not recorded" nobody captured a before-value
 *
 * Only ~14 of the ~215 audit write sites capture a prior value, so the third
 * case is the common one. Rendering it as a blank would tell the reader the
 * field used to be empty — a confident falsehood on a screen whose whole
 * purpose is to be trusted. The first test asserts all three in ONE render so
 * the distinction cannot quietly collapse into two.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

vi.mock('@/lib/api/endpoints', () => ({
  Audit: { record: vi.fn() },
}));

import { RecordChangeList, ChangeRows } from './RecordChangeList';
import { RecordHistoryCard } from './RecordHistoryCard';
import { Audit } from '@/lib/api/endpoints';

const api = Audit as unknown as { record: ReturnType<typeof vi.fn> };

/** Radix TabsTrigger switches on mousedown; a bare click does nothing in jsdom.
 *  No existing test in this repo drives a Radix tab, so there was no convention
 *  to copy — this is it. */
const selectTab = (el: HTMLElement) => {
  fireEvent.mouseDown(el);
  fireEvent.click(el);
};

const entry = (over: Record<string, unknown> = {}) => ({
  id: over.id ?? 'e1',
  ts: '2026-08-25T10:00:00+00:00',
  actor_name: 'Dev OrgAdmin',
  actor_user_id: 'u1',
  action: 'opportunity.details_updated',
  action_label: 'Details updated',
  category: 'field_change',
  entity_type: 'opportunities',
  entity_id: 'o1',
  entity_label: null,
  changes: [],
  detail: null,
  ...over,
});

const page = (items: unknown[], total?: number) => ({
  items, total: total ?? items.length, page: 1, page_size: 25,
});

const renderList = (props: Record<string, unknown> = {}) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <RecordChangeList entityType="opportunities" entityId="o1" {...props} />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  api.record.mockReset();
});

// ── the three previous-value renderings ────────────────────────────────────

describe('a previous value has three distinct meanings', () => {
  it('renders a value, "(empty)" and "not recorded" differently in one view', () => {
    render(<ChangeRows entries={[entry({
      changes: [
        { field: 'tcv_amount', field_label: 'Deal value', previous: '1000', current: '5000', previous_missing: false },
        { field: 'notes', field_label: 'Notes', previous: null, current: 'call back', previous_missing: false },
        { field: 'phone', field_label: 'Phone', previous: null, current: '+1 415', previous_missing: true },
      ],
    })]} />);

    expect(screen.getByText('1000')).toBeTruthy();      // a real prior value
    expect(screen.getByText('(empty)')).toBeTruthy();     // WAS blank
    expect(screen.getByText('not recorded')).toBeTruthy(); // never captured
    // and the two "nothing" cases are not the same string
    expect(screen.queryAllByText('(empty)')).toHaveLength(1);
    expect(screen.queryAllByText('not recorded')).toHaveLength(1);
  });

  it('explains "not recorded" on hover rather than leaving it cryptic', () => {
    render(<ChangeRows entries={[entry({
      changes: [{ field: 'phone', field_label: 'Phone', previous: null, current: 'x', previous_missing: true }],
    })]} />);
    expect(screen.getByText('not recorded').getAttribute('title'))
      .toMatch(/no earlier value/i);
  });

  it('says "(cleared)" when a value was removed, not a blank', () => {
    render(<ChangeRows entries={[entry({
      changes: [{ field: 'notes', field_label: 'Notes', previous: 'old', current: null, previous_missing: false }],
    })]} />);
    expect(screen.getByText('(cleared)')).toBeTruthy();
  });
});

// ── lifecycle rows ─────────────────────────────────────────────────────────

describe('a lifecycle row is not dressed up as a diff', () => {
  it('renders the sentence with no diff block and no filler', () => {
    render(<ChangeRows entries={[entry({
      action: 'opportunity.created', action_label: 'Opportunity created',
      category: 'lifecycle', changes: [],
    })]} />);
    expect(screen.getByText('Opportunity created')).toBeTruthy();
    expect(screen.queryByText('not recorded')).toBeNull();
    expect(screen.queryByText(/→/)).toBeNull();
  });

  it('names the child record a rolled-up event actually happened to', () => {
    // A proposal event shown on its parent deal must say so, or it is
    // indistinguishable from an edit to the deal itself.
    render(<ChangeRows entries={[entry({
      action: 'quote.drafted', action_label: 'Proposal drafted',
      category: 'lifecycle', entity_type: 'quotes', entity_label: 'Proposal v2',
      changes: [],
    })]} />);
    expect(screen.getByText(/Proposal v2/)).toBeTruthy();
  });

  it('marks system rows apart from human edits', () => {
    render(<ChangeRows entries={[entry({
      action: 'claim.status_refreshed', action_label: 'Contract status refreshed',
      category: 'system', changes: [],
    })]} />);
    expect(screen.getByText('System')).toBeTruthy();
  });
});

// ── paging: server-side, and never a silent cap ────────────────────────────

describe('paging is server-side and states its own limits', () => {
  it('shows how many of how many, and loads older by real offset', async () => {
    api.record.mockResolvedValueOnce(page([entry({ id: 'a' })], 2));
    renderList({ pageSize: 1 });
    await waitFor(() => expect(screen.getByText(/Showing 1 of 2 changes/)).toBeTruthy());

    api.record.mockResolvedValueOnce(page([entry({ id: 'b', action_label: 'Older thing' })], 2));
    fireEvent.click(screen.getByRole('button', { name: /load older/i }));

    await waitFor(() => expect(screen.getByText('Older thing')).toBeTruthy());
    // APPENDED, not replaced — the first page is still on screen.
    expect(screen.getByText('Details updated')).toBeTruthy();
    expect(api.record).toHaveBeenLastCalledWith(
      expect.objectContaining({ offset: 1, limit: 1 }),
    );
  });

  it('stops offering "load older" once everything is shown, and says so', async () => {
    api.record.mockResolvedValueOnce(page([entry()], 1));
    renderList();
    await waitFor(() => expect(screen.getByText(/full change history/i)).toBeTruthy());
    expect(screen.queryByRole('button', { name: /load older/i })).toBeNull();
  });

  it('reports a failed "load older" instead of a button that did nothing', async () => {
    api.record.mockResolvedValueOnce(page([entry()], 5));
    renderList({ pageSize: 1 });
    await waitFor(() => expect(screen.getByRole('button', { name: /load older/i })).toBeTruthy());
    api.record.mockRejectedValueOnce(new Error('nope'));
    fireEvent.click(screen.getByRole('button', { name: /load older/i }));
    await waitFor(() => expect(screen.getByText(/could not load older changes/i)).toBeTruthy());
  });
});

// ── system events: hidden, but reachable ───────────────────────────────────

describe('sync and automated events', () => {
  it('are excluded by default and requested explicitly', async () => {
    api.record.mockResolvedValue(page([entry()], 1));
    renderList();
    await waitFor(() => expect(api.record).toHaveBeenCalled());
    expect(api.record).toHaveBeenLastCalledWith(
      expect.objectContaining({ include_system: false }),
    );

    fireEvent.click(screen.getByRole('button', { name: /also show changes made by the system/i }));
    await waitFor(() => expect(api.record).toHaveBeenLastCalledWith(
      expect.objectContaining({ include_system: true }),
    ));
  });

  it('the toggle reports its own state to assistive tech', async () => {
    api.record.mockResolvedValue(page([entry()], 1));
    renderList();
    const btn = await screen.findByRole('button', { name: /also show changes/i });
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(btn);
    await waitFor(() => expect(
      screen.getByRole('button', { name: /hide changes made by the system/i }).getAttribute('aria-pressed'),
    ).toBe('true'));
  });
});

// ── empty vs failure ───────────────────────────────────────────────────────

describe('empty is not failure', () => {
  it('an empty history reads as "no changes", not an error', async () => {
    api.record.mockResolvedValue(page([], 0));
    renderList();
    await waitFor(() => expect(screen.getByText(/no recorded changes/i)).toBeTruthy());
  });

  it('a backend failure does NOT render as empty', async () => {
    api.record.mockRejectedValue(new Error('boom'));
    renderList();
    await waitFor(() => expect(screen.queryByText(/no recorded changes/i)).toBeNull());
  });
});

// ── the card ───────────────────────────────────────────────────────────────

describe('RecordHistoryCard', () => {
  const renderCard = (props: Record<string, unknown> = {}) => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={qc}>
        <RecordHistoryCard
          entityType="opportunities"
          entityId="o1"
          activity={<div>THE ACTIVITY LIST</div>}
          {...props}
        />
      </QueryClientProvider>,
    );
  };

  it('opens on Activity and does not fetch changes until asked', async () => {
    api.record.mockResolvedValue(page([entry()], 1));
    renderCard();
    expect(screen.getByText('THE ACTIVITY LIST')).toBeTruthy();
    // Lazy: opening a record must not cost an extra request.
    expect(api.record).not.toHaveBeenCalled();

    selectTab(screen.getByTestId('tab-record-changes'));
    await waitFor(() => expect(api.record).toHaveBeenCalledTimes(1));
  });

  it('never disables the Changes tab, so an empty history can explain itself', () => {
    api.record.mockResolvedValue(page([], 0));
    renderCard();
    expect(screen.getByTestId('tab-record-changes')).not.toBeDisabled();
  });

  it('names the two segments Activity History and Audit History', () => {
    renderCard();
    expect(screen.getByTestId('tab-record-activity').textContent).toContain('Activity History');
    expect(screen.getByTestId('tab-record-changes').textContent).toContain('Audit History');
  });

  it('still lets a host override the activity segment name', () => {
    renderCard({ activityLabel: 'Timeline' });
    expect(screen.getByTestId('tab-record-activity').textContent).toContain('Timeline');
  });

  it('keeps the #activity-history deep-link anchor', () => {
    const { container } = renderCard();
    expect(container.querySelector('#activity-history')).toBeTruthy();
  });
});

// ── structural guards: things a refactor would silently undo ───────────────

describe('structure', () => {
  // Comments stripped first: the card's doc block NAMES ActivityTimeline and
  // WorkspaceTimeline to explain why `activity` is a prop, and asserting
  // against prose would fail on the component's own explanation.
  const strip = (s: string) =>
    s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  const CARD = strip(readFileSync(join(__dirname, 'RecordHistoryCard.tsx'), 'utf8'));
  const LIST = strip(readFileSync(join(__dirname, 'RecordChangeList.tsx'), 'utf8'));

  it('reuses ui/tabs rather than adding a fourth tab pattern', () => {
    expect(CARD).toContain("@/components/ui/tabs");
    // The codebase already carries three hand-rolled strips; no more.
    expect(CARD).not.toMatch(/border-b-2/);
  });

  it('has exactly two segments — no "All" that would merge two paginated lists', () => {
    expect(CARD).not.toMatch(/value="all"/);
    expect(CARD.match(/<TabsTrigger/g) ?? []).toHaveLength(2);
  });

  it('takes the activity renderer from its host, so the deal keeps its own', () => {
    expect(CARD).toMatch(/activity:\s*ReactNode/);
    expect(CARD).not.toContain('ActivityTimeline');
    expect(CARD).not.toContain('WorkspaceTimeline');
  });

  it('does not humanize codes or resolve ids on the client', () => {
    // Five context shapes and bare-UUID FKs are settled server-side, once.
    expect(LIST).not.toMatch(/replace\(\/_\/g/);
    expect(LIST).not.toMatch(/\baction_label\s*=/);
  });

  it('keeps previous_missing ahead of any value check, so the two cannot merge', () => {
    const fn = LIST.slice(LIST.indexOf('const PreviousValue'));
    const body = fn.slice(0, fn.indexOf('};'));
    expect(body.indexOf('missing')).toBeLessThan(body.indexOf("=== null"));
  });
});
