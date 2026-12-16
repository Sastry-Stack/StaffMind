import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';

import { KeyFigures } from './KeyFigures';

const src = (url: string) => ({ title: 'Annual report', url, quote: 'Revenue was $4.68B.', published_at: '2026-03-01' });

describe('KeyFigures', () => {
  it('shows each figure with its own source, in the order sent', () => {
    render(<KeyFigures figures={[
      { field: 'industry', label: 'Industry', value: 'Software', value_number: null, currency: null, source: { ...src('https://a.example/about'), date_basis: 'read' } },
      { field: 'revenue', label: 'Revenue', value: 'FY2026 total revenue $4,683,946,000', value_number: '4683946000.00', currency: 'USD', source: src('https://sec.example/10k') },
    ]} />);
    const cells = screen.getByTestId('key-figures').querySelectorAll('[data-key]');
    expect([...cells].map((c) => c.getAttribute('data-key'))).toEqual(['industry', 'revenue']);
    expect(within(cells[1] as HTMLElement).getByText('$4.68B')).toBeInTheDocument();
    // The page's own wording stays beside the short figure.
    expect(within(cells[1] as HTMLElement).getAllByText('FY2026 total revenue $4,683,946,000').length).toBeGreaterThan(0);
    // The site names the source; the full title is on hover.
    expect(within(cells[1] as HTMLElement).getByRole('link', { name: 'sec.example' }))
      .toHaveAttribute('href', 'https://sec.example/10k');
    expect(within(cells[0] as HTMLElement).getByText(/as of/)).toBeInTheDocument();
  });

  it('shows staff as a plain count and falls back to the words without a number', () => {
    render(<KeyFigures figures={[
      { field: 'staff', label: 'Staff', value: 'approximately 1,700 employees', value_number: 1700, currency: null, source: src('https://a.example/s') },
      { field: 'revenue', label: 'Revenue', value: 'Not disclosed', value_number: null, currency: null, source: src('https://a.example/r') },
    ]} />);
    expect(screen.getByText('1,700')).toBeInTheDocument();
    expect(screen.getByText('Not disclosed')).toBeInTheDocument();
  });

  it('renders nothing when research found no figures', () => {
    const { container } = render(<KeyFigures figures={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
