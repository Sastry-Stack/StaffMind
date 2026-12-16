/**
 * The shared AI-markdown renderer (lib/markdown.tsx).
 *
 * Both regressions here were found live on 2026-07-28 in the AGT-14
 * "Target-vs-Pipeline Shortfall Brief", which the agent writes with `---`
 * section breaks and a numbered at-risk list whose entries each carry an
 * indented description:
 *
 *   1. **Rep `a771`** — $825,000 gap, zero pipeline.
 *       Highest-risk individual on the board...
 *   2. **Rep `add2`** — $425,000 gap, zero pipeline.
 *
 *   - `---` printed as literal dashes (no thematic-break branch existed).
 *   - the indented description flushed the open list, so every following
 *     item opened a FRESH <ol> and the brief read "1. … 1. … 1.".
 *
 * Kept as a unit test on the renderer rather than on one page: eight surfaces
 * share this component, so a regression here is a regression everywhere.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { Markdown } from './markdown';

describe('Markdown — thematic breaks', () => {
  it('renders --- as an <hr>, never as literal dashes', () => {
    const { container } = render(<Markdown text={'Before\n\n---\n\nAfter'} />);
    expect(container.querySelector('hr')).not.toBeNull();
    expect(screen.queryByText('---')).not.toBeInTheDocument();
  });

  it('accepts *** and ___ as breaks too', () => {
    const { container } = render(<Markdown text={'a\n\n***\n\nb\n\n___\n\nc'} />);
    expect(container.querySelectorAll('hr')).toHaveLength(2);
  });

  it('does NOT mistake a table separator for a break', () => {
    const { container } = render(
      <Markdown text={'| Rep | Gap |\n|---|---|\n| a771 | $825,000 |'} />,
    );
    expect(container.querySelector('table')).not.toBeNull();
    expect(container.querySelector('hr')).toBeNull();
  });
});

describe('Markdown — ordered list continuity', () => {
  const BRIEF = [
    '1. **Rep a771** — $825,000 gap.',
    '    Highest-risk individual on the board.',
    '2. **Rep add2** — $425,000 gap.',
    '    Same profile as a771 — completely dark.',
    '3. **Rep e91f** — $200,000 gap.',
  ].join('\n');

  it('keeps all three items in ONE list despite indented descriptions', () => {
    const { container } = render(<Markdown text={BRIEF} />);
    const lists = container.querySelectorAll('ol');
    expect(lists).toHaveLength(1);
    expect(lists[0].querySelectorAll('li')).toHaveLength(3);
  });

  it('folds the indented description into its own list item', () => {
    const { container } = render(<Markdown text={BRIEF} />);
    const first = container.querySelectorAll('ol > li')[0];
    expect(first.textContent).toContain('Highest-risk individual on the board.');
  });

  it('still separates two lists that are genuinely split by a paragraph', () => {
    const { container } = render(
      <Markdown text={'1. one\n\nA real paragraph.\n\n1. restart'} />,
    );
    expect(container.querySelectorAll('ol')).toHaveLength(2);
  });
});
