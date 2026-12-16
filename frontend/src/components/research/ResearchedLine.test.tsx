import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import type { ResearchedLine as Line } from '@/lib/api/endpoints';
import { ResearchedLine } from './ResearchedLine';

const line: Line = {
  run_id: 'run-1',
  found_by: 'Researcher',
  via: ['Exa', 'SEC EDGAR', 'Claude'],
  when: { trigger: 'added', at: '2026-10-29T18:40:00+00:00' },
  sources: 16,
  spend: null,
};

describe('ResearchedLine', () => {
  it('names the services and the source count without money', () => {
    render(<ResearchedLine line={{ ...line, spend: null }} />);
    expect(screen.getByText(/found by Researcher/)).toBeInTheDocument();
    expect(screen.getByText(/via Exa, SEC EDGAR and Claude/)).toBeInTheDocument();
    expect(screen.getByText(/16 sources/)).toBeInTheDocument();
    expect(screen.getByText(/Researched when the account was added/)).toBeInTheDocument();
    expect(screen.queryByText(/Spent/)).toBeNull();
    expect(screen.queryByText(/\$/)).toBeNull();
  });

  it('shows the money when the service sent it', () => {
    render(
      <ResearchedLine
       
        line={{
          ...line,
          spend: {
            total: 0.84,
            by_service: { Exa: 0.52, Claude: '0.32' },
            counts_toward: 'its cost of acquisition',
          },
        }}
      />,
    );
    expect(screen.getByText(/\$0\.84/)).toBeInTheDocument();
    expect(
      screen.getByText(
        /Spent on this company this month: \$0\.84 \(Exa \$0\.52, Claude \$0\.32\); counts toward its cost of acquisition/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByText('leadership only')).toBeInTheDocument();
  });

  it('carries the run it describes', () => {
    const { container } = render(<ResearchedLine line={{ ...line, run_id: 'run-7' }} />);
    expect(container.querySelector('[data-run-id="run-7"]')).not.toBeNull();
  });

  it('never says cadence', () => {
    const { container } = render(<ResearchedLine line={{ ...line, when: { trigger: 'watch', at: null } }} />);
    expect(container.textContent).not.toMatch(/every \d+ hours|checked every/i);
  });
});
