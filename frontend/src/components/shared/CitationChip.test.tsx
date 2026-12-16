/**
 * A news item's source page reaches StaffMind as a bare address (Today's
 * evidence, relayed by my_focus). It must read "Source" and open that page in
 * a new tab — never "Https · //…" as a dead grey chip.
 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

import { CitationChip } from './CitationChip';

const wrap = (ui: React.ReactNode) => render(<MemoryRouter>{ui}</MemoryRouter>);

describe('CitationChip', () => {
  it('opens a cited source page in a new tab, labelled Source', () => {
    wrap(<CitationChip cite="https://northwind.example/news/1" />);
    const link = screen.getByRole('link', { name: 'Source' });
    expect(link).toHaveAttribute('href', 'https://northwind.example/news/1');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('never links a non-http address', () => {
    wrap(<CitationChip cite="javascript:alert(1)" />);
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('still routes a record cite inside the app', () => {
    wrap(<CitationChip cite="lead:l1" />);
    expect(screen.getByRole('link')).toHaveAttribute('href', '/leads?lead_id=l1');
  });
});
