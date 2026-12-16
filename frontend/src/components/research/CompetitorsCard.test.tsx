import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const setCompetitors = vi.fn();
vi.mock('@/lib/api/endpoints', async (orig) => ({
  ...(await orig<typeof import('@/lib/api/endpoints')>()),
  Research: { setCompetitors: (...a: unknown[]) => setCompetitors(...a) },
}));

import type { BriefCompetitor } from '@/lib/api/endpoints';
import { CompetitorsCard } from './CompetitorsCard';

const comp = (over: Partial<BriefCompetitor>): BriefCompetitor => ({
  subject_id: 's', name: 'Bakewell Prepared Foods', snapshot: 'Chilled ready meals.', source: null, latest: [], ...over,
});

describe('CompetitorsCard', () => {
  beforeEach(() => { setCompetitors.mockReset(); });

  it('lists each competitor with its latest news and how the list was made', () => {
    render(
      <CompetitorsCard
        kind="accounts" recordId="a1" companyName="Orinoco Foods" onChanged={vi.fn()}
        competitors={{
          editable: true,
          items: [comp({
            latest: [{
              id: 'i1', headline: 'Automated chilled centre opened', summary: '', kind: 'operations', tone: 'good',
              material: false, source_count: 1, company_confirmed: false, found_at: '2026-09-14T00:00:00Z',
              subject_name: 'Bakewell Prepared Foods', confirmation_label: null,
              source: { title: 'Food Manufacture', url: 'https://x.test/fm', quote: 'Opens a centre.', published_at: '2026-09-14' },
            }],
          })],
        }}
      />,
    );
    expect(screen.getByText('Competitors')).toBeInTheDocument();
    expect(screen.getByText('1 found for Orinoco Foods, with their latest news')).toBeInTheDocument();
    expect(screen.getByText('Bakewell Prepared Foods')).toBeInTheDocument();
    expect(screen.getByText('Automated chilled centre opened')).toBeInTheDocument();
    expect(screen.queryByText(/How the list was made/)).toBeNull();
  });

  it('edits the list in a dialog and saves what the person left', async () => {
    const onChanged = vi.fn();
    setCompetitors.mockResolvedValue([]);
    render(
      <CompetitorsCard kind="accounts" recordId="a1" companyName="Orinoco Foods" onChanged={onChanged}
        competitors={{ editable: true, items: [comp({ name: 'Bakewell' }), comp({ subject_id: 't', name: 'Severn Valley' })] }} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit the list' }));
    const box = await screen.findByRole('textbox', { name: /One company per line/ });
    expect(box).toHaveValue('Bakewell\nSevern Valley');
    fireEvent.change(box, { target: { value: 'Bakewell\n\n  Greenfield Kitchens  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save the list' }));
    await waitFor(() => expect(setCompetitors).toHaveBeenCalledWith('accounts', 'a1', { names: ['Bakewell', 'Greenfield Kitchens'] }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });
});
