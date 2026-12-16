import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import { SourceLink } from './SourceLink';
import { sourceDate } from './format';

describe('SourceLink', () => {
  it('opens the page, names it and dates it', () => {
    render(
      <SourceLink source={{ title: 'Annual report', url: 'https://x.test/annual-report', quote: 'Turnover £640.3m.', published_at: '2026-04-30' }} />,
    );
    const link = screen.getByRole('link', { name: 'Annual report' });
    expect(link).toHaveAttribute('href', 'https://x.test/annual-report');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'));
    expect(screen.getByText(/30 Apr 2026/)).toBeInTheDocument();
  });

  it('falls back to the host when the page has no title', () => {
    render(<SourceLink source={{ title: '', url: 'https://www.orinoco.test/about', quote: '', published_at: null }} />);
    expect(screen.getByRole('link', { name: 'orinoco.test' })).toBeInTheDocument();
  });

  it('renders a source that is not a web page as text, never as a link', () => {
    render(<SourceLink source={{ title: 'Odd page', url: 'javascript:alert(1)', quote: '', published_at: null }} />);
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.getByText('Odd page')).toBeInTheDocument();
    render(<SourceLink source={{ title: 'Inline', url: 'data:text/html,<b>x</b>', quote: 'q', published_at: null }} />);
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('a page with no date of its own is dated by when it was read, said "as of"', () => {
    render(
      <SourceLink source={{ title: 'About Gong', url: 'https://gong.test/about', quote: 'Gong is a revenue platform.', published_at: '2026-11-05', date_basis: 'read' }} />,
    );
    const date = screen.getByText(/as of 5 Nov 2026/);
    expect(date).toHaveAttribute('title', expect.stringContaining('no date of its own'));
  });

  it('a published date shows as the date alone', () => {
    render(
      <SourceLink source={{ title: 'Annual report', url: 'https://x.test/ar', quote: '', published_at: '2026-04-30', date_basis: 'published' }} />,
    );
    expect(screen.getByText(/30 Apr 2026/)).toBeInTheDocument();
    expect(screen.queryByText(/as of/)).toBeNull();
  });
});

describe('sourceDate', () => {
  it('is the one wording for a source date', () => {
    expect(sourceDate({ published_at: '2026-11-05', date_basis: 'read' })).toBe('as of 5 Nov 2026');
    expect(sourceDate({ published_at: '2026-04-30', date_basis: 'published' })).toBe('30 Apr 2026');
    expect(sourceDate({ published_at: '2026-04-30' })).toBe('30 Apr 2026');
    expect(sourceDate({ published_at: null, date_basis: 'read' })).toBe('');
  });
});
