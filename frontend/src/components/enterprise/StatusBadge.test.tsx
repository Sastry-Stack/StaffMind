/**
 * 2026-07-26 review remediation: terminal lead statuses render through the
 * ONE shared StatusBadge (rule 12). `disqualified` must carry the destructive
 * tone — the unknown-status neutral fallback is what let a hand-rolled pill
 * creep into LeadsGrid instead of a one-line mapping here.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { StatusBadge } from './StatusBadge';

describe('StatusBadge terminal lead statuses', () => {
  it('renders disqualified with the destructive tone', () => {
    render(<StatusBadge status="disqualified" />);
    expect(screen.getByText('Disqualified').className).toContain('text-destructive');
  });

  it('renders converted with the success tone (regression pin)', () => {
    render(<StatusBadge status="converted" />);
    expect(screen.getByText('Converted').className).toContain('text-success');
  });
});
