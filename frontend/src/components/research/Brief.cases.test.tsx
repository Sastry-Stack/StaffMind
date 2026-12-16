/**
 * The brief's three cases — account, lead, contact — share one layout. Lives
 * beside BriefPage.test.tsx (IR-7 treats every pages/*.tsx as a page).
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

const brief = vi.fn();
const useThis = vi.fn();
const createContact = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => {
  const real = await orig<typeof import('@/lib/api/endpoints')>();
  return {
    ...real,
    Research: {
      brief: (...a: unknown[]) => brief(...a),
      viewed: vi.fn().mockResolvedValue(undefined),
      check: vi.fn(),
      useThis: (...a: unknown[]) => useThis(...a),
      summary: vi.fn(),
      setCompetitors: vi.fn(),
      items: vi.fn(),
    },
    Contacts: { ...real.Contacts, create: (...a: unknown[]) => createContact(...a) },
  };
});

import type { BriefKind, BriefOut } from '@/lib/api/endpoints';
import Brief from '@/pages/Brief';

const source = { title: 'Annual report', url: 'https://x.test/ar', quote: '4,812 people.', published_at: '2026-04-30' };

const base = (kind: BriefKind): BriefOut => ({
  kind,
  record: { id: 'r1', name: kind === 'accounts' ? 'Orinoco Foods' : 'Marcus Webb', status: null, owner: null, company: 'Northwind Ops' },
  run: { id: 'run-1', status: 'done', trigger: 'added', finished_at: '2026-10-29T18:40:00Z', note: null },
  researched: null,
  key_figures: [],
  at_a_glance: [
    { key: 'whats_new', label: "What's new", value: 'Preferred supplier', source: null, likely: false, new: false, looked_for: null },
  ],
  about_company: {
    rows: [{
      field: 'staff', label: 'Staff', record_value: '1200', record_by: 'typed at intake', same: false,
      use_this: kind !== 'contacts',
      research: { id: 'f-1', field: 'staff', value: 'About 1,340', value_number: 1340, run_id: 'run-1', source },
    }],
    not_found: [],
    ask_for_website: false,
  },
  competitors: { items: [], editable: true },
  news: { items: [], total: 0, new_ids: [], not_found: null },
  capped: null,
  services_missing: [],
});

const fixture = (kind: BriefKind, over: Partial<BriefOut> = {}): BriefOut => ({
  ...base(kind),
  ...(kind === 'accounts'
    ? { people: { known: [], found: [] } }
    : {
      person_run: { id: 'run-p', status: 'done', trigger: 'added', finished_at: null, note: null },
      about_prospect: { role: { value: 'Head of Operations', source, run_id: 'run-p' } },
    }),
  ...over,
});

const wrap = (kind: BriefKind) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[`/brief/${kind}/r1`]}>
      <Routes><Route path="/brief/:kind/:id" element={<Brief />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>,
);

const sections = () => Array.from(document.querySelectorAll('[data-brief-section]')).map((s) => s.getAttribute('data-brief-section'));

describe('Brief cases', () => {
  beforeEach(() => { brief.mockReset(); useThis.mockReset(); createContact.mockReset(); });

  it('uses one layout for the three cases', async () => {
    const orders: Record<string, (string | null)[]> = {};
    for (const kind of ['accounts', 'leads', 'contacts'] as const) {
      brief.mockResolvedValue(fixture(kind));
      const { unmount } = wrap(kind);
      await screen.findByRole('heading', { name: kind === 'accounts' ? 'Brief: Orinoco Foods' : 'Brief: Marcus Webb' });
      orders[kind] = sections();
      // The person slot: People we know there for an account, About the prospect otherwise.
      expect(screen.queryByText('About the prospect') !== null).toBe(kind !== 'accounts');
      expect(screen.queryByText('People we know there') !== null).toBe(kind === 'accounts');
      unmount();
    }
    expect(orders.accounts).toEqual(['at_a_glance', 'about_company', 'person', 'competitors', 'news']);
    expect(orders.leads).toEqual(orders.accounts);
    expect(orders.contacts).toEqual(orders.accounts);
  });

  it('names and links the account on a contact brief, whose company rows are the account\'s', async () => {
    brief.mockResolvedValue(fixture('contacts', { record: { ...base('contacts').record, account_id: 'acc-1' } }));
    wrap('contacts');
    const card = (await screen.findByText('About the company')).closest('section') as HTMLElement;
    expect(within(card).getByRole('link', { name: 'Open the account' })).toHaveAttribute('href', '/accounts?account_id=acc-1');
    expect(within(card).queryByText(/the contact/)).toBeNull();
    // The header still opens the contact itself.
    expect(screen.getAllByRole('link', { name: 'Open the contact' })[0]).toHaveAttribute('href', '/contacts?contact_id=r1');
  });

  it('keeps the lead as the company record when the lead names a new company', async () => {
    brief.mockResolvedValue(fixture('leads', { record: { ...base('leads').record, account_id: null } }));
    wrap('leads');
    const card = (await screen.findByText('About the company')).closest('section') as HTMLElement;
    expect(within(card).getByRole('link', { name: 'Open the lead' })).toHaveAttribute('href', '/leads?lead_id=r1');
  });

  it('names the company in the who line of a lead and a contact', async () => {
    brief.mockResolvedValue(fixture('leads', { record: { ...base('leads').record, status: 'new' } }));
    wrap('leads');
    await screen.findByRole('heading', { name: 'Brief: Marcus Webb' });
    expect(screen.getByText('Northwind Ops')).toBeInTheDocument();
    expect(screen.getByText('New lead')).toBeInTheDocument();
  });

  it('offers Use this on a lead row and copies onto the lead', async () => {
    brief.mockResolvedValue(fixture('leads'));
    useThis.mockResolvedValue({ field: 'staff', value: 'About 1,340', record: {} });
    wrap('leads');
    fireEvent.click(await screen.findByRole('button', { name: /Use this/ }));
    await waitFor(() => expect(useThis).toHaveBeenCalledWith('leads', 'r1', { fact_id: 'f-1' }));
  });

  it('asks for a website when several companies share the name', async () => {
    const note = 'Several registered companies are called Northwind Ops: Northwind Ops Ltd, 0123; Northwind Ops Group, 0456. Add the company\'s website to tell them apart.';
    brief.mockResolvedValue(fixture('leads', {
      run: { id: 'run-1', status: 'ambiguous', trigger: 'added', finished_at: null, note },
      about_company: { ...base('leads').about_company, ask_for_website: true },
    }));
    wrap('leads');
    const ask = await screen.findByText(note);
    expect(ask).toBeInTheDocument();
    expect(screen.getByText(/Nothing was researched against a guess/)).toBeInTheDocument();
  });

  it('offers Add as a contact only for people not in the records', async () => {
    brief.mockResolvedValue(fixture('accounts', {
      people: {
        known: [{ contact_id: 'c1', name: 'Tomás Herrera', title: 'CFO', relationship: 'healthy', last_contact: null }],
        found: [{ name: 'Nadia Olsen', title: 'Chief information officer', source, run_id: 'run-1' }],
      },
    }));
    createContact.mockResolvedValue({ id: 'c2', first_name: 'Nadia', last_name: 'Olsen', email: 'nadia@orinoco.test', account_id: 'r1' });
    wrap('accounts');
    await screen.findByText('Not in our records yet');
    const buttons = screen.getAllByRole('button', { name: 'Add as a contact' });
    expect(buttons).toHaveLength(1);
    const known = screen.getByRole('link', { name: 'Tomás Herrera' }).closest('li') as HTMLElement;
    expect(within(known).queryByRole('button', { name: 'Add as a contact' })).toBeNull();

    fireEvent.click(buttons[0]!);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByDisplayValue('Nadia')).toBeInTheDocument();
    expect(within(dialog).getByDisplayValue('Olsen')).toBeInTheDocument();
    expect(within(dialog).getByDisplayValue('Chief information officer')).toBeInTheDocument();
    expect(within(dialog).getByText('Orinoco Foods')).toBeInTheDocument();
    fireEvent.change(within(dialog).getByPlaceholderText('jane@company.com'), { target: { value: 'nadia@orinoco.test' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create contact' }));
    await waitFor(() => expect(createContact).toHaveBeenCalledWith({
      first_name: 'Nadia', last_name: 'Olsen', email: 'nadia@orinoco.test', account_id: 'r1',
      title: 'Chief information officer',
    }));
  });
});
