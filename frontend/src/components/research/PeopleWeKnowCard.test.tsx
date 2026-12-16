import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { PeopleWeKnowCard } from './PeopleWeKnowCard';

describe('PeopleWeKnowCard', () => {
  it('lists our contacts with the band their own relationship score gives', () => {
    render(
      <MemoryRouter>
        <PeopleWeKnowCard
          people={[
            { contact_id: 'c1', name: 'Tomás Herrera', title: 'CFO', relationship: 'healthy', last_contact: '2026-10-27T10:00:00Z' },
            { contact_id: 'c2', name: 'Isabel Moreno', title: 'CEO', relationship: 'unestablished', last_contact: null },
          ]}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText('People we know there')).toBeInTheDocument();
    expect(screen.getByText('2 in our records')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Tomás Herrera' })).toHaveAttribute('href', '/contacts?contact_id=c1');
    expect(screen.getByText('Healthy')).toBeInTheDocument();
    expect(screen.getByText('Not established')).toBeInTheDocument();
    expect(screen.getByText(/never met/)).toBeInTheDocument();
  });

  it('says so when we know nobody there', () => {
    render(<MemoryRouter><PeopleWeKnowCard people={[]} /></MemoryRouter>);
    expect(screen.getByText('No contacts at this company in our records yet.')).toBeInTheDocument();
  });
});
